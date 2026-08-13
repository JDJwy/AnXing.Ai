from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import ipaddress
import re
from typing import Any
from urllib.parse import urlparse

from app.specter_sourcecode_engine.constants import CANONICAL_ENGINE_TYPE

ARTIFACT_UPLOAD_REFRESH_PROTOCOL_HTTP_POST_LEGACY = "http_post_legacy"
ARTIFACT_UPLOAD_REFRESH_PROTOCOL_MQ_REQUEST_REPLY_V1 = "mq_request_reply.v1"

_SKILL_BUNDLE_MAX_ITEMS = 5
_SKILL_BUNDLE_MAX_CONTENT_CHARS = 64_000
_SKILL_ALIAS_PATTERN = re.compile(r"^[a-z][a-z0-9_]{2,63}$")


@dataclass(frozen=True)
class InjectedSkill:
    """控制平面随任务下发、仅对本次执行有效的技能快照。"""

    id: str
    alias: str
    name: str
    engine_type: str
    content: str
    version: int | None = None
    sha256: str | None = None

    @classmethod
    def from_raw(cls, raw: object, *, expected_engine_type: str) -> "InjectedSkill":
        if not isinstance(raw, dict):
            raise ValueError("engine_config.skill_bundle 中的技能必须为对象。")
        skill_id = _require_non_empty_str(raw, "id", display_name="skill_bundle[].id")
        alias = _require_non_empty_str(raw, "alias", display_name="skill_bundle[].alias")
        if not _SKILL_ALIAS_PATTERN.fullmatch(alias):
            raise ValueError(
                "skill_bundle[].alias 必须是 3-64 位小写字母、数字或下划线，且以字母开头。"
            )
        name = _require_non_empty_str(raw, "name", display_name="skill_bundle[].name")
        engine_type = _require_non_empty_str(
            raw,
            "engine_type",
            display_name="skill_bundle[].engine_type",
        )
        if engine_type != expected_engine_type:
            raise ValueError(
                "任务技能不适用于当前引擎。"
                f" expected={expected_engine_type} actual={engine_type}"
            )
        content = _require_non_empty_str(raw, "content", display_name="skill_bundle[].content")
        if len(content) > _SKILL_BUNDLE_MAX_CONTENT_CHARS:
            raise ValueError("skill_bundle[].content 超过单个技能正文最大长度。")
        version = raw.get("version")
        if version is not None and (
            isinstance(version, bool) or not isinstance(version, int) or version < 1
        ):
            raise ValueError("skill_bundle[].version 必须是正整数。")
        sha256 = raw.get("sha256")
        if sha256 is not None:
            if not isinstance(sha256, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", sha256):
                raise ValueError("skill_bundle[].sha256 必须是 SHA-256 十六进制字符串。")
            if sha256.lower() != hashlib.sha256(content.encode("utf-8")).hexdigest():
                raise ValueError("skill_bundle[].sha256 与技能正文不匹配。")
        return cls(
            skill_id,
            alias,
            name,
            engine_type,
            content,
            version,
            sha256.lower() if isinstance(sha256, str) else None,
        )


def parse_injected_skills(raw: object, *, expected_engine_type: str) -> list[InjectedSkill]:
    """解析并校验任务级技能快照。"""

    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError("任务消息字段 engine_config.skill_bundle 必须为数组。")
    if len(raw) > _SKILL_BUNDLE_MAX_ITEMS:
        raise ValueError(f"engine_config.skill_bundle 最多允许 {_SKILL_BUNDLE_MAX_ITEMS} 个技能。")
    skills = [
        InjectedSkill.from_raw(item, expected_engine_type=expected_engine_type)
        for item in raw
    ]
    if len({item.alias for item in skills}) != len(skills):
        raise ValueError("engine_config.skill_bundle 中存在重复的技能 alias。")
    return skills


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


def _parse_engine_type(
    raw: dict[str, Any],
    *,
    expected_engine_type: str = CANONICAL_ENGINE_TYPE,
) -> str:
    engine_type = _require_non_empty_str(raw, "engine_type")
    if engine_type != expected_engine_type:
        raise ValueError(
            "任务消息字段 engine_type 不匹配当前引擎。"
            f" expected={expected_engine_type} actual={engine_type}"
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
    injected_skills: list[InjectedSkill] = field(default_factory=list)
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
class SourceArchiveInputSpec:
    """源码输入规格。"""

    bucket: str
    object_key: str
    sha256: str
    size: int | None
    content_type: str
    download_url: str

    @classmethod
    def from_raw(cls, raw: dict[str, Any]) -> "SourceArchiveInputSpec":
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


# 保留旧的公开类型名，避免既有调用方导入失败。
TaskInputSpec = SourceArchiveInputSpec


@dataclass(frozen=True)
class NetworkTargetInputSpec:
    """网络目标输入规格。"""

    targets: list[dict[str, str]]

    @classmethod
    def from_raw(cls, raw: dict[str, Any]) -> "NetworkTargetInputSpec":
        raw_targets = raw.get("targets")
        if not isinstance(raw_targets, list) or not raw_targets:
            raise ValueError("网络目标任务缺少 input.targets。")

        targets: list[dict[str, str]] = []
        for index, item in enumerate(raw_targets):
            if not isinstance(item, dict):
                raise ValueError(f"网络目标 input.targets[{index}] 必须为对象。")
            target_type = str(item.get("type", "")).strip()
            if target_type == "web_application":
                value = str(item.get("target_url", item.get("target", ""))).strip()
                targets.append({"type": target_type, "target_url": _normalize_web_target(value)})
            elif target_type == "ip_address":
                value = str(item.get("target_ip", item.get("target", ""))).strip()
                try:
                    normalized_ip = str(ipaddress.ip_address(value))
                except ValueError as exc:
                    raise ValueError(f"网络目标 input.targets[{index}] 的 IP 地址无效。") from exc
                targets.append({"type": target_type, "target_ip": normalized_ip})
            else:
                raise ValueError(f"网络目标 input.targets[{index}] 的 type 无效。")
        return cls(targets=targets)


def _normalize_web_target(value: str) -> str:
    if not value:
        raise ValueError("网络目标缺少 URL 或域名。")
    candidate = value if "://" in value else f"https://{value}"
    parsed = urlparse(candidate)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("网络目标 URL 或域名无效。")
    if parsed.username or parsed.password:
        raise ValueError("网络目标 URL 不允许包含用户名或密码。")
    return candidate


@dataclass(frozen=True)
class TaskScanMessage:
    """引擎扫描任务消息。"""

    message_id: str
    task_id: str
    session_id: str
    execution_id: str
    engine_type: str
    input_spec: SourceArchiveInputSpec | NetworkTargetInputSpec
    engine_config: dict[str, Any]
    callback: EventCallbackConfig
    artifacts: list[ArtifactUploadTarget]

    @property
    def input_kind(self) -> str:
        """返回归一化后的任务输入类型。"""
        if isinstance(self.input_spec, NetworkTargetInputSpec):
            return "network_targets"
        return "source_archive"

    @classmethod
    def from_raw(
        cls,
        raw: dict[str, Any],
        *,
        expected_engine_type: str = CANONICAL_ENGINE_TYPE,
        expected_input_kind: str | None = None,
    ) -> "TaskScanMessage":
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

        input_raw = raw.get("input")
        if input_raw is None:
            task_raw = raw.get("task", {})
            if isinstance(task_raw, dict) and "targets" in task_raw:
                input_raw = {"kind": "network_targets", "targets": task_raw["targets"]}
            else:
                input_raw = {}
        if not isinstance(input_raw, dict):
            raise ValueError("任务消息字段 input 必须为对象。")
        input_kind = str(input_raw.get("kind", "")).strip()
        if input_kind == "network_targets" or (
            not input_kind and "download_url" not in input_raw and "targets" in input_raw
        ):
            input_spec: SourceArchiveInputSpec | NetworkTargetInputSpec = NetworkTargetInputSpec.from_raw(input_raw)
        elif input_kind in {"", "source_archive"}:
            input_spec: SourceArchiveInputSpec | NetworkTargetInputSpec = SourceArchiveInputSpec.from_raw(input_raw)
        else:
            raise ValueError("任务消息字段 input.kind 无效。")

        actual_input_kind = (
            "network_targets" if isinstance(input_spec, NetworkTargetInputSpec) else "source_archive"
        )
        if expected_input_kind is not None and actual_input_kind != expected_input_kind:
            raise ValueError(
                "任务消息字段 input.kind 不匹配当前引擎。"
                f" expected={expected_input_kind} actual={actual_input_kind}"
            )

        return cls(
            message_id=_require_non_empty_str(raw, "message_id"),
            task_id=_require_non_empty_str(raw, "task_id"),
            session_id=_require_non_empty_str(raw, "session_id"),
            execution_id=execution_id,
            engine_type=_parse_engine_type(raw, expected_engine_type=expected_engine_type),
            input_spec=input_spec,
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
    def from_raw(
        cls,
        raw: dict[str, Any],
        *,
        expected_engine_type: str = CANONICAL_ENGINE_TYPE,
    ) -> "TaskCancelMessage":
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
            engine_type=_parse_engine_type(raw, expected_engine_type=expected_engine_type),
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
    def from_raw(
        cls,
        raw: dict[str, Any],
        *,
        expected_engine_type: str = CANONICAL_ENGINE_TYPE,
    ) -> "TaskControlMessage":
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
            engine_type=_parse_engine_type(raw, expected_engine_type=expected_engine_type),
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
