from __future__ import annotations

import json
from types import SimpleNamespace

import app.specter_sourcecode_engine.consumer as consumer_module
from app.specter_sourcecode_engine.models import CANONICAL_ENGINE_TYPE, TaskScanMessage


class _FakeCancellationRegistry:
    def is_cancelled(self, *, execution_id: str) -> bool:
        return False

    def finish_execution(self, *, execution_id: str) -> None:
        return None


class _FakePublisher:
    def __init__(self) -> None:
        self.declared_exchanges: list[str] = []
        self.published: list[dict] = []

    def declare_exchange(self, *, exchange: str) -> None:
        self.declared_exchanges.append(exchange)

    def publish(self, *, exchange: str, routing_key: str, payload: dict) -> None:
        self.published.append(
            {
                "exchange": exchange,
                "routing_key": routing_key,
                "payload": payload,
            }
        )


class _FakeChannel:
    def __init__(self) -> None:
        self.acked: list[int] = []
        self.nacked: list[dict] = []
        self.queue_declarations: list[dict] = []
        self.queue_bindings: list[dict] = []
        self.exchange_declarations: list[dict] = []

    def basic_ack(self, *, delivery_tag: int) -> None:
        self.acked.append(delivery_tag)

    def basic_nack(self, *, delivery_tag: int, requeue: bool) -> None:
        self.nacked.append({"delivery_tag": delivery_tag, "requeue": requeue})

    def exchange_declare(self, *, exchange: str, exchange_type: str, durable: bool) -> None:
        self.exchange_declarations.append(
            {
                "exchange": exchange,
                "exchange_type": exchange_type,
                "durable": durable,
            }
        )

    def queue_declare(self, *, queue: str, durable: bool) -> None:
        self.queue_declarations.append({"queue": queue, "durable": durable})

    def queue_bind(self, *, exchange: str, queue: str, routing_key: str) -> None:
        self.queue_bindings.append(
            {
                "exchange": exchange,
                "queue": queue,
                "routing_key": routing_key,
            }
        )


class _FakeControlProcess:
    pid = 1234

    def __init__(self) -> None:
        self.messages: list[object] = []
        self.closed = False

    def is_alive(self) -> bool:
        return True

    def send_control(self, control_message) -> None:
        self.messages.append(control_message)

    def close_queues(self) -> None:
        self.closed = True

def _build_task_message(*, execution_id: str) -> TaskScanMessage:
    return TaskScanMessage.from_raw(
        {
            "message_id": "msg-1",
            "task_id": "task-1",
            "session_id": "session-1",
            "execution_id": execution_id,
            "engine_type": CANONICAL_ENGINE_TYPE,
            "input": {
                "download_url": "https://example.com/source.zip",
                "sha256": "",
            },
            "callback": {
                "exchange": "engine.event.exchange",
                "routing_key": "event.specter_sourcecode_agent_engine",
            },
            "artifacts": [],
            "engine_config": {},
        }
    )


