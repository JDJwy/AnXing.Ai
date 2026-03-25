from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.specter_sourcecode_engine.constants import CANONICAL_ENGINE_TYPE


def _require_non_empty_str(
    raw: dict[str, Any],
    field_name: str,
    *,
    display_name: str | None = None,
) -> str:
    value = str(raw.get(field_name, "")).strip()
    if not value:
        raise ValueError(f"任务消息缺少 {display_name or field_name}。")
    return value


def _parse_engine_type(raw: dict[str, Any]) -> str:
    engine_type = _require_non_empty_str(raw, "engine_type")
    if engine_type != CANONICAL_ENGINE_TYPE:
        raise ValueError(
            "任务消息字段 engine_type 不匹配当前引擎。"
            f" expected={CANONICAL_ENGINE_TYPE} actual={engine_type}"
        )
    return engine_type


@dataclass(slots=True)
class ScanExecutionRequest:
    """源码扫描执行请求。"""

    run_name: str
    targets_info: list[dict[str, Any]]
    scan_mode: str = "deep"
    instruction: str = ""
    local_sources: list[dict[str, str]] = field(default_factory=list)
    max_iterations: int = 300
    non_interactive: bool = True


@dataclass(frozen=True)
class EventCallbackConfig:
    """事件回传配置。"""

    exchange: str
    routing_key: str = "event"

    @classmethod
    def from_raw(cls, raw: dict[str, Any]) -> "EventCallbackConfig":
        exchange = _require_non_empty_str(raw, "exchange", display_name="callback.exchange")
        routing_key = str(raw.get("routing_key", raw.get("routing_key_prefix", ""))).strip()
        if not routing_key:
            raise ValueError("任务消息缺少 callback.routing_key。")
        return cls(
            exchange=exchange,
            routing_key=routing_key,
        )

    def routing_key_for(self, event_type: str) -> str:
        return f"{self.routing_key}.{event_type}"


@dataclass(frozen=True)
class ArtifactUploadRefreshConfig:
    """结果对象上传地址刷新配置。"""

    method: str
    url: str
    refresh_token: str

    @classmethod
    def from_raw(cls, raw: dict[str, Any]) -> "ArtifactUploadRefreshConfig":
        method = str(raw.get("method", "POST")).strip().upper() or "POST"
        if method != "POST":
            raise ValueError("结果对象 upload_url_refresh.method 目前只支持 POST。")
        return cls(
            method=method,
            url=_require_non_empty_str(
                raw,
                "url",
                display_name="artifacts[].upload_url_refresh.url",
            ),
            refresh_token=_require_non_empty_str(
                raw,
                "refresh_token",
                display_name="artifacts[].upload_url_refresh.refresh_token",
            ),
        )


@dataclass(frozen=True)
class ArtifactUploadTarget:
    """结果对象上传目标。"""

    artifact_type: str
    bucket: str
    object_key: str
    content_type: str
    upload_url: str
    upload_url_expires_in: int | None = None
    upload_url_refresh: ArtifactUploadRefreshConfig | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_raw(cls, raw: dict[str, Any]) -> "ArtifactUploadTarget":
        upload_url = str(raw.get("upload_url", "")).strip()
        if not upload_url:
            raise ValueError("结果对象缺少 upload_url。")
        refresh_config = raw.get("upload_url_refresh")
        expires_in = raw.get("upload_url_expires_in")
        return cls(
            artifact_type=str(raw.get("artifact_type", "report")).strip() or "report",
            bucket=str(raw.get("bucket", "")).strip(),
            object_key=str(raw.get("object_key", "")).strip(),
            content_type=str(raw.get("content_type", "application/octet-stream")).strip(),
            upload_url=upload_url,
            upload_url_expires_in=expires_in if isinstance(expires_in, int) else None,
            upload_url_refresh=(
                ArtifactUploadRefreshConfig.from_raw(refresh_config)
                if isinstance(refresh_config, dict)
                else None
            ),
            metadata=raw.get("metadata", {}) if isinstance(raw.get("metadata"), dict) else {},
        )


@dataclass(frozen=True)
class TaskInputSpec:
    """源码输入规格。"""

    bucket: str
    object_key: str
    sha256: str
    size: int | None
    content_type: str
    download_url: str

    @classmethod
    def from_raw(cls, raw: dict[str, Any]) -> "TaskInputSpec":
        download_url = str(raw.get("download_url", "")).strip()
        if not download_url:
            raise ValueError("任务消息缺少 input.download_url。")
        size = raw.get("size")
        return cls(
            bucket=str(raw.get("bucket", "")).strip(),
            object_key=str(raw.get("object_key", "")).strip(),
            sha256=str(raw.get("sha256", "")).strip(),
            size=size if isinstance(size, int) else None,
            content_type=str(raw.get("content_type", "application/octet-stream")).strip(),
            download_url=download_url,
        )


@dataclass(frozen=True)
class TaskScanMessage:
    """引擎扫描任务消息。"""

    message_id: str
    task_id: str
    session_id: str
    execution_id: str
    engine_type: str
    input_spec: TaskInputSpec
    engine_config: dict[str, Any]
    callback: EventCallbackConfig
    artifacts: list[ArtifactUploadTarget]

    @classmethod
    def from_raw(cls, raw: dict[str, Any]) -> "TaskScanMessage":
        engine_config = raw.get("engine_config", raw.get("config", {}))
        if not isinstance(engine_config, dict):
            raise ValueError("任务消息字段 engine_config 必须为对象。")

        raw_artifacts = raw.get("artifacts", [])
        if raw_artifacts is None:
            raw_artifacts = []
        if not isinstance(raw_artifacts, list):
            raise ValueError("任务消息字段 artifacts 必须为数组。")

        execution_id = str(raw.get("execution_id", "")).strip()
        if not execution_id:
            raise ValueError("任务消息缺少 execution_id。")

        return cls(
            message_id=_require_non_empty_str(raw, "message_id"),
            task_id=_require_non_empty_str(raw, "task_id"),
            session_id=_require_non_empty_str(raw, "session_id"),
            execution_id=execution_id,
            engine_type=_parse_engine_type(raw),
            input_spec=TaskInputSpec.from_raw(raw.get("input", {})),
            engine_config=engine_config,
            callback=EventCallbackConfig.from_raw(raw.get("callback", {})),
            artifacts=[ArtifactUploadTarget.from_raw(item) for item in raw_artifacts],
        )


@dataclass(frozen=True)
class TaskCancelMessage:
    """引擎取消任务消息。"""

    message_id: str
    task_id: str
    session_id: str
    execution_id: str
    engine_type: str
    command: str = "cancel"

    @classmethod
    def from_raw(cls, raw: dict[str, Any]) -> "TaskCancelMessage":
        command = str(raw.get("command", "")).strip().lower()
        if command != "cancel":
            raise ValueError("取消消息字段 command 必须为 cancel。")
        execution_id = str(raw.get("execution_id", "")).strip()
        if not execution_id:
            raise ValueError("取消消息缺少 execution_id。")
        return cls(
            message_id=_require_non_empty_str(raw, "message_id"),
            task_id=_require_non_empty_str(raw, "task_id"),
            session_id=_require_non_empty_str(raw, "session_id"),
            execution_id=execution_id,
            engine_type=_parse_engine_type(raw),
            command=command,
        )
