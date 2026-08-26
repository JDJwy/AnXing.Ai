from __future__ import annotations

import dataclasses
import importlib
import json
import logging
import os
import queue
import threading
from typing import Any


logger = logging.getLogger(__name__)


def _command_log_context(command: "_PublisherCommand") -> dict[str, str]:
    """将提交线程保存的任务身份显式带入发布线程日志。"""
    return {
        "engine_type": command.engine_type,
        "execution_id": command.execution_id,
        "session_id": command.session_id,
    }


@dataclasses.dataclass(slots=True)
class _PublisherCommand:
    """发布线程处理的命令对象。"""

    kind: str
    exchange: str | None = None
    routing_key: str | None = None
    payload: dict[str, Any] | None = None
    body: bytes | None = None
    properties: Any | None = None
    event_id: str = ""
    engine_type: str = "-"
    execution_id: str = "-"
    session_id: str = "-"
    done: threading.Event = dataclasses.field(default_factory=threading.Event)
    error: Exception | None = None


def import_pika():
    """延迟导入 pika，避免核心引擎强依赖 MQ。"""
    try:
        return importlib.import_module("pika")
    except ModuleNotFoundError as exc:
        raise RuntimeError("缺少 pika 依赖，无法启动 control-plane bridge。") from exc


class RabbitMQEventPublisher:
    """RabbitMQ 事件发布器。"""

    def __init__(self, *, rabbitmq_url: str) -> None:
        self._rabbitmq_url = rabbitmq_url
        self._pika = import_pika()
        self._connection = None
        self._channel = None
        self._publisher_id = f"publisher_{id(self):x}"
        self._connection_generation = 0
        self._state_lock = threading.RLock()
        self._command_queue: queue.Queue[_PublisherCommand] = queue.Queue()
        self._worker_thread: threading.Thread | None = None
        self._worker_ident: int | None = None
        self._worker_name = f"RabbitMQPublisher-{self._publisher_id}"
        self._closed = False
        self._task_log_context = {
            "engine_type": "-",
            "execution_id": "-",
            "session_id": "-",
        }
        logger.info(
            "RabbitMQ 事件发布器已创建。publisher_id=%s pid=%s thread=%s",
            self._publisher_id,
            os.getpid(),
            threading.current_thread().name,
        )

    def declare_exchange(self, *, exchange: str) -> None:
        self._submit_command(_PublisherCommand(kind="declare_exchange", exchange=exchange))

    def set_task_log_context(
        self,
        *,
        engine_type: str,
        execution_id: str,
        session_id: str,
    ) -> None:
        """在创建发布命令前保存任务身份，供发布线程记录异常日志。"""
        with self._state_lock:
            self._task_log_context = {
                "engine_type": engine_type or "-",
                "execution_id": execution_id or "-",
                "session_id": session_id or "-",
            }

    def publish(self, *, exchange: str, routing_key: str, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        properties = self._pika.BasicProperties(
            content_type="application/json",
            delivery_mode=2,
            message_id=payload.get("event_id", ""),
        )
        with self._state_lock:
            task_log_context = dict(self._task_log_context)
        self._submit_command(
            _PublisherCommand(
                kind="publish",
                exchange=exchange,
                routing_key=routing_key,
                payload=payload,
                body=body,
                properties=properties,
                event_id=payload.get("event_id", ""),
                **task_log_context,
            )
        )

    def close(self) -> None:
        logger.info(
            "准备关闭 RabbitMQ 事件发布器连接。publisher_id=%s state=%s",
            self._publisher_id,
            self._describe_state(),
        )
        with self._state_lock:
            worker = self._worker_thread
            already_closed = self._closed
            self._closed = True

        if already_closed and (worker is None or not worker.is_alive()):
            logger.debug(
                "RabbitMQ 事件发布器连接无需关闭。publisher_id=%s generation=%s state=%s",
                self._publisher_id,
                self._connection_generation,
                self._describe_state(),
            )
            return

        if worker is not None and worker.is_alive():
            command = _PublisherCommand(kind="close")
            self._command_queue.put(command)
            command.done.wait()
            if command.error is not None:
                exc_info = (
                    type(command.error),
                    command.error,
                    command.error.__traceback__,
                )
                logger.warning(
                    "关闭 RabbitMQ 事件发布器连接时出现异常，已忽略。publisher_id=%s generation=%s state=%s",
                    self._publisher_id,
                    self._connection_generation,
                    self._describe_state(),
                    exc_info=exc_info,
                )
            worker.join(timeout=5.0)
            if worker.is_alive():
                logger.warning(
                    "RabbitMQ 事件发布器工作线程在等待期内未退出。publisher_id=%s state=%s",
                    self._publisher_id,
                    self._describe_state(),
                )
            return

        self._close_connection_internal()

    def _submit_command(self, command: _PublisherCommand) -> None:
        self._ensure_worker()
        self._command_queue.put(command)
        command.done.wait()
        if command.error is not None:
            raise command.error

    def _ensure_worker(self) -> None:
        with self._state_lock:
            if self._closed:
                raise RuntimeError("RabbitMQ 事件发布器已关闭，无法继续发送事件。")

            worker = self._worker_thread
            if worker is not None and worker.is_alive():
                return

            worker = threading.Thread(
                target=self._run_worker,
                daemon=True,
                name=self._worker_name,
            )
            self._worker_thread = worker
            worker.start()
            logger.debug(
                "RabbitMQ 事件发布器工作线程已启动。publisher_id=%s worker=%s",
                self._publisher_id,
                worker.name,
            )

    def _run_worker(self) -> None:
        with self._state_lock:
            self._worker_ident = threading.get_ident()
        logger.info(
            "RabbitMQ 事件发布器工作线程进入事件循环。publisher_id=%s worker=%s",
            self._publisher_id,
            threading.current_thread().name,
        )
        try:
            while True:
                command = self._command_queue.get()
                try:
                    if command.kind == "declare_exchange":
                        self._declare_exchange_internal(exchange=str(command.exchange))
                    elif command.kind == "publish":
                        self._publish_internal(command)
                    elif command.kind == "close":
                        self._close_connection_internal()
                        return
                    else:
                        raise RuntimeError(f"未知的发布命令: {command.kind}")
                except Exception as exc:
                    command.error = exc
                finally:
                    command.done.set()
        finally:
            self._close_connection_internal()
            with self._state_lock:
                self._worker_ident = None
                self._worker_thread = None
            logger.debug(
                "RabbitMQ 事件发布器工作线程已退出。publisher_id=%s worker=%s",
                self._publisher_id,
                threading.current_thread().name,
            )

    def _declare_exchange_internal(self, *, exchange: str) -> None:
        channel = self._get_channel()
        try:
            logger.debug(
                "准备声明事件交换机。publisher_id=%s exchange=%s state=%s",
                self._publisher_id,
                exchange,
                self._describe_state(),
            )
            channel.exchange_declare(exchange=exchange, exchange_type="topic", durable=True)
            logger.info(
                "事件交换机声明完成。publisher_id=%s exchange=%s state=%s",
                self._publisher_id,
                exchange,
                self._describe_state(),
            )
        except Exception:
            logger.exception(
                "事件交换机声明失败，准备重建连接后重试。publisher_id=%s exchange=%s state=%s",
                self._publisher_id,
                exchange,
                self._describe_state(),
            )
            self._close_connection_internal()
            channel = self._get_channel()
            channel.exchange_declare(exchange=exchange, exchange_type="topic", durable=True)
            logger.info(
                "事件交换机重试声明完成。publisher_id=%s exchange=%s state=%s",
                self._publisher_id,
                exchange,
                self._describe_state(),
            )

    def _publish_internal(self, command: _PublisherCommand) -> None:
        channel = self._get_channel()
        assert command.exchange is not None
        assert command.routing_key is not None
        assert command.body is not None
        try:
            logger.debug(
                "准备发布事件。publisher_id=%s event_id=%s exchange=%s routing_key=%s body_bytes=%s state=%s",
                self._publisher_id,
                command.event_id,
                command.exchange,
                command.routing_key,
                len(command.body),
                self._describe_state(),
            )
            channel.basic_publish(
                exchange=command.exchange,
                routing_key=command.routing_key,
                body=command.body,
                properties=command.properties,
            )
            logger.debug(
                "事件发布完成。publisher_id=%s event_id=%s exchange=%s routing_key=%s state=%s",
                self._publisher_id,
                command.event_id,
                command.exchange,
                command.routing_key,
                self._describe_state(),
            )
        except Exception:
            logger.exception(
                "事件发布失败，准备关闭连接并重试。publisher_id=%s event_id=%s exchange=%s routing_key=%s state=%s",
                self._publisher_id,
                command.event_id,
                command.exchange,
                command.routing_key,
                self._describe_state(),
                extra=_command_log_context(command),
            )
            self._close_connection_internal()
            channel = self._get_channel()
            logger.warning(
                "事件发布开始重试。publisher_id=%s event_id=%s exchange=%s routing_key=%s state=%s",
                self._publisher_id,
                command.event_id,
                command.exchange,
                command.routing_key,
                self._describe_state(),
                extra=_command_log_context(command),
            )
            channel.basic_publish(
                exchange=command.exchange,
                routing_key=command.routing_key,
                body=command.body,
                properties=command.properties,
            )
            logger.info(
                "事件发布重试完成。publisher_id=%s event_id=%s exchange=%s routing_key=%s state=%s",
                self._publisher_id,
                command.event_id,
                command.exchange,
                command.routing_key,
                self._describe_state(),
                extra=_command_log_context(command),
            )

    def _get_channel(self):
        with self._state_lock:
            connection = self._connection
            channel = self._channel

        if (
            connection is None
            or channel is None
            or getattr(connection, "is_closed", False)
            or getattr(channel, "is_closed", False)
        ):
            logger.info(
                "RabbitMQ 事件发布器准备建立连接。publisher_id=%s generation=%s state=%s",
                self._publisher_id,
                self._connection_generation,
                self._describe_state(),
            )
            connection = self._pika.BlockingConnection(self._pika.URLParameters(self._rabbitmq_url))
            channel = connection.channel()
            with self._state_lock:
                self._connection = connection
                self._channel = channel
                self._connection_generation += 1
            logger.info(
                "RabbitMQ 事件发布器连接已建立。publisher_id=%s generation=%s channel_number=%s state=%s",
                self._publisher_id,
                self._connection_generation,
                getattr(channel, "channel_number", None),
                self._describe_state(),
            )
        return channel

    def _close_connection_internal(self) -> None:
        with self._state_lock:
            connection = self._connection
            channel = self._channel
            self._connection = None
            self._channel = None

        if channel is not None and not getattr(channel, "is_closed", False):
            try:
                channel.close()
            except Exception:
                logger.debug("关闭 RabbitMQ 事件发布通道时出现异常，已忽略。", exc_info=True)

        if connection is not None and not getattr(connection, "is_closed", False):
            try:
                connection.close()
            except Exception:
                logger.debug("关闭 RabbitMQ 事件发布连接时出现异常，已忽略。", exc_info=True)

    def _describe_state(self) -> str:
        with self._state_lock:
            connection = self._connection
            channel = self._channel
            return (
                f"generation={self._connection_generation},"
                f"connection_open={bool(connection and connection.is_open)},"
                f"channel_closed={bool(channel and getattr(channel, 'is_closed', False))},"
                f"worker_alive={bool(self._worker_thread and self._worker_thread.is_alive())},"
                f"worker_ident={self._worker_ident}"
            )
