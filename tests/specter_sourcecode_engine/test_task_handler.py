from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from app.specter_sourcecode_engine.config import (
    DEFAULT_RABBITMQ_URL,
    SpecterControlPlaneBridgeConfig,
)
from app.specter_sourcecode_engine.models import (
    CANONICAL_ENGINE_TYPE,
    ScanExecutionRequest,
    TaskScanMessage,
)
from app.specter_sourcecode_engine.task_handler import TaskHandler


class RecordingEmitter:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    def publish(self, *, event_type: str, payload: dict) -> None:
        self.events.append((event_type, payload))


def _build_config(tmp_path: Path) -> SpecterControlPlaneBridgeConfig:
    return SpecterControlPlaneBridgeConfig(
        rabbitmq_url=DEFAULT_RABBITMQ_URL,
        task_exchange="engine.task.exchange",
        task_queue="engine.task.specter_sourcecode_agent_engine",
        task_routing_key="task.scan.specter_sourcecode_agent_engine",
        task_cancel_queue="engine.task.cancel.specter_sourcecode_agent_engine",
        task_cancel_routing_key="task.cancel.specter_sourcecode_agent_engine",
        event_exchange="engine.event.exchange",
        workdir=tmp_path / "bridge-workdir",
        poll_interval_sec=0.1,
    )


def _build_task_message() -> TaskScanMessage:
    return TaskScanMessage.from_raw(
        {
            "message_id": "msg-1",
            "task_id": "task-1",
            "session_id": "session-1",
            "execution_id": "exec-1",
            "engine_type": CANONICAL_ENGINE_TYPE,
            "input": {
                "download_url": "https://example.com/source.zip",
                "sha256": "",
            },
            "callback": {
                "exchange": "engine.event.exchange",
                "routing_key": "event.specter_sourcecode_agent_engine",
            },
            "artifacts": [
                {
                    "artifact_type": "report",
                    "bucket": "reports",
                    "object_key": "penetration_test_report.md",
                    "content_type": "text/markdown",
                    "upload_url": "https://example.com/upload/report",
                },
                {
                    "artifact_type": "finding_index",
                    "bucket": "reports",
                    "object_key": "vulnerabilities.csv",
                    "content_type": "text/csv",
                    "upload_url": "https://example.com/upload/csv",
                },
            ],
            "engine_config": {
                "instruction": "Focus on auth",
                "scan_mode": "standard",
                "runtime": {"max_iterations": 42},
                "llm": {
                    "model_name": "openai/gpt-5",
                    "api_key": "secret",
                    "api_base": "https://example.com/v1",
                },
                "event_policy": {"heartbeat_interval_sec": 0},
            },
        }
    )


def _build_upload_http_error(url: str) -> httpx.HTTPStatusError:
    request = httpx.Request("PUT", url)
    response = httpx.Response(403, request=request)
    return httpx.HTTPStatusError("403 Forbidden", request=request, response=response)


def _prepare_handle_environment(tmp_path: Path) -> tuple[Path, Path, Path]:
    archive_path = tmp_path / "source.zip"
    archive_path.write_bytes(b"PK\x03\x04")
    source_root = tmp_path / "source"
    source_root.mkdir(parents=True, exist_ok=True)
    run_dir = tmp_path / "reports" / "exec-1"
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "penetration_test_report.md").write_text("# Report\n", encoding="utf-8")
    (run_dir / "vulnerabilities.csv").write_text(
        "id,title,severity,timestamp,file\n",
        encoding="utf-8",
    )
    return archive_path, source_root, run_dir


def test_build_scan_request_and_env_overrides(tmp_path) -> None:
    handler = TaskHandler(config=_build_config(tmp_path))
    task_message = _build_task_message()
    source_root = tmp_path / "source"
    source_root.mkdir()

    request = handler._build_scan_request(task_message=task_message, source_root=source_root)
    env_overrides = handler._build_env_overrides(task_message=task_message)

    assert isinstance(request, ScanExecutionRequest)
    assert request.run_name == "exec-1"
    assert request.max_iterations == 42
    assert request.targets_info[0]["details"]["workspace_subdir"] == "source"
    assert request.local_sources == [
        {
            "source_path": str(source_root),
            "workspace_subdir": "source",
        }
    ]
    assert request.non_interactive is True
    assert env_overrides["SPECTER_LLM"] == "openai/gpt-5"
    assert env_overrides["LLM_API_KEY"] == "secret"
    assert env_overrides["LLM_API_BASE"] == "https://example.com/v1"


