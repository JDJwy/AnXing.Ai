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

    def declare_exchange(self, *, exchange: str) -> None:
        self.declared_exchanges.append(exchange)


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