def test_has_terminal_persisted_result_supports_marker_and_legacy_report(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    execution_id = "exec-marker"
    marker_path = tmp_path / "reports" / execution_id / ".terminal_state.json"
    marker_path.parent.mkdir(parents=True, exist_ok=True)

    marker_path.write_text('{"status": "SUCCEEDED"}\n', encoding="utf-8")
    assert consumer_module._has_terminal_persisted_result(execution_id=execution_id) is True

    marker_path.unlink()
    (marker_path.parent / "penetration_test_report.md").write_text("# Report\n", encoding="utf-8")
    assert consumer_module._has_terminal_persisted_result(execution_id=execution_id) is True


def test_run_task_message_skips_when_terminal_marker_exists(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    execution_id = "exec-skip"
    marker_path = tmp_path / "reports" / execution_id / ".terminal_state.json"
    marker_path.parent.mkdir(parents=True, exist_ok=True)
    marker_payload = {
        "run_name": execution_id,
        "status": "SUCCEEDED",
    }
    marker_path.write_text(json.dumps(marker_payload, ensure_ascii=False), encoding="utf-8")

    consumer = consumer_module.TaskConsumer.__new__(consumer_module.TaskConsumer)
    consumer._cancellation_registry = _FakeCancellationRegistry()
    consumer._publisher = _FakePublisher()
    consumer._config = SimpleNamespace(event_exchange="engine.event.exchange", poll_interval_sec=0.1)

    def _unexpected_process_factory(**kwargs):
        raise AssertionError("检测到终态标记后不应再次启动子进程")

    consumer._process_factory = _unexpected_process_factory

    task_message = _build_task_message(execution_id=execution_id)
    consumer._run_task_message(task_message=task_message)

    assert consumer._publisher.declared_exchanges == []


def test_declare_channel_topology_includes_control_queue() -> None:
    consumer = consumer_module.TaskConsumer.__new__(consumer_module.TaskConsumer)
    consumer._config = SimpleNamespace(
        task_exchange="engine.task.exchange",
        task_queue="engine.task.specter_sourcecode_agent_engine",
        task_routing_key="task.scan.specter_sourcecode_agent_engine",
        task_cancel_queue="engine.task.cancel.specter_sourcecode_agent_engine",
        task_cancel_routing_key="task.cancel.specter_sourcecode_agent_engine",
        task_control_queue="engine.task.control.specter_sourcecode_agent_engine",
        task_control_routing_key="task.control.specter_sourcecode_agent_engine",
        task_artifact_refresh_reply_queue=(
            "engine.task.artifact_refresh.specter_sourcecode_agent_engine"
        ),
        task_artifact_refresh_reply_routing_key=(
            "artifact.upload_url.refresh.reply.specter_sourcecode_agent_engine"
        ),
    )
    channel = _FakeChannel()

    consumer._declare_channel_topology(channel=channel)

    assert {
        "queue": "engine.task.control.specter_sourcecode_agent_engine",
        "durable": True,
    } in channel.queue_declarations
    assert {
        "exchange": "engine.task.exchange",
        "queue": "engine.task.control.specter_sourcecode_agent_engine",
        "routing_key": "task.control.specter_sourcecode_agent_engine",
    } in channel.queue_bindings


def test_handle_control_delivery_routes_to_registered_runtime() -> None:
    consumer = consumer_module.TaskConsumer.__new__(consumer_module.TaskConsumer)
    consumer._interaction_registry = consumer_module._InteractionRuntimeRegistry()
    consumer._publisher = _FakePublisher()
    consumer._config = SimpleNamespace(event_exchange="engine.event.exchange")
    process = _FakeControlProcess()
    consumer._interaction_registry.register_runtime(
        execution_id="exec-1",
        session_id="session-1",
        process=process,
    )
    channel = _FakeChannel()
    method_frame = SimpleNamespace(delivery_tag=99)
    body = json.dumps(
        {
            "message_id": "msg-1",
            "command": "user_message",
            "task_id": "task-1",
            "session_id": "session-1",
            "execution_id": "exec-1",
            "engine_type": CANONICAL_ENGINE_TYPE,
            "content": "继续关注鉴权逻辑",
            "created_at": "2026-05-26T10:00:00Z",
        }
    ).encode("utf-8")

    consumer._handle_control_delivery(
        channel=channel,
        method_frame=method_frame,
        body=body,
        listener_name="测试监听器",
    )

    assert channel.acked == [99]
    assert not consumer._publisher.published
    assert len(process.messages) == 1
    assert process.messages[0].command == "user_message"


def test_handle_control_delivery_publishes_runtime_missing_when_unregistered() -> None:
    consumer = consumer_module.TaskConsumer.__new__(consumer_module.TaskConsumer)
    consumer._interaction_registry = consumer_module._InteractionRuntimeRegistry()
    consumer._publisher = _FakePublisher()
    consumer._config = SimpleNamespace(event_exchange="engine.event.exchange")
    channel = _FakeChannel()
    method_frame = SimpleNamespace(delivery_tag=100)
    body = json.dumps(
        {
            "message_id": "msg-2",
            "command": "user_message",
            "task_id": "task-1",
            "session_id": "session-1",
            "execution_id": "missing-exec",
            "engine_type": CANONICAL_ENGINE_TYPE,
            "content": "总结风险",
            "created_at": "2026-05-26T10:00:00Z",
        }
    ).encode("utf-8")

    consumer._handle_control_delivery(
        channel=channel,
        method_frame=method_frame,
        body=body,
        listener_name="测试监听器",
    )

    assert channel.acked == [100]
    assert consumer._publisher.declared_exchanges == ["engine.event.exchange"]
    assert consumer._publisher.published[0]["routing_key"] == (
        "event.specter_sourcecode_agent_engine.runtime_missing"
    )
    assert consumer._publisher.published[0]["payload"]["event_type"] == "runtime_missing"
