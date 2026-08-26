"""bridge 多进程日志路由测试。"""

from __future__ import annotations

import logging
import multiprocessing
import contextvars
import threading
from logging.handlers import QueueListener

from core.foundation.logging_context import agent_logging_context, get_logging_context
from app.specter_sourcecode_engine.logging import (
    _BridgeConsoleFormatter,
    _ConsoleNoiseFilter,
    configure_child_process_logging,
    task_logging_context,
)


class _CollectQueue:
    def __init__(self) -> None:
        self.records: list[logging.LogRecord] = []

    def put_nowait(self, record: logging.LogRecord) -> None:
        self.records.append(record)


class _CollectHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


def _emit_child_log(log_queue: multiprocessing.Queue, execution_id: str) -> None:
    configure_child_process_logging(log_queue=log_queue)
    with task_logging_context(
        engine_type="specter_sourcecode_agent_engine",
        execution_id=execution_id,
        session_id=f"session-{execution_id}",
    ):
        logging.getLogger("test.bridge.logging.child").info("子进程扫描日志")


def test_child_log_record_keeps_task_context() -> None:
    root_logger = logging.getLogger()
    original_handlers = list(root_logger.handlers)
    original_level = root_logger.level
    log_queue = _CollectQueue()
    try:
        configure_child_process_logging(log_queue=log_queue)
        with task_logging_context(
            engine_type="specter_pentest_agent_engine",
            execution_id="execution-1",
            session_id="session-1",
        ):
            logging.getLogger("test.bridge.logging").info("子进程日志")
    finally:
        for handler in list(root_logger.handlers):
            root_logger.removeHandler(handler)
            handler.close()
        for handler in original_handlers:
            root_logger.addHandler(handler)
        root_logger.setLevel(original_level)

    assert len(log_queue.records) == 1
    record = log_queue.records[0]
    assert record.engine_type == "specter_pentest_agent_engine"
    assert record.execution_id == "execution-1"
    assert record.session_id == "session-1"


def test_queue_listener_receives_task_context_from_multiple_child_processes() -> None:
    log_queue = multiprocessing.Queue()
    handler = _CollectHandler()
    listener = QueueListener(log_queue, handler)
    processes = [
        multiprocessing.Process(target=_emit_child_log, args=(log_queue, execution_id))
        for execution_id in ("execution-1", "execution-2")
    ]
    try:
        for process in processes:
            process.start()
        for process in processes:
            process.join(timeout=5)
            assert process.exitcode == 0
        listener.start()
    finally:
        listener.stop()
        log_queue.close()
        log_queue.join_thread()

    assert {record.execution_id for record in handler.records} == {
        "execution-1",
        "execution-2",
    }
    assert all(record.engine_type == "specter_sourcecode_agent_engine" for record in handler.records)


def test_console_formatter_renders_a_readable_task_block() -> None:
    record = logging.LogRecord(
        name="core.ai_gateway.session_engine",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="",
        args=(),
        exc_info=None,
    )
    record.engine_type = "specter_sourcecode_agent_engine"
    record.execution_id = "0104c6d9-5e6b-419d-8f5b-24d9e12de07f"
    record.session_id = "session-1"
    record.log_block_title = "LLM 响应完成"
    record.log_block_sections = [
        ("调用结果", "模型: test-model\n耗时: 12ms"),
        ("模型输出", "完整响应内容"),
    ]

    text = _BridgeConsoleFormatter().format(record)

    assert "[源代码 exec=0104c6d9" in text
    assert "┌─ LLM 响应完成" in text
    assert "│  模型: test-model" in text
    assert "│  完整响应内容" in text


def test_console_noise_filter_hides_only_successful_transport_logs() -> None:
    noise_filter = _ConsoleNoiseFilter()
    success = logging.LogRecord(
        name="app.specter_sourcecode_engine.publisher",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="事件发布完成",
        args=(),
        exc_info=None,
    )
    failure = logging.LogRecord(
        name="app.specter_sourcecode_engine.publisher",
        level=logging.ERROR,
        pathname=__file__,
        lineno=1,
        msg="事件发布失败",
        args=(),
        exc_info=None,
    )

    assert not noise_filter.filter(success)
    assert noise_filter.filter(failure)


def test_task_context_is_preserved_when_a_subagent_thread_is_started() -> None:
    observed_context: dict[str, str] = {}

    def _capture_context() -> None:
        with agent_logging_context(
            agent_id="agent-child",
            agent_name="代码架构映射智能体",
            parent_agent_id="agent-root",
        ):
            observed_context.update(get_logging_context())

    with task_logging_context(
        engine_type="specter_sourcecode_agent_engine",
        execution_id="execution-1",
        session_id="session-1",
    ):
        parent_context = contextvars.copy_context()
        thread = threading.Thread(target=parent_context.run, args=(_capture_context,))
        thread.start()
        thread.join(timeout=5)

    assert not thread.is_alive()
    assert observed_context == {
        "engine_type": "specter_sourcecode_agent_engine",
        "execution_id": "execution-1",
        "session_id": "session-1",
        "agent_id": "agent-child",
        "agent_name": "代码架构映射智能体",
        "parent_agent_id": "agent-root",
        "iteration": "-",
        "global_iteration": "-",
    }