def test_run_scan_calls_bridge_execution_adapter(monkeypatch, tmp_path) -> None:
    handler = TaskHandler(config=_build_config(tmp_path))
    task_message = _build_task_message()
    source_root = tmp_path / "source"
    source_root.mkdir()
    tracer = object()
    captured: dict[str, object] = {}

    def fake_execute_scan_request(request: ScanExecutionRequest, *, tracer) -> None:
        captured["request"] = request
        captured["tracer"] = tracer

    monkeypatch.setattr(
        "app.specter_sourcecode_engine.execution.execute_scan_request",
        fake_execute_scan_request,
    )

    handler._run_scan(
        task_message=task_message,
        source_root=source_root,
        tracer=tracer,
    )

    request = captured["request"]
    assert isinstance(request, ScanExecutionRequest)
    assert request.run_name == "exec-1"
    assert request.targets_info[0]["details"]["target_path"] == str(source_root)
    assert captured["tracer"] is tracer


def test_upload_artifacts_emits_ready_events(monkeypatch, tmp_path) -> None:
    config = _build_config(tmp_path)
    config.workdir.mkdir(parents=True, exist_ok=True)
    handler = TaskHandler(config=config)
    task_message = _build_task_message()
    emitter = RecordingEmitter()
    run_dir = tmp_path / "reports" / "exec-1"
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "penetration_test_report.md").write_text("# Report\n", encoding="utf-8")
    (run_dir / "vulnerabilities.csv").write_text(
        "id,title,severity,timestamp,file\n",
        encoding="utf-8",
    )

    uploaded_paths: list[Path] = []

    def fake_upload_artifact(*, upload_url: str, file_path: Path, content_type: str) -> None:
        uploaded_paths.append(file_path)
    monkeypatch.setattr(
        "app.specter_sourcecode_engine.task_handler._upload_artifact",
        fake_upload_artifact,
    )

    handler._upload_artifacts(
        task_message=task_message,
        run_dir=run_dir,
        workdir=tmp_path / "workdir",
        emitter=emitter,
    )

    event_types = [event_type for event_type, _ in emitter.events]
    assert event_types == ["artifact_ready", "artifact_ready"]
    assert len(uploaded_paths) == 2


def test_upload_artifacts_records_failures_without_raising(monkeypatch, tmp_path) -> None:
    config = _build_config(tmp_path)
    config.workdir.mkdir(parents=True, exist_ok=True)
    handler = TaskHandler(config=config)
    task_message = _build_task_message()
    emitter = RecordingEmitter()
    _, _, run_dir = _prepare_handle_environment(tmp_path)

    def fake_upload_artifact(*, upload_url: str, file_path: Path, content_type: str) -> None:
        raise _build_upload_http_error(upload_url)

    monkeypatch.setattr(
        "app.specter_sourcecode_engine.task_handler._upload_artifact",
        fake_upload_artifact,
    )

    summary = handler._upload_artifacts(
        task_message=task_message,
        run_dir=run_dir,
        workdir=tmp_path / "workdir",
        emitter=emitter,
    )

    assert summary["uploaded_count"] == 0
    assert summary["failed_count"] == 2
    assert [item["error_code"] for item in summary["failed"]] == [
        "ARTIFACT_UPLOAD_HTTP_ERROR",
        "ARTIFACT_UPLOAD_HTTP_ERROR",
    ]
    assert emitter.events == []


