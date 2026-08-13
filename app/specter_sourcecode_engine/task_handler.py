from __future__ import annotations

import asyncio
import contextlib
import json
import hashlib
import logging
import os
import shutil
import tarfile
import tempfile
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx

from app.agents.skill_policy import derive_root_skills
from app.config import Config
from app.specter_sourcecode_engine.artifact_refresh import (
    request_artifact_upload_refresh as request_artifact_upload_refresh_via_mq,
)
from app.specter_sourcecode_engine.config import SpecterControlPlaneBridgeConfig
from app.specter_sourcecode_engine.interaction import (
    InteractionRuntime,
    finalize_interaction_runtime,
)
from app.specter_sourcecode_engine.models import (
    ARTIFACT_UPLOAD_REFRESH_PROTOCOL_MQ_REQUEST_REPLY_V1,
    ArtifactUploadTarget,
    InjectedSkill,
    NetworkTargetInputSpec,
    ScanExecutionRequest,
    SourceArchiveInputSpec,
    TaskScanMessage,
    parse_injected_skills,
)
from app.specter_sourcecode_engine.tracer_bridge import ControlPlaneTracer, TaskEventEmitter
from core.ai_gateway.utils import normalize_model_name_for_runtime


logger = logging.getLogger(__name__)


class ArtifactUploadRefreshFailedError(RuntimeError):
    """结果对象上传地址刷新失败。"""

    def __init__(
        self,
        message: str,
        *,
        error_code: str | None = None,
        http_status: int | None = None,
        expired_at: str | None = None,
    ) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.http_status = http_status
        self.expired_at = expired_at


