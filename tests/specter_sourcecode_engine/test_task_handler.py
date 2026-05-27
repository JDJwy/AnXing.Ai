from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import httpx
import pytest

import app.specter_sourcecode_engine.task_handler as task_handler_module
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
        task_control_queue="engine.task.control.specter_sourcecode_agent_engine",
        task_control_routing_key="task.control.specter_sourcecode_agent_engine",
        task_artifact_refresh_reply_queue="engine.task.artifact_refresh.specter_sourcecode_agent_engine",
        task_artifact_refresh_reply_routing_key=(
            "artifact.upload_url.refresh.reply.specter_sourcecode_agent_engine"
        ),
        event_exchange="engine.event.exchange",
        workdir=tmp_path / "bridge-workdir",
        poll_interval_sec=0.1,
    )


def _build_task_message(
    *,
    with_refresh: bool = False,
    report_upload_url: str = "https://example.com/upload/report",
    finding_upload_url: str = "https://example.com/upload/csv",
    rag_enabled: bool | None = None,
    rag_source_identity: str | None = None,
    llm_skills: Any | None = None,
    input_bucket: str = "",
    input_object_key: str = "",
    input_sha256: str = "",
) -> TaskScanMessage:
    report_artifact: dict[str, object] = {
        "artifact_type": "report",
        "bucket": "reports",
        "object_key": "penetration_test_report.md",
        "content_type": "text/markdown",
        "upload_url": report_upload_url,
    }
    finding_artifact: dict[str, object] = {
        "artifact_type": "finding_index",
        "bucket": "reports",
        "object_key": "vulnerabilities.csv",
        "content_type": "text/csv",
        "upload_url": finding_upload_url,
    }
    if with_refresh:
        report_artifact.update(
            {
                "upload_url_expires_in": 86400,
                "upload_url_refresh": {
                    "protocol": "mq_request_reply.v1",
                    "refresh_token": "refresh-report-token",
                    "request": {
                        "event_type": "artifact.upload_url.refresh.request",
                        "exchange": "engine.request.exchange",
                        "routing_key": "artifact.upload_url.refresh.request",
                        "timeout_sec": 120,
                    },
                    "reply": {
                        "success_event_type": "artifact.upload_url.refresh.succeeded",
                        "failure_event_type": "artifact.upload_url.refresh.failed",
                        "exchange": "engine.task.exchange",
                        "routing_key": "artifact.upload_url.refresh.reply.specter_sourcecode_agent_engine",
                    },
                },
            }
        )
        finding_artifact.update(
            {
                "upload_url_expires_in": 86400,
                "upload_url_refresh": {
                    "protocol": "mq_request_reply.v1",
                    "refresh_token": "refresh-finding-token",
                    "request": {
                        "event_type": "artifact.upload_url.refresh.request",
                        "exchange": "engine.request.exchange",
                        "routing_key": "artifact.upload_url.refresh.request",
                        "timeout_sec": 120,
                    },
                    "reply": {
                        "success_event_type": "artifact.upload_url.refresh.succeeded",
                        "failure_event_type": "artifact.upload_url.refresh.failed",
                        "exchange": "engine.task.exchange",
                        "routing_key": "artifact.upload_url.refresh.reply.specter_sourcecode_agent_engine",
                    },
                },
            }
        )
    rag_config: dict[str, object] = {}
    if rag_enabled is not None:
        rag_config["enabled"] = rag_enabled
    if rag_source_identity is not None:
        rag_config["source_identity"] = rag_source_identity

    llm_config: dict[str, object] = {
        "model_name": "openai/gpt-5",
        "api_key": "secret",
        "api_base": "https://example.com/v1",
    }
    if llm_skills is not None:
        llm_config["skills"] = llm_skills

    return TaskScanMessage.from_raw(
        {
            "message_id": "msg-1",
            "task_id": "task-1",
            "session_id": "session-1",
            "execution_id": "exec-1",
            "engine_type": CANONICAL_ENGINE_TYPE,
            "input": {
                "download_url": "https://example.com/source.zip",
                "bucket": input_bucket,
                "object_key": input_object_key,
                "sha256": input_sha256,
            },
            "callback": {
                "exchange": "engine.event.exchange",
                "routing_key": "event.specter_sourcecode_agent_engine",
            },
            "artifacts": [report_artifact, finding_artifact],
            "engine_config": {
                "instruction": "Focus on auth",
                "scan_mode": "standard",
                "runtime": {"max_iterations": 42},
                "llm": llm_config,
                "embedding": {
                    "provider": "openai",
                    "model": "text-embedding-3-small",
                    "api_base": "https://example.com/embed",
                    "api_key": "embedding-secret",
                },
                "perplexity": {"api_key": "perplexity-secret"},
                "event_policy": {"heartbeat_interval_sec": 0},
                "rag": rag_config,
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
    assert request.root_skills == ["root_agent", "owasp_router"]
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
    assert env_overrides["EMBEDDING_PROVIDER"] == "openai"
    assert env_overrides["EMBEDDING_MODEL"] == "text-embedding-3-small"
    assert env_overrides["EMBEDDING_BASE_URL"] == "https://example.com/embed"
    assert env_overrides["EMBEDDING_API_KEY"] == "embedding-secret"
    assert env_overrides["PERPLEXITY_API_KEY"] == "perplexity-secret"


def test_build_env_overrides_disables_rag_when_rag_enabled_is_false(tmp_path) -> None:
    handler = TaskHandler(config=_build_config(tmp_path))
    task_message = _build_task_message(rag_enabled=False)

    env_overrides = handler._build_env_overrides(task_message=task_message)

    assert env_overrides["RAG_AUTO_INDEX"] == "false"
    assert env_overrides["RAG_BUILD_MODE"] == "off"


def test_build_env_overrides_enables_rag_when_rag_enabled_is_true(tmp_path) -> None:
    handler = TaskHandler(config=_build_config(tmp_path))
    task_message = _build_task_message(rag_enabled=True)

    env_overrides = handler._build_env_overrides(task_message=task_message)

    assert env_overrides["RAG_AUTO_INDEX"] == "true"
    assert env_overrides["RAG_BUILD_MODE"] == "auto"


def test_build_scan_request_uses_explicit_rag_source_identity(tmp_path) -> None:
    handler = TaskHandler(config=_build_config(tmp_path))
    task_message = _build_task_message(rag_source_identity="tenant/proj/target@v1")
    source_root = tmp_path / "source"
    source_root.mkdir()

    request = handler._build_scan_request(task_message=task_message, source_root=source_root)

    assert request.local_sources == [
        {
            "source_path": str(source_root),
            "workspace_subdir": "source",
            "source_identity": "tenant/proj/target@v1",
        }
    ]


def test_build_scan_request_derives_rag_source_identity_from_input_spec(tmp_path) -> None:
    handler = TaskHandler(config=_build_config(tmp_path))
    task_message = _build_task_message(
        input_bucket="sources",
        input_object_key="demo/project/source.zip",
        input_sha256="ABCDEF1234",
    )
    source_root = tmp_path / "source"
    source_root.mkdir()

    request = handler._build_scan_request(task_message=task_message, source_root=source_root)

    assert request.local_sources == [
        {
            "source_path": str(source_root),
            "workspace_subdir": "source",
            "source_identity": "sources/demo/project/source.zip@abcdef1234",
        }
    ]


def test_build_scan_request_uses_explicit_llm_skills(tmp_path) -> None:
    handler = TaskHandler(config=_build_config(tmp_path))
    task_message = _build_task_message(llm_skills=["code_rag", "deep", "code_rag", " "])
    source_root = tmp_path / "source"
    source_root.mkdir()

    request = handler._build_scan_request(task_message=task_message, source_root=source_root)

    assert request.root_skills == ["code_rag", "deep"]


def test_build_scan_request_falls_back_when_llm_skills_invalid(tmp_path) -> None:
    handler = TaskHandler(config=_build_config(tmp_path))
    task_message = _build_task_message(llm_skills="code_rag,deep")
    source_root = tmp_path / "source"
    source_root.mkdir()

    request = handler._build_scan_request(task_message=task_message, source_root=source_root)

    assert request.root_skills == ["root_agent", "owasp_router"]


def test_run_scan_calls_bridge_execution_adapter(monkeypatch, tmp_path) -> None:
    handler = TaskHandler(config=_build_config(tmp_path))
    task_message = _build_task_message()
    source_root = tmp_path / "source"
    source_root.mkdir()
    tracer = object()
    captured: dict[str, object] = {}
    preflight_env: dict[str, str | None] = {}

    def fake_execute_scan_request(request: ScanExecutionRequest, *, tracer) -> None:
        captured["request"] = request
        captured["tracer"] = tracer

    def fake_run_llm_preflight(*, execution_id: str) -> None:
        captured["preflight_execution_id"] = execution_id
        preflight_env["SPECTER_LLM"] = os.getenv("SPECTER_LLM")
        preflight_env["LLM_API_BASE"] = os.getenv("LLM_API_BASE")

    monkeypatch.setattr(
        "app.specter_sourcecode_engine.execution.execute_scan_request",
        fake_execute_scan_request,
    )
    monkeypatch.setattr(handler, "_run_llm_preflight", fake_run_llm_preflight)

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
    assert captured["preflight_execution_id"] == "exec-1"
    assert preflight_env["SPECTER_LLM"] == "openai/gpt-5"
    assert preflight_env["LLM_API_BASE"] == "https://example.com/v1"


def test_run_llm_preflight_uses_current_env(monkeypatch, tmp_path) -> None:
    handler = TaskHandler(config=_build_config(tmp_path))
    captured: dict[str, object] = {}
    selected_modes: list[str] = []

    def fake_preflight(*, model_name: str, timeout_sec: int, api_key, api_base):
        captured["model_name"] = model_name
        captured["timeout_sec"] = timeout_sec
        captured["api_key"] = api_key
        captured["api_base"] = api_base
        return "stream"

    monkeypatch.setenv("SPECTER_LLM", "openai/gpt-5.2")
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_API_BASE", "https://example.com/v1")
    monkeypatch.setenv("LLM_TIMEOUT", "40")
    monkeypatch.setattr("core.ai_gateway.client.run_llm_preflight_check", fake_preflight)
    monkeypatch.setattr("core.ai_gateway.client.set_completion_mode", selected_modes.append)

    handler._run_llm_preflight(execution_id="exec-1")

    assert captured == {
        "model_name": "openai/gpt-5.2",
        "timeout_sec": 40,
        "api_key": "k",
        "api_base": "https://example.com/v1",
    }
    assert selected_modes == ["stream"]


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


def test_upload_artifacts_uses_refreshed_upload_url(monkeypatch, tmp_path) -> None:
    config = _build_config(tmp_path)
    config.workdir.mkdir(parents=True, exist_ok=True)
    handler = TaskHandler(config=config)
    task_message = _build_task_message(with_refresh=True)
    emitter = RecordingEmitter()
    _, _, run_dir = _prepare_handle_environment(tmp_path)

    refreshed_urls: list[str] = []

    def fake_request_artifact_upload_refresh(*, config, task_message, artifact_target):
        refreshed_url = f"{artifact_target.upload_url}/refreshed"
        refreshed_urls.append(refreshed_url)
        return {
            "task_id": task_message.task_id,
            "session_id": task_message.session_id,
            "execution_id": task_message.execution_id,
            "event_type": "artifact.upload_url.refresh.succeeded",
            "status": "succeeded",
            "artifact_type": artifact_target.artifact_type,
            "bucket": artifact_target.bucket,
            "object_key": artifact_target.object_key,
            "content_type": artifact_target.content_type,
            "upload_url": refreshed_url,
            "upload_url_expires_in": 86400,
            "refresh_token": f"next-{artifact_target.artifact_type}-token",
        }

    uploaded_urls: list[str] = []

    def fake_upload_artifact(*, upload_url: str, file_path: Path, content_type: str) -> None:
        uploaded_urls.append(upload_url)

    monkeypatch.setattr(
        "app.specter_sourcecode_engine.task_handler._request_artifact_upload_refresh",
        fake_request_artifact_upload_refresh,
    )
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

    assert summary["uploaded_count"] == 2
    assert uploaded_urls == refreshed_urls


def test_resolve_artifact_upload_request_falls_back_to_original_url(monkeypatch) -> None:
    config = _build_config(Path("/tmp"))
    task_message = _build_task_message(with_refresh=True)
    artifact_target = task_message.artifacts[0]

    def fake_request_artifact_upload_refresh(*, config, task_message, artifact_target):
        raise RuntimeError("refresh failed")

    monkeypatch.setattr(
        task_handler_module,
        "_request_artifact_upload_refresh",
        fake_request_artifact_upload_refresh,
    )

    upload_url, content_type = task_handler_module._resolve_artifact_upload_request(
        config=config,
        task_message=task_message,
        artifact_target=artifact_target
    )

    assert upload_url == artifact_target.upload_url
    assert content_type == artifact_target.content_type


def test_resolve_artifact_upload_request_raises_when_refresh_fails_and_original_url_expired(
    monkeypatch,
) -> None:
    config = _build_config(Path("/tmp"))
    task_message = _build_task_message(
        with_refresh=True,
        report_upload_url=(
            "https://example.com/upload/report"
            "?X-Amz-Date=20200101T000000Z&X-Amz-Expires=60"
        ),
    )
    artifact_target = task_message.artifacts[0]

    def fake_request_artifact_upload_refresh(*, config, task_message, artifact_target):
        return {
            "task_id": task_message.task_id,
            "session_id": task_message.session_id,
            "execution_id": task_message.execution_id,
            "event_type": "artifact.upload_url.refresh.failed",
            "status": "failed",
            "artifact_type": artifact_target.artifact_type,
            "error": {
                "code": "ARTIFACT_UPLOAD_REFRESH_UNAVAILABLE",
                "message": "当前执行已结束，不能再刷新结果对象上传地址。",
            },
        }

    monkeypatch.setattr(
        task_handler_module,
        "_request_artifact_upload_refresh",
        fake_request_artifact_upload_refresh,
    )

    with pytest.raises(task_handler_module.ArtifactUploadRefreshFailedError) as exc_info:
        task_handler_module._resolve_artifact_upload_request(
            config=config,
            task_message=task_message,
            artifact_target=artifact_target
        )
    assert exc_info.value.error_code == "ARTIFACT_UPLOAD_REFRESH_UNAVAILABLE"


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


def _read_terminal_marker(*, run_dir: Path) -> dict:
    marker_path = run_dir / ".terminal_state.json"
    return json.loads(marker_path.read_text(encoding="utf-8"))


@pytest.mark.asyncio
async def test_handle_writes_success_terminal_marker(monkeypatch, tmp_path) -> None:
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
        lambda *, upload_url, file_path, content_type: None,
    )

    await handler.handle(task_message=task_message, emitter=emitter)

    marker = _read_terminal_marker(run_dir=run_dir)
    assert marker["run_name"] == task_message.execution_id
    assert marker["status"] == "SUCCEEDED"


@pytest.mark.asyncio
async def test_handle_writes_failed_terminal_marker(monkeypatch, tmp_path) -> None:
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
        lambda *, upload_url, file_path, content_type: None,
    )

    with pytest.raises(RuntimeError, match="scan boom"):
        await handler.handle(task_message=task_message, emitter=emitter)

    marker = _read_terminal_marker(run_dir=run_dir)
    assert marker["run_name"] == task_message.execution_id
    assert marker["status"] == "FAILED"
    assert marker["error_code"] == "SPECTER_SOURCECODE_TASK_FAILED"