@pytest.mark.asyncio
async def test_handle_completes_when_artifact_upload_fails(monkeypatch, tmp_path) -> None:
    config = _build_config(tmp_path)
    config.workdir.mkdir(parents=True, exist_ok=True)
    handler = TaskHandler(config=config)
    task_message = _build_task_message()
    emitter = RecordingEmitter()
    archive_path, source_root, run_dir = _prepare_handle_environment(tmp_path)

    async def immediate_to_thread(func, /, *args, **kwargs):
        return func(*args, **kwargs)

    monkeypatch.setattr(
        "app.specter_sourcecode_engine.task_handler.asyncio.to_thread",
        immediate_to_thread,
    )
    monkeypatch.setattr(
        "app.specter_sourcecode_engine.task_handler._download_input_archive",
        lambda *, download_url, destination: archive_path,
    )
    monkeypatch.setattr(
        "app.specter_sourcecode_engine.task_handler._verify_input_archive",
        lambda *, archive_path, expected_sha256, expected_size: None,
    )
    monkeypatch.setattr(
        "app.specter_sourcecode_engine.task_handler._extract_input_archive",
        lambda *, archive_path, destination: source_root,
    )
    monkeypatch.setattr(
        "app.specter_sourcecode_engine.task_handler._resolve_run_dir",
        lambda *, run_name: run_dir,
    )
    monkeypatch.setattr(
        handler,
        "_run_scan",
        lambda *, task_message, source_root, tracer: None,
    )
    monkeypatch.setattr(
        "app.specter_sourcecode_engine.task_handler._upload_artifact",
        lambda *, upload_url, file_path, content_type: (_ for _ in ()).throw(
            _build_upload_http_error(upload_url)
        ),
    )

    await handler.handle(task_message=task_message, emitter=emitter)

    event_types = [event_type for event_type, _ in emitter.events]
    assert "task_completed" in event_types
    assert "task_failed" not in event_types
    completed_payload = next(
        payload for event_type, payload in emitter.events if event_type == "task_completed"
    )
    assert completed_payload["artifact_uploads"]["failed_count"] == 2
    assert completed_payload["artifact_uploads"]["uploaded_count"] == 0


@pytest.mark.asyncio
async def test_handle_preserves_scan_failure_when_artifact_upload_also_fails(
    monkeypatch, tmp_path
) -> None:
    config = _build_config(tmp_path)
    config.workdir.mkdir(parents=True, exist_ok=True)
    handler = TaskHandler(config=config)
    task_message = _build_task_message()
    emitter = RecordingEmitter()
    archive_path, source_root, run_dir = _prepare_handle_environment(tmp_path)

    async def immediate_to_thread(func, /, *args, **kwargs):
        return func(*args, **kwargs)

    monkeypatch.setattr(
        "app.specter_sourcecode_engine.task_handler.asyncio.to_thread",
        immediate_to_thread,
    )
    monkeypatch.setattr(
        "app.specter_sourcecode_engine.task_handler._download_input_archive",
        lambda *, download_url, destination: archive_path,
    )
    monkeypatch.setattr(
        "app.specter_sourcecode_engine.task_handler._verify_input_archive",
        lambda *, archive_path, expected_sha256, expected_size: None,
    )
    monkeypatch.setattr(
        "app.specter_sourcecode_engine.task_handler._extract_input_archive",
        lambda *, archive_path, destination: source_root,
    )
    monkeypatch.setattr(
        "app.specter_sourcecode_engine.task_handler._resolve_run_dir",
        lambda *, run_name: run_dir,
    )

    def fake_run_scan(*, task_message, source_root, tracer) -> None:
        raise RuntimeError("scan boom")

    monkeypatch.setattr(handler, "_run_scan", fake_run_scan)
    monkeypatch.setattr(
        "app.specter_sourcecode_engine.task_handler._upload_artifact",
        lambda *, upload_url, file_path, content_type: (_ for _ in ()).throw(
            _build_upload_http_error(upload_url)
        ),
    )

    with pytest.raises(RuntimeError, match="scan boom"):
        await handler.handle(task_message=task_message, emitter=emitter)

    event_types = [event_type for event_type, _ in emitter.events]
    assert "task_failed" in event_types
    assert "task_completed" not in event_types
    failed_payload = next(payload for event_type, payload in emitter.events if event_type == "task_failed")
    assert failed_payload["message"] == "scan boom"
    assert failed_payload["artifact_uploads"]["failed_count"] == 2
