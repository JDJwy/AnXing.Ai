from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.specter_sourcecode_engine.constants import CANONICAL_ENGINE_TYPE

ARTIFACT_UPLOAD_REFRESH_PROTOCOL_HTTP_POST_LEGACY = "http_post_legacy"
ARTIFACT_UPLOAD_REFRESH_PROTOCOL_MQ_REQUEST_REPLY_V1 = "mq_request_reply.v1"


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


def _require_positive_int(
    raw: dict[str, Any],
    field_name: str,
    *,
    display_name: str | None = None,
) -> int:
    value = raw.get(field_name)
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"任务消息缺少 {display_name or field_name}，或其值无效。")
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
    scan_mode: str = "c_project"
    instruction: str = ""
    local_sources: list[dict[str, str]] = field(default_factory=list)
    root_skills: list[str] = field(default_factory=list)
    max_iterations: int = 200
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
class ArtifactUploadRefreshRequestConfig:
    """结果对象上传地址刷新请求配置。"""

    event_type: str
    exchange: str
    routing_key: str
    timeout_sec: int

    @classmethod
    def from_raw(cls, raw: dict[str, Any]) -> "ArtifactUploadRefreshRequestConfig":
        return cls(
            event_type=_require_non_empty_str(
                raw,
                "event_type",
                display_name="artifacts[].upload_url_refresh.request.event_type",
            ),
            exchange=_require_non_empty_str(
                raw,
                "exchange",
                display_name="artifacts[].upload_url_refresh.request.exchange",
            ),
            routing_key=_require_non_empty_str(
                raw,
                "routing_key",
                display_name="artifacts[].upload_url_refresh.request.routing_key",
            ),
            timeout_sec=_require_positive_int(
                raw,
                "timeout_sec",
                display_name="artifacts[].upload_url_refresh.request.timeout_sec",
            ),
        )


@dataclass(frozen=True)
class ArtifactUploadRefreshReplyConfig:
    """结果对象上传地址刷新回包配置。"""

    success_event_type: str
    failure_event_type: str
    exchange: str
    routing_key: str

    @classmethod
    def from_raw(cls, raw: dict[str, Any]) -> "ArtifactUploadRefreshReplyConfig":
        return cls(
            success_event_type=_require_non_empty_str(
                raw,
                "success_event_type",
                display_name="artifacts[].upload_url_refresh.reply.success_event_type",
            ),
            failure_event_type=_require_non_empty_str(
                raw,
                "failure_event_type",
                display_name="artifacts[].upload_url_refresh.reply.failure_event_type",
            ),
            exchange=_require_non_empty_str(
                raw,
                "exchange",
                display_name="artifacts[].upload_url_refresh.reply.exchange",
            ),
            routing_key=_require_non_empty_str(
                raw,
                "routing_key",
                display_name="artifacts[].upload_url_refresh.reply.routing_key",
            ),
        )


@dataclass(frozen=True)
class ArtifactUploadRefreshConfig:
    """结果对象上传地址刷新配置。"""

    protocol: str
    refresh_token: str
    request: ArtifactUploadRefreshRequestConfig | None = None
    reply: ArtifactUploadRefreshReplyConfig | None = None
    method: str | None = None
    url: str | None = None

    @classmethod
    def from_raw(cls, raw: dict[str, Any]) -> "ArtifactUploadRefreshConfig":
        protocol = str(raw.get("protocol", "")).strip()
        if protocol:
            if protocol != ARTIFACT_UPLOAD_REFRESH_PROTOCOL_MQ_REQUEST_REPLY_V1:
                raise ValueError("结果对象 upload_url_refresh.protocol 目前只支持 mq_request_reply.v1。")
            request_raw = raw.get("request")
            if not isinstance(request_raw, dict):
                raise ValueError("结果对象 upload_url_refresh.request 必须为对象。")
            reply_raw = raw.get("reply")
            if not isinstance(reply_raw, dict):
                raise ValueError("结果对象 upload_url_refresh.reply 必须为对象。")
            return cls(
                protocol=protocol,
                refresh_token=_require_non_empty_str(
                    raw,
                    "refresh_token",
                    display_name="artifacts[].upload_url_refresh.refresh_token",
                ),
                request=ArtifactUploadRefreshRequestConfig.from_raw(request_raw),
                reply=ArtifactUploadRefreshReplyConfig.from_raw(reply_raw),
            )

        method = str(raw.get("method", "POST")).strip().upper() or "POST"
        if method != "POST":
            raise ValueError("结果对象 upload_url_refresh.method 目前只支持 POST。")
        return cls(
            protocol=ARTIFACT_UPLOAD_REFRESH_PROTOCOL_HTTP_POST_LEGACY,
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


@dataclass(frozen=True)
class TaskControlMessage:
    """引擎交互控制消息。"""

    message_id: str
    command: str
    task_id: str
    session_id: str
    execution_id: str
    engine_type: str
    created_at: str
    target_agent_id: str | None = None
    content: str | None = None

    @classmethod
    def from_raw(cls, raw: dict[str, Any]) -> "TaskControlMessage":
        command = str(raw.get("command", "")).strip().lower()
        if command not in {"user_message", "end_interaction"}:
            raise ValueError("控制消息字段 command 必须为 user_message 或 end_interaction。")

        execution_id = str(raw.get("execution_id", "")).strip()
        if not execution_id:
            raise ValueError("控制消息缺少 execution_id。")

        content = str(raw.get("content", "")).strip()
        if command == "user_message" and not content:
            raise ValueError("控制消息 user_message 缺少 content。")

        target_agent_id = _optional_control_str(raw.get("target_agent_id"))

        return cls(
            message_id=_require_non_empty_str(raw, "message_id"),
            command=command,
            task_id=_require_non_empty_str(raw, "task_id"),
            session_id=_require_non_empty_str(raw, "session_id"),
            execution_id=execution_id,
            engine_type=_parse_engine_type(raw),
            created_at=_require_non_empty_str(raw, "created_at"),
            target_agent_id=target_agent_id,
            content=content or None,
        )


def _optional_control_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in {"none", "null"}:
        return None
    return text
