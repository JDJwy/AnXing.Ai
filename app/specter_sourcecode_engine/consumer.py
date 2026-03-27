from __future__ import annotations

import asyncio
import json
import logging
import multiprocessing
import os
import sys
import threading
import time
from pathlib import Path

from app.specter_sourcecode_engine.config import SpecterControlPlaneBridgeConfig
from app.specter_sourcecode_engine.models import TaskCancelMessage, TaskScanMessage
from app.specter_sourcecode_engine.publisher import RabbitMQEventPublisher, import_pika
from app.specter_sourcecode_engine.task_handler import TaskHandler
from app.specter_sourcecode_engine.tracer_bridge import TaskEventEmitter


logger = logging.getLogger(__name__)


class _CancellationRegistry:
    """维护待取消与运行中任务的线程安全状态。"""

    def __init__(self, *, storage_path: Path | None = None) -> None:
        self._lock = threading.Lock()
        self._storage_path = storage_path
        self._cancelled_execution_ids: set[str] = self._load_cancelled_execution_ids()
        self._active_execution_id: str | None = None
        self._active_process: _TaskExecutionProcess | None = None

    def mark_cancelled(self, *, execution_id: str) -> bool:
        """记录取消意图，并在命中当前运行任务时通知父进程终止。"""
        with self._lock:
            self._cancelled_execution_ids.add(execution_id)
            self._persist_locked()
            active_execution_id = self._active_execution_id
            active_process = self._active_process
        return (
            execution_id == active_execution_id
            and active_process is not None
            and active_process.is_alive()
        )

    def is_cancelled(self, *, execution_id: str) -> bool:
        """判断执行是否已收到取消请求。"""
        with self._lock:
            return execution_id in self._cancelled_execution_ids

    def register_active_process(
        self,
        *,
        execution_id: str,
        process: "_TaskExecutionProcess",
    ) -> None:
        """登记当前运行中的扫描子进程。"""
        with self._lock:
            self._active_execution_id = execution_id
            self._active_process = process

    def finish_execution(self, *, execution_id: str) -> None:
        """清理执行态缓存，避免取消标记长期残留。"""
        with self._lock:
            if self._active_execution_id == execution_id:
                self._active_execution_id = None
                self._active_process = None
            self._cancelled_execution_ids.discard(execution_id)
            self._persist_locked()

    def _load_cancelled_execution_ids(self) -> set[str]:
        """从本地持久化文件恢复待取消执行集合。"""
        if self._storage_path is None or not self._storage_path.exists():
            return set()
        try:
            raw_payload = json.loads(self._storage_path.read_text(encoding="utf-8"))
        except Exception:
            logger.warning("取消状态持久化文件读取失败，已忽略。path=%s", self._storage_path)
            return set()
        if not isinstance(raw_payload, list):
            logger.warning("取消状态持久化文件格式无效，已忽略。path=%s", self._storage_path)
            return set()
        return {str(item).strip() for item in raw_payload if str(item).strip()}

    def _persist_locked(self) -> None:
        """把当前取消集合持久化到本地文件。"""
        if self._storage_path is None:
            return
        self._storage_path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = self._storage_path.with_suffix(f"{self._storage_path.suffix}.tmp")
        temp_path.write_text(
            json.dumps(sorted(self._cancelled_execution_ids), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        temp_path.replace(self._storage_path)


class _TaskExecutionProcess:
    """封装单次扫描子进程生命周期。"""

    def __init__(
        self,
        *,
        config: SpecterControlPlaneBridgeConfig,
        task_message: TaskScanMessage,
    ) -> None:
        self._process = multiprocessing.Process(
            target=_run_task_execution_process,
            kwargs={
                "config": config,
                "task_message": task_message,
            },
        )

    @property
    def exitcode(self) -> int | None:
        return self._process.exitcode

    @property
    def pid(self) -> int | None:
        return self._process.pid

    def start(self) -> None:
        self._process.start()

    def is_alive(self) -> bool:
        return self._process.is_alive()

    def join(self, *, timeout: float | None = None) -> None:
        self._process.join(timeout=timeout)

    def terminate(self) -> None:
        if not self._process.is_alive():
            return
        self._process.terminate()

    def kill(self) -> None:
        if not self._process.is_alive():
            return
        self._process.kill()


class TaskConsumer:
    """轮询 RabbitMQ 的源码引擎任务消费器。"""

    def __init__(
        self,
        *,
        config: SpecterControlPlaneBridgeConfig,
        handler: TaskHandler | None = None,
    ) -> None:
        self._config = config
        self._handler = handler or TaskHandler(config=config)
        self._pika = import_pika()
        self._connection = None
        self._channel = None
        self._delivery_connection_lost = False
        self._publisher = RabbitMQEventPublisher(rabbitmq_url=config.rabbitmq_url)
        self._cancellation_registry = _CancellationRegistry(
            storage_path=config.workdir / "cancelled_executions.json",
        )
        self._cancel_listener_stop = threading.Event()
        self._cancel_listener_ready = threading.Event()
        self._cancel_listener_thread: threading.Thread | None = None
        self._process_factory = _TaskExecutionProcess
        self._ensure_main_connection()

    def _declare_topology(self) -> None:
        self._declare_channel_topology(channel=self._channel)

    def _open_main_connection(self) -> None:
        """建立主任务消费连接并声明队列拓扑。"""
        self._connection = self._pika.BlockingConnection(
            self._pika.URLParameters(self._config.rabbitmq_url)
        )
        self._channel = self._connection.channel()
        self._delivery_connection_lost = False
        self._declare_topology()

    def _close_main_connection(self) -> None:
        """关闭主任务消费连接，忽略清理阶段的连接异常。"""
        connection = self._connection
        self._connection = None
        self._channel = None
        if connection is None or not connection.is_open:
            return
        try:
            connection.close()
        except Exception:
            logger.debug("关闭主任务消费连接时出现异常，已忽略。", exc_info=True)

    def _ensure_main_connection(self) -> None:
        """确保主任务消费连接可用，不可用时持续重试重建。"""
        connection = self._connection
        channel = self._channel
        if (
            not self._delivery_connection_lost
            and connection is not None
            and channel is not None
            and connection.is_open
            and not getattr(channel, "is_closed", False)
        ):
            return

        while True:
            self._close_main_connection()
            try:
                self._open_main_connection()
                logger.info(
                    "主任务消费连接已建立。queue=%s cancel_queue=%s",
                    self._config.task_queue,
                    self._config.task_cancel_queue,
                )
                return
            except Exception:
                logger.exception(
                    "主任务消费连接建立失败，稍后重试。queue=%s",
                    self._config.task_queue,
                )
                time.sleep(max(self._config.poll_interval_sec, 1.0))

    def _mark_main_connection_lost(self, *, reason: str, error: Exception | None = None) -> None:
        """标记主任务消费连接已断开，等待当前任务结束后再重建。"""
        if self._delivery_connection_lost:
            return
        self._delivery_connection_lost = True
        if error is None:
            logger.warning("主任务消费连接已断开，当前消息将等待重投。reason=%s", reason)
        else:
            logger.warning(
                "主任务消费连接已断开，当前消息将等待重投。reason=%s error=%r",
                reason,
                error,
            )
        self._close_main_connection()

    def _handle_main_connection_error(self, *, action: str, error: Exception) -> bool:
        """处理主任务消费连接的可恢复异常。"""
        if not _is_recoverable_connection_exception(error):
            return False
        self._mark_main_connection_lost(reason=action, error=error)
        return True

    def _service_main_connection(self) -> None:
        """在长任务执行期间轮询主连接，维持 RabbitMQ 心跳。"""
        if self._delivery_connection_lost:
            return
        connection = self._connection
        if connection is None or connection.is_closed:
            self._mark_main_connection_lost(reason="任务执行期间检测到主连接已关闭")
            return
        try:
            connection.process_data_events(time_limit=0)
        except Exception as error:
            if self._handle_main_connection_error(
                action="任务执行期间处理 RabbitMQ 心跳",
                error=error,
            ):
                return
            raise

    def _ack_task_delivery(self, *, delivery_tag: int) -> bool:
        """确认任务消息；若连接已断则等待 RabbitMQ 重新投递。"""
        if self._delivery_connection_lost:
            logger.warning(
                "任务消息确认已跳过，主连接已在执行期间断开。delivery_tag=%s",
                delivery_tag,
            )
            return False
        try:
            self._channel.basic_ack(delivery_tag=delivery_tag)
            return True
        except Exception as error:
            if self._handle_main_connection_error(
                action=f"确认任务消息 delivery_tag={delivery_tag}",
                error=error,
            ):
                logger.warning(
                    "任务消息确认失败，等待 RabbitMQ 重新投递。delivery_tag=%s",
                    delivery_tag,
                )
                return False
            raise

    def _nack_task_delivery(self, *, delivery_tag: int, requeue: bool) -> bool:
        """拒绝任务消息；若连接已断则等待 RabbitMQ 重新投递。"""
        if self._delivery_connection_lost:
            logger.warning(
                "任务消息拒绝已跳过，主连接已在执行期间断开。delivery_tag=%s",
                delivery_tag,
            )
            return False
        try:
            self._channel.basic_nack(
                delivery_tag=delivery_tag,
                requeue=requeue,
            )
            return True
        except Exception as error:
            if self._handle_main_connection_error(
                action=f"拒绝任务消息 delivery_tag={delivery_tag}",
                error=error,
            ):
                logger.warning(
                    "任务消息拒绝失败，等待 RabbitMQ 重新投递。delivery_tag=%s",
                    delivery_tag,
                )
                return False
            raise

    def _declare_channel_topology(self, *, channel) -> None:
        channel.exchange_declare(
            exchange=self._config.task_exchange,
            exchange_type="topic",
            durable=True,
        )
        channel.queue_declare(queue=self._config.task_queue, durable=True)
        channel.queue_bind(
            exchange=self._config.task_exchange,
            queue=self._config.task_queue,
            routing_key=self._config.task_routing_key,
        )
        channel.queue_declare(queue=self._config.task_cancel_queue, durable=True)
        channel.queue_bind(
            exchange=self._config.task_exchange,
            queue=self._config.task_cancel_queue,
            routing_key=self._config.task_cancel_routing_key,
        )
        channel.queue_declare(
            queue=self._config.task_artifact_refresh_reply_queue,
            durable=True,
        )
        channel.queue_bind(
            exchange=self._config.task_exchange,
            queue=self._config.task_artifact_refresh_reply_queue,
            routing_key=self._config.task_artifact_refresh_reply_routing_key,
        )

    def run_forever(self) -> None:
        self._ensure_main_connection()
        try:
            self._drain_pending_cancel_messages(max_messages=100)
        except Exception as error:
            if self._handle_main_connection_error(action="启动时拉取取消消息", error=error):
                self._ensure_main_connection()
                self._drain_pending_cancel_messages(max_messages=100)
            else:
                raise
        self._start_cancel_listener()
        logger.info(
            "源码引擎 bridge 已启动，开始轮询任务。queue=%s cancel_queue=%s",
            self._config.task_queue,
            self._config.task_cancel_queue,
        )
        while True:
            self._ensure_main_connection()
            try:
                self._drain_pending_cancel_messages(max_messages=20)
                method_frame, _, body = self._channel.basic_get(
                    queue=self._config.task_queue,
                    auto_ack=False,
                )
            except Exception as error:
                if self._handle_main_connection_error(action="拉取任务消息", error=error):
                    time.sleep(max(self._config.poll_interval_sec, 0.1))
                    continue
                raise
            if method_frame is None:
                time.sleep(self._config.poll_interval_sec)
                continue
            try:
                raw_message = json.loads(body.decode("utf-8"))
                task_message = TaskScanMessage.from_raw(raw_message)
                logger.info(
                    "已拉取源码扫描任务。execution_id=%s session_id=%s delivery_tag=%s redelivered=%s",
                    task_message.execution_id,
                    task_message.session_id,
                    method_frame.delivery_tag,
                    bool(getattr(method_frame, "redelivered", False)),
                )
                self._run_task_message(task_message=task_message)
            except Exception:
                logger.exception("处理源码引擎任务失败。delivery_tag=%s", method_frame.delivery_tag)
                self._nack_task_delivery(
                    delivery_tag=method_frame.delivery_tag,
                    requeue=_should_requeue_current_exception(),
                )
                continue

            self._ack_task_delivery(delivery_tag=method_frame.delivery_tag)

    def close(self) -> None:
        self._cancel_listener_stop.set()
        if self._cancel_listener_thread is not None and self._cancel_listener_thread.is_alive():
            self._cancel_listener_thread.join(
                timeout=max(self._config.poll_interval_sec, 1.0) + 1.0
            )
        self._publisher.close()
        self._close_main_connection()

    def _run_task_message(self, *, task_message: TaskScanMessage) -> None:
        if self._cancellation_registry.is_cancelled(execution_id=task_message.execution_id):
            logger.info(
                "扫描任务在启动前已收到取消指令，跳过执行。execution_id=%s session_id=%s",
                task_message.execution_id,
                task_message.session_id,
            )
            self._cancellation_registry.finish_execution(execution_id=task_message.execution_id)
            return

        if _has_terminal_persisted_result(execution_id=task_message.execution_id):
            logger.info(
                "检测到执行已落盘终态，跳过重复任务执行。execution_id=%s session_id=%s terminal_locked=true",
                task_message.execution_id,
                task_message.session_id,
            )
            return

        if task_message.callback.exchange != self._config.event_exchange:
            logger.warning(
                "任务回调交换机与本地配置不一致，将优先使用任务消息提供的交换机。execution_id=%s configured_exchange=%s callback_exchange=%s",
                task_message.execution_id,
                self._config.event_exchange,
                task_message.callback.exchange,
            )

        logger.info(
            "主进程准备执行源码扫描任务。execution_id=%s session_id=%s task_id=%s callback_exchange=%s callback_routing_key=%s artifact_count=%s",
            task_message.execution_id,
            task_message.session_id,
            task_message.task_id,
            task_message.callback.exchange,
            task_message.callback.routing_key,
            len(task_message.artifacts),
        )
        self._publisher.declare_exchange(exchange=task_message.callback.exchange)
        task_process = self._process_factory(config=self._config, task_message=task_message)
        try:
            task_process.start()
            logger.info(
                "源码扫描子进程已启动。execution_id=%s session_id=%s child_pid=%s parent_pid=%s",
                task_message.execution_id,
                task_message.session_id,
                task_process.pid,
                os.getpid(),
            )
            self._cancellation_registry.register_active_process(
                execution_id=task_message.execution_id,
                process=task_process,
            )
            while task_process.is_alive():
                if self._cancellation_registry.is_cancelled(execution_id=task_message.execution_id):
                    logger.info(
                        "源码扫描任务收到取消指令，开始终止执行子进程。execution_id=%s session_id=%s",
                        task_message.execution_id,
                        task_message.session_id,
                    )
                    _terminate_task_process(task_process=task_process)
                    break
                task_process.join(timeout=max(self._config.poll_interval_sec, 0.1))
                self._service_main_connection()
            task_process.join(timeout=0.1)
            logger.info(
                "源码扫描子进程已结束。execution_id=%s session_id=%s child_pid=%s exitcode=%s",
                task_message.execution_id,
                task_message.session_id,
                task_process.pid,
                task_process.exitcode,
            )
            if self._cancellation_registry.is_cancelled(execution_id=task_message.execution_id):
                logger.info(
                    "源码扫描任务已响应取消指令并停止执行。execution_id=%s session_id=%s",
                    task_message.execution_id,
                    task_message.session_id,
                )
                return
            if task_process.exitcode not in {0, None}:
                raise RuntimeError(
                    "源码扫描子进程异常退出。"
                    f"execution_id={task_message.execution_id} exitcode={task_process.exitcode}"
                )
        finally:
            self._cancellation_registry.finish_execution(execution_id=task_message.execution_id)

    def _start_cancel_listener(self) -> None:
        if self._cancel_listener_thread is not None:
            return
        self._cancel_listener_thread = threading.Thread(
            target=self._cancel_listener_loop,
            name="specter-sourcecode-cancel-listener",
            daemon=True,
        )
        self._cancel_listener_thread.start()
        self._cancel_listener_ready.wait(timeout=max(self._config.poll_interval_sec, 1.0) + 1.0)
        logger.info(
            "取消消息监听线程已启动。thread_name=%s ready=%s queue=%s",
            self._cancel_listener_thread.name,
            self._cancel_listener_ready.is_set(),
            self._config.task_cancel_queue,
        )

    def _cancel_listener_loop(self) -> None:
        while not self._cancel_listener_stop.is_set():
            connection = None
            try:
                connection = self._pika.BlockingConnection(
                    self._pika.URLParameters(self._config.rabbitmq_url)
                )
                channel = connection.channel()
                self._declare_channel_topology(channel=channel)
                self._cancel_listener_ready.set()
                logger.info(
                    "取消消息监听连接已建立。queue=%s thread_name=%s",
                    self._config.task_cancel_queue,
                    threading.current_thread().name,
                )
                while not self._cancel_listener_stop.is_set():
                    method_frame, _, body = channel.basic_get(
                        queue=self._config.task_cancel_queue,
                        auto_ack=False,
                    )
                    if method_frame is None:
                        time.sleep(self._config.poll_interval_sec)
                        continue
                    self._handle_cancel_delivery(
                        channel=channel,
                        method_frame=method_frame,
                        body=body,
                        listener_name="后台监听器",
                    )
            except Exception:
                if self._cancel_listener_stop.is_set():
                    break
                logger.exception(
                    "取消消息监听异常，稍后重连。queue=%s",
                    self._config.task_cancel_queue,
                )
                time.sleep(max(self._config.poll_interval_sec, 1.0))
            finally:
                if connection is not None and connection.is_open:
                    connection.close()

    def _drain_pending_cancel_messages(self, *, max_messages: int) -> None:
        for _ in range(max_messages):
            method_frame, _, body = self._channel.basic_get(
                queue=self._config.task_cancel_queue,
                auto_ack=False,
            )
            if method_frame is None:
                return
            self._handle_cancel_delivery(
                channel=self._channel,
                method_frame=method_frame,
                body=body,
                listener_name="主轮询线程",
            )

    def _handle_cancel_delivery(self, *, channel, method_frame, body: bytes, listener_name: str) -> None:
        try:
            raw_message = json.loads(body.decode("utf-8"))
            cancel_message = TaskCancelMessage.from_raw(raw_message)
            cancelled_running_task = self._cancellation_registry.mark_cancelled(
                execution_id=cancel_message.execution_id,
            )
        except Exception:
            logger.exception(
                "处理取消消息失败。delivery_tag=%s listener=%s",
                method_frame.delivery_tag,
                listener_name,
            )
            channel.basic_nack(
                delivery_tag=method_frame.delivery_tag,
                requeue=_should_requeue_current_exception(),
            )
            return

        channel.basic_ack(delivery_tag=method_frame.delivery_tag)
        if cancelled_running_task:
            logger.info(
                "已接收取消指令并中断运行中的扫描任务。execution_id=%s message_id=%s listener=%s",
                cancel_message.execution_id,
                cancel_message.message_id,
                listener_name,
            )
            return
        logger.info(
            "已接收取消指令，相关扫描任务将在启动前跳过或稍后终止。execution_id=%s message_id=%s listener=%s",
            cancel_message.execution_id,
            cancel_message.message_id,
            listener_name,
        )


def _resolve_execution_terminal_marker(*, execution_id: str) -> Path:
    """返回执行终态标记文件路径。"""

    return Path.cwd() / "reports" / execution_id / ".terminal_state.json"


def _has_terminal_persisted_result(*, execution_id: str) -> bool:
    """判断执行是否已经落盘终态，用于重投消息快速收口。"""

    marker_path = _resolve_execution_terminal_marker(execution_id=execution_id)
    if marker_path.exists():
        return True
    legacy_report_path = marker_path.parent / "penetration_test_report.md"
    return legacy_report_path.exists()


def _should_requeue_current_exception() -> bool:
    exc = sys.exc_info()[1]
    if exc is None:
        return False
    return _is_recoverable_connection_exception(exc)


def _is_recoverable_connection_exception(exc: BaseException) -> bool:
    """判断异常是否表示 RabbitMQ 连接或通道已失效。"""
    try:
        from pika.exceptions import AMQPConnectionError, ChannelWrongStateError, StreamLostError
    except Exception:
        return False
    return isinstance(exc, (AMQPConnectionError, ChannelWrongStateError, StreamLostError))


def _terminate_task_process(*, task_process: _TaskExecutionProcess) -> None:
    """优先优雅终止扫描子进程，超时后强制杀死。"""
    task_process.terminate()
    task_process.join(timeout=5.0)
    if task_process.is_alive():
        logger.warning("扫描子进程在宽限期内未退出，已执行强制终止。")
        task_process.kill()
        task_process.join(timeout=1.0)


def _run_task_execution_process(
    *,
    config: SpecterControlPlaneBridgeConfig,
    task_message: TaskScanMessage,
) -> None:
    """在子进程内执行单次扫描，便于父进程按需终止。"""
    logger.info(
        "源码扫描子进程已启动。execution_id=%s session_id=%s pid=%s parent_pid=%s callback_exchange=%s callback_routing_key=%s",
        task_message.execution_id,
        task_message.session_id,
        multiprocessing.current_process().pid,
        os.getppid(),
        task_message.callback.exchange,
        task_message.callback.routing_key,
    )
    publisher = RabbitMQEventPublisher(rabbitmq_url=config.rabbitmq_url)
    handler = TaskHandler(config=config)
    emitter = TaskEventEmitter(task_message=task_message, publisher=publisher)
    event_loop = asyncio.new_event_loop()
    try:
        publisher.declare_exchange(exchange=task_message.callback.exchange)
        asyncio.set_event_loop(event_loop)
        active_task = event_loop.create_task(handler.handle(task_message=task_message, emitter=emitter))
        event_loop.run_until_complete(active_task)
    finally:
        try:
            event_loop.run_until_complete(event_loop.shutdown_asyncgens())
        finally:
            asyncio.set_event_loop(None)
            event_loop.close()
            publisher.close()