class TaskHandler:
    """单条扫描任务处理器。"""

    def __init__(self, *, config: SpecterControlPlaneBridgeConfig) -> None:
        self._config = config

    async def handle(
        self,
        *,
        task_message: TaskScanMessage,
        emitter: TaskEventEmitter,
        interaction_runtime: InteractionRuntime | None = None,
    ) -> None:
        workdir = Path(
            tempfile.mkdtemp(prefix="specter-sourcecode-", dir=str(self._config.workdir))
        )
        heartbeat_task: asyncio.Task[None] | None = None
        artifact_upload_summary: dict[str, Any] | None = None
        tracer = ControlPlaneTracer(run_name=task_message.execution_id, emitter=emitter)
        run_dir = _resolve_run_dir(run_name=task_message.execution_id)
        logger.info(
            "扫描任务处理开始。execution_id=%s session_id=%s task_id=%s input_kind=%s workdir=%s artifact_count=%s",
            task_message.execution_id,
            task_message.session_id,
            task_message.task_id,
            task_message.input_kind,
            workdir,
            len(task_message.artifacts),
        )
        if interaction_runtime is not None:
            interaction_runtime.start()
        try:
            emitter.publish(
                event_type="progress",
                payload={"stage": "preparing", "progress": 5, "message": "准备引擎任务"},
            )

            source_root: Path | None = None
            if isinstance(task_message.input_spec, SourceArchiveInputSpec):
                archive_path = await asyncio.to_thread(
                    _download_input_archive,
                    download_url=task_message.input_spec.download_url,
                    destination=workdir / _derive_archive_name(task_message.input_spec.download_url),
                )
                await asyncio.to_thread(
                    _verify_input_archive,
                    archive_path=archive_path,
                    expected_sha256=task_message.input_spec.sha256,
                    expected_size=task_message.input_spec.size,
                )
                emitter.publish(
                    event_type="progress",
                    payload={"stage": "downloading_input", "progress": 15, "message": "源码归档已下载"},
                )
                source_root = await asyncio.to_thread(
                    _extract_input_archive,
                    archive_path=archive_path,
                    destination=workdir / "source",
                )
                emitter.publish(
                    event_type="progress",
                    payload={"stage": "input_ready", "progress": 30, "message": "源码归档已解压"},
                )
            else:
                emitter.publish(
                    event_type="progress",
                    payload={"stage": "input_ready", "progress": 30, "message": "网络目标已就绪"},
                )

            heartbeat_interval_sec = _heartbeat_interval_seconds(task_message=task_message)
            if heartbeat_interval_sec > 0:
                heartbeat_task = asyncio.create_task(
                    _heartbeat_loop(
                        emitter=emitter,
                        interval_sec=heartbeat_interval_sec,
                    )
                )

            run_scan_kwargs: dict[str, Any] = {"task_message": task_message, "tracer": tracer}
            if source_root is not None:
                run_scan_kwargs["source_root"] = source_root
            if interaction_runtime is not None:
                run_scan_kwargs["preserve_runtime"] = True
            await asyncio.to_thread(
                self._run_scan,
                **run_scan_kwargs,
            )

            await _cancel_task(task=heartbeat_task)
            heartbeat_task = None

            emitter.publish(
                event_type="progress",
                payload={
                    "stage": "uploading_artifacts",
                    "progress": 90,
                    "message": "扫描完成，开始上传结果",
                },
            )
            artifact_upload_summary = await asyncio.to_thread(
                self._upload_artifacts,
                task_message=task_message,
                run_dir=run_dir,
                workdir=workdir,
                emitter=emitter,
            )
            _write_terminal_marker(
                run_name=task_message.execution_id,
                status="SUCCEEDED",
            )
            emitter.publish(
                event_type="task_completed",
                payload=_build_task_completed_payload(
                    tracer=tracer,
                    artifact_upload_summary=artifact_upload_summary,
                ),
            )
            if interaction_runtime is not None:
                interaction_runtime.notify_scan_completed()
                await interaction_runtime.wait_until_closed()
                await asyncio.to_thread(finalize_interaction_runtime, tracer=tracer)
            logger.info(
                "扫描任务处理完成。execution_id=%s session_id=%s run_dir=%s",
                task_message.execution_id,
                task_message.session_id,
                run_dir,
            )
        except asyncio.CancelledError:
            logger.info("扫描任务收到取消信号。execution_id=%s", task_message.execution_id)
            raise
        except SystemExit as exc:
            await _cancel_task(task=heartbeat_task)
            heartbeat_task = None
            artifact_upload_summary = await asyncio.to_thread(
                self._upload_artifacts,
                task_message=task_message,
                run_dir=run_dir,
                workdir=workdir,
                emitter=emitter,
            )
            exit_code = exc.code if isinstance(exc.code, int) else 1
            _write_terminal_marker(
                run_name=task_message.execution_id,
                status="FAILED",
                error_code="SPECTER_SOURCECODE_SCAN_EXITED",
                message=f"扫描进程以退出码 {exit_code} 结束。",
            )
            logger.exception(
                "扫描任务退出失败。execution_id=%s exit_code=%s",
                task_message.execution_id,
                exit_code,
            )
            emitter.publish(
                event_type="task_failed",
                payload={
                    "stage": "failed",
                    "error_code": "SPECTER_SOURCECODE_SCAN_EXITED",
                    "message": f"扫描进程以退出码 {exit_code} 结束。",
                    "artifact_uploads": artifact_upload_summary or _empty_artifact_upload_summary(),
                },
            )
            raise
        except Exception as exc:
            await _cancel_task(task=heartbeat_task)
            heartbeat_task = None
            artifact_upload_summary = await asyncio.to_thread(
                self._upload_artifacts,
                task_message=task_message,
                run_dir=run_dir,
                workdir=workdir,
                emitter=emitter,
            )
            _write_terminal_marker(
                run_name=task_message.execution_id,
                status="FAILED",
                error_code="SPECTER_SOURCECODE_TASK_FAILED",
                message=str(exc),
            )
            logger.exception(
                "扫描任务处理失败。execution_id=%s session_id=%s task_id=%s",
                task_message.execution_id,
                task_message.session_id,
                task_message.task_id,
            )
            emitter.publish(
                event_type="task_failed",
                payload={
                    "stage": "failed",
                    "error_code": "SPECTER_SOURCECODE_TASK_FAILED",
                    "message": str(exc),
                    "artifact_uploads": artifact_upload_summary or _empty_artifact_upload_summary(),
                },
            )
            raise
        finally:
            if interaction_runtime is not None:
                interaction_runtime.stop()
            await _cancel_task(task=heartbeat_task)
            _cleanup_workdir(workdir)

    def _run_scan(
        self,
        *,
        task_message: TaskScanMessage,
        tracer: ControlPlaneTracer,
        source_root: Path | None = None,
        preserve_runtime: bool = False,
    ) -> None:
        if task_message.engine_type != self._config.engine_type:
            raise ValueError("任务引擎类型与当前 bridge 配置不匹配。")
        if isinstance(task_message.input_spec, SourceArchiveInputSpec):
            if self._config.engine_type != "specter_sourcecode_agent_engine":
                raise ValueError("当前引擎不支持源码归档任务。")
            if source_root is None:
                raise ValueError("源码归档任务缺少解压后的源码目录。")
            request = self._build_scan_request(task_message=task_message, source_root=source_root)
        else:
            if self._config.engine_type != "specter_pentest_agent_engine":
                raise ValueError("当前引擎不支持网络目标任务。")
            request = self._build_network_scan_request(task_message=task_message)
        env_overrides = self._build_env_overrides(task_message=task_message)
        logger.info(
            "扫描运行参数已构建。execution_id=%s run_name=%s scan_mode=%s max_iterations=%s source_root=%s",
            task_message.execution_id,
            request.run_name,
            request.scan_mode,
            request.max_iterations,
            source_root or "无",
        )
        logger.info(
            "【扫描模式确认】execution_id=%s 当前扫描模式: %s",
            task_message.execution_id,
            request.scan_mode,
        )
        with _temporary_environment(env_overrides):
            self._run_llm_preflight(execution_id=task_message.execution_id)
            self._execute_scan_request(
                request,
                tracer=tracer,
                preserve_runtime=preserve_runtime,
            )

    def _build_scan_request(
        self,
        *,
        task_message: TaskScanMessage,
        source_root: Path,
    ) -> ScanExecutionRequest:
        engine_config = task_message.engine_config if isinstance(task_message.engine_config, dict) else {}
        runtime_config = (
            engine_config.get("runtime", {})
            if isinstance(engine_config.get("runtime"), dict)
            else {}
        )
        targets_info = [
            {
                "type": "local_code",
                "details": {
                    "target_path": str(source_root),
                    "workspace_subdir": "source",
                },
                "original": str(source_root),
            }
        ]
        root_skills = _resolve_root_skills(engine_config=engine_config, targets_info=targets_info)
        injected_skills = _resolve_injected_skills(
            engine_config=engine_config,
            engine_type=self._config.engine_type,
        )
        local_source: dict[str, str] = {
            "source_path": str(source_root),
            "workspace_subdir": "source",
        }
        local_sources = [local_source]
        return ScanExecutionRequest(
            run_name=task_message.execution_id,
            targets_info=targets_info,
            scan_mode=str(engine_config.get("scan_mode", "c_project")),
            instruction=str(engine_config.get("instruction", "")),
            local_sources=local_sources,
            root_skills=root_skills,
            injected_skills=injected_skills,
            max_iterations=int(runtime_config.get("max_iterations", 200)),
            non_interactive=True,
        )

    def _build_network_scan_request(self, *, task_message: TaskScanMessage) -> ScanExecutionRequest:
        input_spec = task_message.input_spec
        if not isinstance(input_spec, NetworkTargetInputSpec):
            raise ValueError("当前任务不是网络目标任务。")
        engine_config = task_message.engine_config if isinstance(task_message.engine_config, dict) else {}
        scan_mode = str(engine_config.get("scan_mode", "pentest"))
        if scan_mode != "pentest":
            raise ValueError("网络目标任务仅支持 pentest 扫描模式。")
        runtime_config = (
            engine_config.get("runtime", {})
            if isinstance(engine_config.get("runtime"), dict)
            else {}
        )
        targets_info: list[dict[str, Any]] = []
        for target in input_spec.targets:
            target_type = target["type"]
            if target_type == "web_application":
                target_value = target["target_url"]
                details = {"target_url": target_value}
            else:
                target_value = target["target_ip"]
                details = {"target_ip": target_value}
            targets_info.append(
                {"type": target_type, "details": details, "original": target_value}
            )
        root_skills = _resolve_root_skills(engine_config=engine_config, targets_info=targets_info)
        injected_skills = _resolve_injected_skills(
            engine_config=engine_config,
            engine_type=self._config.engine_type,
        )
        return ScanExecutionRequest(
            run_name=task_message.execution_id,
            targets_info=targets_info,
            scan_mode=scan_mode,
            instruction=str(engine_config.get("instruction", "")),
            local_sources=[],
            root_skills=root_skills,
            injected_skills=injected_skills,
            max_iterations=int(runtime_config.get("max_iterations", 200)),
            non_interactive=True,
        )

    def _build_env_overrides(self, *, task_message: TaskScanMessage) -> dict[str, str]:
        engine_config = task_message.engine_config if isinstance(task_message.engine_config, dict) else {}
        llm_config = engine_config.get("llm", {}) if isinstance(engine_config.get("llm"), dict) else {}
        perplexity_config = (
            engine_config.get("perplexity", {})
            if isinstance(engine_config.get("perplexity"), dict)
            else {}
        )
        sandbox_config = (
            engine_config.get("sandbox", {})
            if isinstance(engine_config.get("sandbox"), dict)
            else {}
        )
        raw_model_name = _optional_str(llm_config.get("model_name"))
        normalized_model_name = normalize_model_name_for_runtime(raw_model_name)
        overrides = {
            "SPECTER_LLM": normalized_model_name,
            "LLM_API_KEY": _optional_str(llm_config.get("api_key")),
            "LLM_API_BASE": _optional_str(llm_config.get("api_base")),
            "LLM_TIMEOUT": _optional_str(llm_config.get("timeout_sec")),
            "SPECTER_REASONING_EFFORT": _optional_str(llm_config.get("reasoning_effort")),
            "SPECTER_LLM_MAX_RETRIES": _optional_str(llm_config.get("max_retries")),
            "SPECTER_MEMORY_COMPRESSOR_TIMEOUT": _optional_str(
                llm_config.get("memory_compressor_timeout_sec")
            ),
            "PERPLEXITY_API_KEY": _optional_str(perplexity_config.get("api_key")),
            "SPECTER_IMAGE": _optional_str(sandbox_config.get("image")),
            "SPECTER_RUNTIME_BACKEND": _optional_str(sandbox_config.get("backend")),
            "SPECTER_SANDBOX_EXECUTION_TIMEOUT": _optional_str(
                sandbox_config.get("execution_timeout_sec")
            ),
            "SPECTER_SANDBOX_CONNECT_TIMEOUT": _optional_str(
                sandbox_config.get("connect_timeout_sec")
            ),
            "SPECTER_SANDBOX_MODE": _optional_bool_str(sandbox_config.get("sandbox_mode")),
        }
        return {key: value for key, value in overrides.items() if value is not None}

    def _execute_scan_request(
        self,
        request: ScanExecutionRequest,
        *,
        tracer: ControlPlaneTracer,
        preserve_runtime: bool = False,
    ) -> None:
        from app.specter_sourcecode_engine.execution import execute_scan_request

        if preserve_runtime:
            execute_scan_request(
                request,
                tracer=tracer,
                preserve_runtime=True,
            )
            return
        execute_scan_request(
            request,
            tracer=tracer,
        )

    def _run_llm_preflight(self, *, execution_id: str) -> None:
        from core.ai_gateway.client import run_llm_preflight_check, set_completion_mode

        model_name = (Config.get("specter_llm") or "").strip()
        if not model_name:
            raise ValueError("任务缺少 LLM 模型配置，无法执行扫描。")

        api_key = (Config.get("llm_api_key") or "").strip() or None
        api_base = (
            Config.get("llm_api_base")
            or Config.get("openai_api_base")
            or Config.get("litellm_base_url")
            or Config.get("ollama_api_base")
            or ""
        ).strip() or None
        timeout_raw = Config.get("llm_timeout")
        try:
            timeout_sec = int(timeout_raw or "300")
        except (TypeError, ValueError):
            timeout_sec = 300
        timeout_sec = max(5, min(timeout_sec, 60))
        logger.info(
            "扫描 LLM 预检开始。execution_id=%s model=%s timeout_sec=%s",
            execution_id,
            model_name,
            timeout_sec,
        )
        mode = run_llm_preflight_check(
            model_name=model_name,
            timeout_sec=timeout_sec,
            api_key=api_key,
            api_base=api_base,
        )
        set_completion_mode(mode)
        logger.info(
            "扫描 LLM 预检通过。execution_id=%s model=%s mode=%s",
            execution_id,
            model_name,
            mode,
        )

    def _upload_artifacts(
        self,
        *,
        task_message: TaskScanMessage,
        run_dir: Path,
        workdir: Path,
        emitter: TaskEventEmitter,
    ) -> dict[str, Any]:
        summary = _empty_artifact_upload_summary()
        for artifact_target in task_message.artifacts:
            try:
                artifact_path = self._resolve_artifact_path(
                    artifact_target=artifact_target,
                    run_dir=run_dir,
                    workdir=workdir,
                )
            except Exception as exc:
                logger.exception(
                    "结果对象准备失败。execution_id=%s artifact_type=%s bucket=%s object_key=%s",
                    task_message.execution_id,
                    artifact_target.artifact_type,
                    artifact_target.bucket,
                    artifact_target.object_key,
                )
                summary["failed"].append(
                    _build_artifact_failure(
                        artifact_target=artifact_target,
                        error_code="ARTIFACT_PREPARE_FAILED",
                        error_message=str(exc),
                    )
                )
                continue
            if artifact_path is None or not artifact_path.exists():
                logger.info(
                    "结果对象缺失，跳过上传。execution_id=%s artifact_type=%s object_key=%s",
                    task_message.execution_id,
                    artifact_target.artifact_type,
                    artifact_target.object_key,
                )
                summary["skipped"].append(
                    {
                        "artifact_type": artifact_target.artifact_type,
                        "bucket": artifact_target.bucket,
                        "object_key": artifact_target.object_key,
                        "reason": "artifact_missing",
                    }
                )
                continue
            try:
                resolved_upload_url, resolved_content_type = _resolve_artifact_upload_request(
                    config=self._config,
                    task_message=task_message,
                    artifact_target=artifact_target
                )
            except Exception as exc:
                logger.warning(
                    "结果对象上传地址刷新失败，停止上传。execution_id=%s artifact_type=%s bucket=%s object_key=%s error=%s",
                    task_message.execution_id,
                    artifact_target.artifact_type,
                    artifact_target.bucket,
                    artifact_target.object_key,
                    exc,
                )
                summary["failed"].append(
                    _build_artifact_failure_from_exception(
                        artifact_target=artifact_target,
                        exc=exc,
                    )
                )
                continue
            expired_at = _resolve_presigned_upload_expiry(upload_url=resolved_upload_url)
            if expired_at is not None:
                logger.warning(
                    "结果对象上传地址已过期，跳过上传。execution_id=%s artifact_type=%s bucket=%s object_key=%s expired_at=%s",
                    task_message.execution_id,
                    artifact_target.artifact_type,
                    artifact_target.bucket,
                    artifact_target.object_key,
                    expired_at,
                )
                summary["failed"].append(
                    _build_artifact_failure(
                        artifact_target=artifact_target,
                        error_code="UPLOAD_URL_EXPIRED",
                        error_message="结果对象上传地址已过期。",
                        expired_at=expired_at,
                    )
                )
                continue
            try:
                _upload_artifact(
                    upload_url=resolved_upload_url,
                    file_path=artifact_path,
                    content_type=resolved_content_type,
                )
            except Exception as exc:
                logger.warning(
                    "结果对象上传失败。execution_id=%s artifact_type=%s bucket=%s object_key=%s error=%s",
                    task_message.execution_id,
                    artifact_target.artifact_type,
                    artifact_target.bucket,
                    artifact_target.object_key,
                    exc,
                )
                summary["failed"].append(
                    _build_artifact_failure_from_exception(
                        artifact_target=artifact_target,
                        exc=exc,
                    )
                )
                continue
            artifact_sha256 = hashlib.sha256(artifact_path.read_bytes()).hexdigest()
            emitter.publish(
                event_type="artifact_ready",
                payload={
                    "artifact_type": artifact_target.artifact_type,
                    "bucket": artifact_target.bucket,
                    "object_key": artifact_target.object_key,
                    "sha256": artifact_sha256,
                    "size": artifact_path.stat().st_size,
                    "metadata": artifact_target.metadata,
                },
            )
            summary["uploaded"].append(
                {
                    "artifact_type": artifact_target.artifact_type,
                    "bucket": artifact_target.bucket,
                    "object_key": artifact_target.object_key,
                    "sha256": artifact_sha256,
                    "size": artifact_path.stat().st_size,
                }
            )
        _finalize_artifact_upload_summary(summary=summary)
        logger.info(
            "结果对象上传阶段结束。execution_id=%s uploaded=%s skipped=%s failed=%s",
            task_message.execution_id,
            summary["uploaded_count"],
            summary["skipped_count"],
            summary["failed_count"],
        )
        return summary

    def _resolve_artifact_path(
        self,
        *,
        artifact_target: ArtifactUploadTarget,
        run_dir: Path,
        workdir: Path,
    ) -> Path | None:
        if not run_dir.exists() and artifact_target.artifact_type in {
            "report",
            "finding_index",
            "findings_csv",
            "runtime_bundle",
            "run_bundle",
            "finding_detail_bundle",
            "finding_details",
        }:
            return None
        if artifact_target.artifact_type == "report":
            return run_dir / "penetration_test_report.md"
        if artifact_target.artifact_type in {"finding_index", "findings_csv"}:
            return run_dir / "vulnerabilities.csv"
        if artifact_target.artifact_type in {"runtime_bundle", "run_bundle"}:
            return _build_run_bundle(
                run_dir=run_dir,
                output_path=workdir / "artifacts" / "run_bundle.tar.gz",
            )
        if artifact_target.artifact_type in {"finding_detail_bundle", "finding_details"}:
            return _build_finding_detail_bundle(
                run_dir=run_dir,
                output_path=workdir / "artifacts" / "finding_detail_bundle.tar.gz",
            )
        return None


