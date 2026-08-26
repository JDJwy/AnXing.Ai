"""控制平面 bridge 的多进程日志路由和任务上下文。"""

from __future__ import annotations

import logging
import multiprocessing
import sys
from dataclasses import dataclass
from logging.handlers import QueueHandler, QueueListener
from typing import Any

from core.foundation.logging_context import get_logging_context, task_logging_context


_ENGINE_DISPLAY_NAMES = {
    "specter_sourcecode_agent_engine": "源代码",
    "specter_pentest_agent_engine": "渗透测试",
}


class _TaskContextFilter(logging.Filter):
    """为每条日志补充引擎和任务身份，保证 formatter 始终可用。"""

    def filter(self, record: logging.LogRecord) -> bool:
        context = get_logging_context()
        for field_name, value in context.items():
            if not hasattr(record, field_name):
                setattr(record, field_name, value)
        return True


class _ConsoleNoiseFilter(logging.Filter):
    """屏蔽正常运行时无须人工关注的消息总线成功日志。"""

    _NOISY_LOGGER_PREFIXES = (
        "pika",
        "app.specter_sourcecode_engine.publisher",
        "app.specter_sourcecode_engine.tracer_bridge",
    )

    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno >= logging.WARNING:
            return True
        return not record.name.startswith(self._NOISY_LOGGER_PREFIXES)


class _BridgeConsoleFormatter(logging.Formatter):
    """把扫描运行日志渲染为便于终端阅读的任务块。"""

    def format(self, record: logging.LogRecord) -> str:
        prefix = self._format_prefix(record)
        title = getattr(record, "log_block_title", None)
        if title:
            return self._format_block(record=record, prefix=prefix, title=str(title))

        message = record.getMessage()
        formatted = f"{prefix} {message}"
        if record.exc_info:
            formatted = f"{formatted}\n{self.formatException(record.exc_info)}"
        if record.stack_info:
            formatted = f"{formatted}\n{self.formatStack(record.stack_info)}"
        return _indent_multiline(formatted, first_line=False)

    def _format_prefix(self, record: logging.LogRecord) -> str:
        timestamp = f"{self.formatTime(record, '%H:%M:%S')}.{int(record.msecs):03d}"
        engine_type = str(getattr(record, "engine_type", "-"))
        engine_name = _ENGINE_DISPLAY_NAMES.get(engine_type, engine_type)
        execution_id = str(getattr(record, "execution_id", "-"))
        short_execution_id = execution_id[:8] if execution_id != "-" else "-"
        agent_id = str(getattr(record, "agent_id", "-"))
        short_agent_id = agent_id[:8] if agent_id != "-" else "-"
        global_iteration = str(getattr(record, "global_iteration", "-"))
        global_iteration_text = f" total={global_iteration}" if global_iteration != "-" else ""
        return (
            f"{timestamp} {record.levelname:<7} "
            f"[{engine_name} exec={short_execution_id} agent={short_agent_id}"
            f"{global_iteration_text} pid={record.process}]"
        )

    def _format_block(self, *, record: logging.LogRecord, prefix: str, title: str) -> str:
        lines = [f"{prefix} ┌─ {title} " + "─" * max(1, 42 - len(title))]
        correlation = _format_correlation(record)
        if correlation:
            lines.append("    ├─ 关联信息")
            lines.extend(_format_section_content(correlation))
        for section_title, content in getattr(record, "log_block_sections", []):
            lines.append(f"    ├─ {section_title}")
            lines.extend(_format_section_content(content))
        message = record.getMessage()
        if message:
            lines.append("    ├─ 补充信息")
            lines.extend(_format_section_content(message))
        if record.exc_info:
            lines.append("    ├─ 异常堆栈")
            lines.extend(_format_section_content(self.formatException(record.exc_info)))
        lines.append("    └" + "─" * 58)
        return "\n".join(lines)


def _format_section_content(content: Any) -> list[str]:
    text = str(content) if content is not None else "[empty]"
    lines = text.splitlines() or ["[empty]"]
    return [f"    │  {line}" if line else "    │" for line in lines]


def _indent_multiline(text: str, *, first_line: bool) -> str:
    lines = text.splitlines()
    if not lines:
        return text
    start = 0 if first_line else 1
    for index in range(start, len(lines)):
        lines[index] = f"    {lines[index]}"
    return "\n".join(lines)


def _format_correlation(record: logging.LogRecord) -> str:
    fields = (
        ("累计总轮次", "global_iteration"),
        ("执行", "execution_id"),
        ("会话", "session_id"),
        ("Agent", "agent_id"),
        ("Agent 名称", "agent_name"),
        ("父 Agent", "parent_agent_id"),
        ("轮次", "iteration"),
        ("LLM 请求", "llm_request_id"),
        ("工具调用", "tool_call_id"),
    )
    lines = [f"{label}: {getattr(record, field_name)}" for label, field_name in fields
             if getattr(record, field_name, "-") not in {None, "", "-"}]
    return "\n".join(lines)


@dataclass
class BridgeLoggingRuntime:
    """父进程持有的日志队列和唯一输出监听器。"""

    queue: Any
    listener: QueueListener

    def close(self) -> None:
        """停止唯一的终端输出监听器。"""
        self.listener.stop()
        try:
            self.queue.close()
            self.queue.join_thread()
        except (AttributeError, OSError):
            pass


def configure_bridge_logging(*, level: int = logging.INFO) -> BridgeLoggingRuntime:
    """配置父进程日志，使父子进程的记录由同一监听器串行输出。"""
    log_queue = multiprocessing.Queue()
    listener = QueueListener(log_queue, _build_console_handler(level=level))
    listener.start()
    _configure_root_queue_handler(log_queue=log_queue, level=level)
    logging.getLogger("pika").setLevel(logging.WARNING)
    logging.getLogger("amqp").setLevel(logging.WARNING)
    return BridgeLoggingRuntime(queue=log_queue, listener=listener)


def configure_child_process_logging(*, log_queue: Any | None, level: int = logging.INFO) -> None:
    """让扫描子进程把日志回传给父进程唯一监听器。"""
    if log_queue is None:
        _configure_root_stream_handler(level=level)
        return
    _configure_root_queue_handler(log_queue=log_queue, level=level)


def _configure_root_queue_handler(*, log_queue: Any, level: int) -> None:
    root_logger = logging.getLogger()
    for handler in list(root_logger.handlers):
        root_logger.removeHandler(handler)
        try:
            handler.close()
        except OSError:
            pass
    queue_handler = QueueHandler(log_queue)
    queue_handler.addFilter(_TaskContextFilter())
    root_logger.addHandler(queue_handler)
    root_logger.setLevel(level)


def _build_console_handler(*, level: int) -> logging.Handler:
    handler = logging.StreamHandler(stream=sys.stderr)
    handler.setLevel(level)
    handler.addFilter(_TaskContextFilter())
    handler.addFilter(_ConsoleNoiseFilter())
    handler.setFormatter(_BridgeConsoleFormatter())
    return handler


def _configure_root_stream_handler(*, level: int) -> None:
    root_logger = logging.getLogger()
    for handler in list(root_logger.handlers):
        root_logger.removeHandler(handler)
        try:
            handler.close()
        except OSError:
            pass
    root_logger.addHandler(_build_console_handler(level=level))
    root_logger.setLevel(level)