def _resolve_run_dir(*, run_name: str) -> Path:
    return Path.cwd() / "reports" / run_name


def _resolve_terminal_marker_path(*, run_name: str) -> Path:
    """返回执行终态标记路径。"""

    return _resolve_run_dir(run_name=run_name) / ".terminal_state.json"


def _write_terminal_marker(
    *,
    run_name: str,
    status: str,
    error_code: str | None = None,
    message: str | None = None,
) -> None:
    """写入执行终态标记，供重投判重快速收口。"""

    marker_path = _resolve_terminal_marker_path(run_name=run_name)
    marker_path.parent.mkdir(parents=True, exist_ok=True)
    payload: dict[str, Any] = {
        "run_name": run_name,
        "status": status,
        "updated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }
    if error_code:
        payload["error_code"] = error_code
    if message:
        payload["message"] = message
    temp_path = marker_path.with_suffix(f"{marker_path.suffix}.tmp")
    temp_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temp_path.replace(marker_path)


def _empty_artifact_upload_summary() -> dict[str, Any]:
    return {
        "uploaded": [],
        "skipped": [],
        "failed": [],
        "uploaded_count": 0,
        "skipped_count": 0,
        "failed_count": 0,
    }


def _finalize_artifact_upload_summary(*, summary: dict[str, Any]) -> None:
    summary["uploaded_count"] = len(summary["uploaded"])
    summary["skipped_count"] = len(summary["skipped"])
    summary["failed_count"] = len(summary["failed"])


def _build_artifact_failure(
    *,
    artifact_target: ArtifactUploadTarget,
    error_code: str,
    error_message: str,
    http_status: int | None = None,
    expired_at: str | None = None,
) -> dict[str, Any]:
    failure = {
        "artifact_type": artifact_target.artifact_type,
        "bucket": artifact_target.bucket,
        "object_key": artifact_target.object_key,
        "error_code": error_code,
        "error_message": error_message,
    }
    if http_status is not None:
        failure["http_status"] = http_status
    if expired_at is not None:
        failure["expired_at"] = expired_at
    return failure


def _build_artifact_failure_from_exception(
    *,
    artifact_target: ArtifactUploadTarget,
    exc: Exception,
) -> dict[str, Any]:
    if isinstance(exc, ArtifactUploadRefreshFailedError):
        return _build_artifact_failure(
            artifact_target=artifact_target,
            error_code=exc.error_code or "UPLOAD_URL_REFRESH_FAILED",
            error_message=str(exc),
            http_status=exc.http_status,
            expired_at=exc.expired_at,
        )
    http_status: int | None = None
    if isinstance(exc, httpx.HTTPStatusError):
        http_status = exc.response.status_code
    return _build_artifact_failure(
        artifact_target=artifact_target,
        error_code=(
            "ARTIFACT_UPLOAD_HTTP_ERROR" if isinstance(exc, httpx.HTTPStatusError) else "ARTIFACT_UPLOAD_FAILED"
        ),
        error_message=str(exc),
        http_status=http_status,
    )


def _resolve_artifact_upload_request(
    *,
    config: SpecterControlPlaneBridgeConfig,
    task_message: TaskScanMessage,
    artifact_target: ArtifactUploadTarget,
) -> tuple[str, str]:
    refresh_config = artifact_target.upload_url_refresh
    if refresh_config is None:
        return artifact_target.upload_url, artifact_target.content_type
    try:
        refresh_payload = _request_artifact_upload_refresh(
            config=config,
            task_message=task_message,
            artifact_target=artifact_target,
        )
        refreshed_upload_url, refreshed_content_type = _resolve_artifact_upload_refresh_payload(
            task_message=task_message,
            artifact_target=artifact_target,
            payload=refresh_payload,
        )
        logger.info(
            "结果对象上传地址刷新完成。artifact_type=%s bucket=%s object_key=%s expires_in=%s",
            artifact_target.artifact_type,
            artifact_target.bucket,
            artifact_target.object_key,
            refresh_payload.get("upload_url_expires_in", refresh_payload.get("expires_in")),
        )
        return refreshed_upload_url, refreshed_content_type
    except Exception as exc:
        expired_at = _resolve_presigned_upload_expiry(upload_url=artifact_target.upload_url)
        if expired_at is not None:
            raise ArtifactUploadRefreshFailedError(
                "结果对象上传地址刷新失败，且原上传地址已过期。",
                error_code=_extract_refresh_error_code(exc),
                http_status=_extract_http_status(exc),
                expired_at=expired_at,
            ) from exc
        logger.warning(
            "结果对象上传地址刷新失败，回退使用任务消息中的上传地址。artifact_type=%s bucket=%s object_key=%s error=%s",
            artifact_target.artifact_type,
            artifact_target.bucket,
            artifact_target.object_key,
            exc,
        )
        return artifact_target.upload_url, artifact_target.content_type


def _request_artifact_upload_refresh(
    *,
    config: SpecterControlPlaneBridgeConfig,
    task_message: TaskScanMessage,
    artifact_target: ArtifactUploadTarget,
) -> dict[str, Any]:
    refresh_config = artifact_target.upload_url_refresh
    if refresh_config is None:
        raise ValueError("结果对象缺少 upload_url_refresh 配置。")
    if refresh_config.protocol == ARTIFACT_UPLOAD_REFRESH_PROTOCOL_MQ_REQUEST_REPLY_V1:
        return request_artifact_upload_refresh_via_mq(
            rabbitmq_url=config.rabbitmq_url,
            reply_queue_prefix=config.task_artifact_refresh_reply_queue,
            task_message=task_message,
            artifact_target=artifact_target,
        )
    with httpx.Client(trust_env=False, timeout=30) as client:
        response = client.post(
            refresh_config.url,
            json={"refresh_token": refresh_config.refresh_token},
        )
        response.raise_for_status()
        payload = response.json()
    if not isinstance(payload, dict):
        raise ValueError("结果对象上传刷新响应必须是对象。")
    return payload


def _resolve_artifact_upload_refresh_payload(
    *,
    task_message: TaskScanMessage,
    artifact_target: ArtifactUploadTarget,
    payload: dict[str, Any],
) -> tuple[str, str]:
    refresh_config = artifact_target.upload_url_refresh
    if refresh_config is None:
        raise ValueError("结果对象缺少 upload_url_refresh 配置。")
    if refresh_config.protocol == ARTIFACT_UPLOAD_REFRESH_PROTOCOL_MQ_REQUEST_REPLY_V1:
        _validate_artifact_upload_refresh_payload(
            task_message=task_message,
            artifact_target=artifact_target,
            payload=payload,
        )
        assert refresh_config.reply is not None
        event_type = str(payload.get("event_type", "")).strip()
        status = str(payload.get("status", "")).strip()
        if event_type == refresh_config.reply.failure_event_type:
            if status and status != "failed":
                raise ValueError("结果对象上传刷新失败回包 status 不匹配。")
            error_payload = payload.get("error")
            if not isinstance(error_payload, dict):
                raise ValueError("结果对象上传刷新失败回包缺少 error 对象。")
            raise ArtifactUploadRefreshFailedError(
                str(error_payload.get("message", "")).strip() or "结果对象上传地址刷新失败。",
                error_code=(
                    str(error_payload.get("code", "")).strip() or "UPLOAD_URL_REFRESH_FAILED"
                ),
            )
        if event_type != refresh_config.reply.success_event_type:
            raise ValueError("结果对象上传刷新回包 event_type 不受支持。")
        if status and status != "succeeded":
            raise ValueError("结果对象上传刷新成功回包 status 不匹配。")
        refreshed_refresh_token = str(payload.get("refresh_token", "")).strip()
        if not refreshed_refresh_token:
            raise ValueError("结果对象上传刷新成功回包缺少 refresh_token。")

    _validate_artifact_upload_refresh_payload(
        task_message=task_message,
        artifact_target=artifact_target,
        payload=payload,
    )
    refreshed_upload_url = str(payload.get("upload_url", "")).strip()
    if not refreshed_upload_url:
        raise ValueError("结果对象上传刷新响应缺少 upload_url。")
    return refreshed_upload_url, artifact_target.content_type


def _validate_artifact_upload_refresh_payload(
    *,
    task_message: TaskScanMessage,
    artifact_target: ArtifactUploadTarget,
    payload: dict[str, Any],
) -> None:
    task_id = str(payload.get("task_id", "")).strip()
    if task_id and task_id != task_message.task_id:
        raise ValueError("结果对象上传刷新响应 task_id 不匹配。")
    session_id = str(payload.get("session_id", "")).strip()
    if session_id and session_id != task_message.session_id:
        raise ValueError("结果对象上传刷新响应 session_id 不匹配。")
    execution_id = str(payload.get("execution_id", "")).strip()
    if execution_id and execution_id != task_message.execution_id:
        raise ValueError("结果对象上传刷新响应 execution_id 不匹配。")
    artifact_type = str(payload.get("artifact_type", "")).strip()
    if artifact_type and artifact_type != artifact_target.artifact_type:
        raise ValueError("结果对象上传刷新响应 artifact_type 不匹配。")
    bucket = str(payload.get("bucket", "")).strip()
    if bucket and bucket != artifact_target.bucket:
        raise ValueError("结果对象上传刷新响应 bucket 不匹配。")
    object_key = str(payload.get("object_key", "")).strip()
    if object_key and object_key != artifact_target.object_key:
        raise ValueError("结果对象上传刷新响应 object_key 不匹配。")
    content_type = str(payload.get("content_type", "")).strip()
    if content_type and content_type != artifact_target.content_type:
        raise ValueError("结果对象上传刷新响应 content_type 不匹配。")


def _extract_http_status(exc: Exception) -> int | None:
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code
    return None


def _extract_refresh_error_code(exc: Exception) -> str | None:
    if isinstance(exc, ArtifactUploadRefreshFailedError):
        return exc.error_code
    return None


def _resolve_presigned_upload_expiry(*, upload_url: str) -> str | None:
    parsed = urlparse(upload_url)
    query = parse_qs(parsed.query)
    signed_at_raw = query.get("X-Amz-Date", [None])[0]
    expires_raw = query.get("X-Amz-Expires", [None])[0]
    if signed_at_raw is None or expires_raw is None:
        return None
    try:
        signed_at = datetime.strptime(signed_at_raw, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        expires_in = max(int(expires_raw), 0)
    except (TypeError, ValueError):
        return None
    expired_at = signed_at + timedelta(seconds=expires_in)
    if datetime.now(timezone.utc) < expired_at:
        return None
    return expired_at.isoformat().replace("+00:00", "Z")


def _build_task_completed_payload(
    *,
    tracer: ControlPlaneTracer,
    artifact_upload_summary: dict[str, Any] | None,
) -> dict[str, Any]:
    payload = {
        "stage": "completed",
        "summary": _build_summary(tracer=tracer),
        "finding_counts": _count_findings(tracer.vulnerability_reports),
    }
    if artifact_upload_summary is not None:
        payload["artifact_uploads"] = artifact_upload_summary
    return payload


def _derive_archive_name(download_url: str) -> str:
    parsed = urlparse(download_url)
    file_name = Path(parsed.path).name
    return file_name or "source_bundle"


def _download_input_archive(*, download_url: str, destination: Path) -> Path:
    """下载源码归档。"""
    destination.parent.mkdir(parents=True, exist_ok=True)
    with httpx.Client(trust_env=False, timeout=120) as client:
        with client.stream("GET", download_url) as response:
            response.raise_for_status()
            with destination.open("wb") as file:
                for chunk in response.iter_bytes():
                    file.write(chunk)
    return destination


def _verify_input_archive(
    *,
    archive_path: Path,
    expected_sha256: str,
    expected_size: int | None,
) -> None:
    """校验输入归档的大小和摘要。"""
    if expected_size is not None and archive_path.stat().st_size != expected_size:
        raise ValueError("源码归档大小与任务消息声明不一致。")
    normalized_sha256 = expected_sha256.strip().lower()
    if not normalized_sha256:
        return
    actual_sha256 = hashlib.sha256(archive_path.read_bytes()).hexdigest()
    if actual_sha256 != normalized_sha256:
        raise ValueError("源码归档摘要校验失败。")


def _extract_input_archive(*, archive_path: Path, destination: Path) -> Path:
    """解压源码归档，并返回实际源码根目录。"""
    destination.mkdir(parents=True, exist_ok=True)

    if zipfile.is_zipfile(archive_path):
        with zipfile.ZipFile(archive_path) as archive:
            _safe_extract_zip(archive=archive, destination=destination)
    elif tarfile.is_tarfile(archive_path):
        with tarfile.open(archive_path) as archive:
            _safe_extract_tar(archive=archive, destination=destination)
    else:
        raise ValueError(f"暂不支持的源码归档格式: {archive_path.name}")

    return _resolve_source_root(destination)


def _safe_extract_zip(*, archive: zipfile.ZipFile, destination: Path) -> None:
    """安全解压 ZIP，阻止路径穿越。"""
    destination_resolved = destination.resolve()
    for member in archive.infolist():
        member_path = destination / member.filename
        resolved_path = member_path.resolve()
        if (
            not str(resolved_path).startswith(f"{destination_resolved}{os.sep}")
            and resolved_path != destination_resolved
        ):
            raise ValueError("检测到非法 ZIP 路径，已拒绝解压。")
    archive.extractall(destination)


def _safe_extract_tar(*, archive: tarfile.TarFile, destination: Path) -> None:
    """安全解压 TAR，阻止路径穿越。"""
    destination_resolved = destination.resolve()
    for member in archive.getmembers():
        if member.islnk() or member.issym():
            raise ValueError("检测到 TAR 链接条目，已拒绝解压。")
        member_path = destination / member.name
        resolved_path = member_path.resolve()
        if (
            not str(resolved_path).startswith(f"{destination_resolved}{os.sep}")
            and resolved_path != destination_resolved
        ):
            raise ValueError("检测到非法 TAR 路径，已拒绝解压。")
    archive.extractall(destination)


def _resolve_source_root(destination: Path) -> Path:
    """剥离归档外层目录，得到真实源码根目录。"""
    entries = [entry for entry in destination.iterdir() if entry.name != "__MACOSX"]
    if len(entries) == 1 and entries[0].is_dir():
        return entries[0]
    return destination


def _upload_artifact(*, upload_url: str, file_path: Path, content_type: str) -> None:
    """把结果对象上传到控制面的预签名地址。"""
    with httpx.Client(trust_env=False, timeout=120) as client:
        response = client.put(
            upload_url,
            content=file_path.read_bytes(),
            headers={"Content-Type": content_type},
        )
        response.raise_for_status()


def _build_run_bundle(*, run_dir: Path, output_path: Path) -> Path:
    """把完整运行目录打包为 tar.gz。"""
    if not run_dir.exists():
        raise FileNotFoundError(f"运行目录不存在: {run_dir}")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(output_path, mode="w:gz") as archive:
        archive.add(run_dir, arcname=run_dir.name)
    return output_path


def _build_finding_detail_bundle(*, run_dir: Path, output_path: Path) -> Path | None:
    """把漏洞详情目录打包为 tar.gz。"""
    findings_dir = run_dir / "vulnerabilities"
    if not findings_dir.exists():
        return None
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(output_path, mode="w:gz") as archive:
        archive.add(findings_dir, arcname=findings_dir.name)
    return output_path


def _cleanup_workdir(path: Path) -> None:
    """清理临时工作目录。"""
    if path.exists():
        shutil.rmtree(path, ignore_errors=True)


def _build_summary(*, tracer: ControlPlaneTracer) -> str:
    if tracer.scan_results and tracer.scan_results.get("executive_summary"):
        return str(tracer.scan_results["executive_summary"])
    if tracer.vulnerability_reports:
        return f"扫描完成，共发现 {len(tracer.vulnerability_reports)} 条漏洞记录。"
    return "扫描完成。"


def _count_findings(findings: list[dict[str, Any]]) -> dict[str, int]:
    counts = {
        "critical": 0,
        "high": 0,
        "medium": 0,
        "low": 0,
        "info": 0,
    }
    for item in findings:
        severity = str(item.get("severity", "info")).lower()
        counts.setdefault(severity, 0)
        counts[severity] += 1
    return counts


def _heartbeat_interval_seconds(*, task_message: TaskScanMessage) -> int:
    engine_config = task_message.engine_config if isinstance(task_message.engine_config, dict) else {}
    event_policy = (
        engine_config.get("event_policy", {})
        if isinstance(engine_config.get("event_policy"), dict)
        else {}
    )
    interval = event_policy.get("heartbeat_interval_sec", 30)
    return max(int(interval), 0)


def _optional_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _optional_bool_str(value: Any) -> str | None:
    if value is None:
        return None
    return "true" if bool(value) else "false"


def _normalize_skill_list(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    normalized: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str):
            continue
        skill_name = item.strip()
        if not skill_name or skill_name in seen:
            continue
        normalized.append(skill_name)
        seen.add(skill_name)
    return normalized


def _resolve_root_skills(
    *,
    engine_config: dict[str, Any],
    targets_info: list[dict[str, Any]],
) -> list[str]:
    llm_config = engine_config.get("llm", {}) if isinstance(engine_config.get("llm"), dict) else {}
    configured_skills = _normalize_skill_list(llm_config.get("skills"))
    if configured_skills:
        return configured_skills
    scan_mode = engine_config.get("scan_mode", "c_project")
    return derive_root_skills(targets_info, mode_name=scan_mode)


def _resolve_injected_skills(*, engine_config: dict[str, Any], engine_type: str) -> list[InjectedSkill]:
    """读取控制平面下发的任务级技能快照。"""

    return parse_injected_skills(
        engine_config.get("skill_bundle"),
        expected_engine_type="pentest" if engine_type == "specter_pentest_agent_engine" else "source",
    )


@contextlib.contextmanager
def _temporary_environment(overrides: dict[str, str]):
    """临时注入任务级环境变量，结束后恢复。"""
    previous_values = {key: os.environ.get(key) for key in overrides}
    try:
        for key, value in overrides.items():
            os.environ[key] = value
        yield
    finally:
        for key, previous in previous_values.items():
            if previous is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = previous


async def _heartbeat_loop(*, emitter: TaskEventEmitter, interval_sec: int) -> None:
    while True:
        await asyncio.sleep(interval_sec)
        emitter.publish(
            event_type="heartbeat",
            payload={"stage": "running_scan", "message": "引擎任务仍在执行中。"},
        )


async def _cancel_task(*, task: asyncio.Task[None] | None) -> None:
    if task is None:
        return
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
