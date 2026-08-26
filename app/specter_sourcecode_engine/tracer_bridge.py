from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from core.ops_signal.scan_journal import Tracer

from app.specter_sourcecode_engine.models import TaskScanMessage
from app.specter_sourcecode_engine.publisher import RabbitMQEventPublisher


logger = logging.getLogger(__name__)

MINIMAL_EVENT_TYPES = {
    "progress",
    "heartbeat",
    "finding_detected",
    "artifact_ready",
    "task_completed",
    "task_failed",
    "agent_message",
}
UNTHROTTLED_EVENT_TYPES = {
    "heartbeat",
    "finding_detected",
    "artifact_ready",
    "task_completed",
    "task_failed",
    "agent_created",
    "agent_thinking",
    "tool_called",
    "tool_result",
    "agent_message",
    "runtime_missing",
}
STAGE_PROGRESS = {
    "running_scan": 40,
    "writing_reports": 80,
}
_FINDING_METHOD_MAX_LENGTH = 16
_TOOL_RESULT_JSON_MAX_CHARS = 4000
_PROGRESS_SAMPLE_INTERVAL_SEC = 0.25


class TaskEventEmitter:
    """统一封装引擎标准事件发布。"""

    def __init__(
        self,
        *,
        task_message: TaskScanMessage,
        publisher: RabbitMQEventPublisher,
        monotonic_clock: Callable[[], float] | None = None,
    ) -> None:
        self._task_message = task_message
        self._publisher = publisher
        set_task_log_context = getattr(publisher, "set_task_log_context", None)
        if callable(set_task_log_context):
            set_task_log_context(
                engine_type=task_message.engine_type,
                execution_id=task_message.execution_id,
                session_id=task_message.session_id,
            )
        self._lock = threading.Lock()
        self._seq = 0
        self._monotonic_clock = monotonic_clock or time.monotonic
        engine_config = (
            task_message.engine_config if isinstance(task_message.engine_config, dict) else {}
        )
        event_policy = (
            engine_config.get("event_policy", {})
            if isinstance(engine_config.get("event_policy"), dict)
            else {}
        )
        detail_level = str(event_policy.get("detail_level", "standard")).strip().lower()
        self._detail_level = detail_level or "standard"
        self._max_events_per_second = _read_positive_int(
            value=event_policy.get("max_events_per_second"),
            default=0,
        )
        self._window_started_at = self._monotonic_clock()
        self._window_emitted_events = 0
        self._last_progress_emitted_at: float | None = None
        self._pending_progress_payload: dict[str, Any] | None = None
        logger.info(
            "任务事件发射器已初始化。execution_id=%s session_id=%s detail_level=%s max_events_per_second=%s progress_sample_interval_sec=%s callback_exchange=%s callback_routing_key=%s",
            self._task_message.execution_id,
            self._task_message.session_id,
            self._detail_level,
            self._max_events_per_second,
            _PROGRESS_SAMPLE_INTERVAL_SEC,
            self._task_message.callback.exchange,
            self._task_message.callback.routing_key,
        )

    def publish(self, *, event_type: str, payload: dict[str, Any]) -> None:
        with self._lock:
            now = self._monotonic_clock()
            prepared_events: list[dict[str, Any]] = []

            pending_progress_payload = self._take_flushable_progress_payload(
                now=now,
                trigger_event_type=event_type,
            )
            if pending_progress_payload is not None:
                pending_prepared = self._prepare_event_locked(
                    event_type="progress",
                    payload=pending_progress_payload,
                    now=now,
                    from_pending=True,
                )
                if pending_prepared is not None:
                    prepared_events.append(pending_prepared)

            prepared = self._prepare_event_locked(
                event_type=event_type,
                payload=payload,
                now=now,
                from_pending=False,
            )
            if prepared is None:
                return
            prepared_events.append(prepared)

        for event in prepared_events:
            self._publish_prepared_event(event=event)

    def _prepare_event_locked(
        self,
        *,
        event_type: str,
        payload: dict[str, Any],
        now: float,
        from_pending: bool,
    ) -> dict[str, Any] | None:
        payload_to_emit = payload
        if event_type == "progress":
            prepared_progress_payload = self._prepare_progress_payload_for_emit(
                payload=payload,
                now=now,
                from_pending=from_pending,
            )
            if prepared_progress_payload is None:
                return None
            payload_to_emit = prepared_progress_payload

        should_emit, reason = self._check_emit_policy(event_type=event_type)
        next_seq = self._seq + 1
        if not should_emit:
            self._log_skip_event(event_type=event_type, reason=reason, next_seq=next_seq)
            return None

        self._seq = next_seq
        seq = self._seq
        raw_event = {
            "event_id": f"evt_{uuid4().hex}",
            "task_id": self._task_message.task_id,
            "session_id": self._task_message.session_id,
            "execution_id": self._task_message.execution_id,
            "seq": seq,
            "event_type": event_type,
            "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "payload": payload_to_emit,
        }
        routing_key = self._task_message.callback.routing_key_for(event_type)
        return {
            "event_type": event_type,
            "payload": payload_to_emit,
            "seq": seq,
            "raw_event": raw_event,
            "routing_key": routing_key,
        }

    def _publish_prepared_event(self, *, event: dict[str, Any]) -> None:
        raw_event = event["raw_event"]
        event_type = event["event_type"]
        seq = event["seq"]
        payload = event["payload"]
        routing_key = event["routing_key"]
        logger.info(
            "准备发送引擎事件。execution_id=%s session_id=%s event_type=%s seq=%s event_id=%s routing_key=%s payload_keys=%s",
            self._task_message.execution_id,
            self._task_message.session_id,
            event_type,
            seq,
            raw_event["event_id"],
            routing_key,
            _summarize_mapping_keys(payload),
        )
        self._publisher.publish(
            exchange=self._task_message.callback.exchange,
            routing_key=routing_key,
            payload=raw_event,
        )
        logger.info(
            "引擎事件发送完成。execution_id=%s session_id=%s event_type=%s seq=%s event_id=%s routing_key=%s",
            self._task_message.execution_id,
            self._task_message.session_id,
            event_type,
            seq,
            raw_event["event_id"],
            routing_key,
        )

    def _log_skip_event(self, *, event_type: str, reason: str, next_seq: int) -> None:
        logger.info(
            "事件因策略被跳过。execution_id=%s session_id=%s event_type=%s reason=%s next_seq=%s detail_level=%s max_events_per_second=%s",
            self._task_message.execution_id,
            self._task_message.session_id,
            event_type,
            reason,
            next_seq,
            self._detail_level,
            self._max_events_per_second,
        )

    def _take_flushable_progress_payload(
        self, *, now: float, trigger_event_type: str
    ) -> dict[str, Any] | None:
        if trigger_event_type == "progress":
            return None
        if self._pending_progress_payload is None:
            return None
        if (
            self._last_progress_emitted_at is not None
            and now - self._last_progress_emitted_at < _PROGRESS_SAMPLE_INTERVAL_SEC
        ):
            return None
        payload = self._pending_progress_payload
        self._pending_progress_payload = None
        self._last_progress_emitted_at = now
        return payload

    def _prepare_progress_payload_for_emit(
        self,
        *,
        payload: dict[str, Any],
        now: float,
        from_pending: bool,
    ) -> dict[str, Any] | None:
        if from_pending:
            return payload

        if (
            self._last_progress_emitted_at is not None
            and now - self._last_progress_emitted_at < _PROGRESS_SAMPLE_INTERVAL_SEC
        ):
            merged_payload = (
                {**self._pending_progress_payload, **payload}
                if self._pending_progress_payload is not None
                else dict(payload)
            )
            self._pending_progress_payload = merged_payload
            self._log_skip_event(
                event_type="progress",
                reason="progress_sampled",
                next_seq=self._seq + 1,
            )
            return None

        if self._pending_progress_payload is not None:
            merged_payload = {**self._pending_progress_payload, **payload}
            self._pending_progress_payload = None
        else:
            merged_payload = payload
        self._last_progress_emitted_at = now
        return merged_payload

    def _check_emit_policy(self, *, event_type: str) -> tuple[bool, str]:
        if self._detail_level == "minimal":
            if event_type not in MINIMAL_EVENT_TYPES:
                return False, "detail_level=minimal"
            if event_type == "progress":
                return True, "emit"
            if not self._passes_rate_limit(event_type=event_type):
                return False, "rate_limit"
            return True, "emit"
        if event_type == "progress":
            return True, "emit"
        if not self._passes_rate_limit(event_type=event_type):
            return False, "rate_limit"
        return True, "emit"

    def _passes_rate_limit(self, *, event_type: str) -> bool:
        if event_type in UNTHROTTLED_EVENT_TYPES:
            return True
        if self._max_events_per_second <= 0:
            return True

        now = self._monotonic_clock()
        if now - self._window_started_at >= 1:
            self._window_started_at = now
            self._window_emitted_events = 0
        if self._window_emitted_events >= self._max_events_per_second:
            return False
        self._window_emitted_events += 1
        return True


class ControlPlaneTracer(Tracer):
    """把源码审计引擎运行态翻译为控制面标准事件。"""

    def __init__(self, *, run_name: str, emitter: TaskEventEmitter) -> None:
        super().__init__(run_name=run_name)
        self._emitter = emitter
        self._emitted_stages: set[str] = set()
        self.vulnerability_found_callback = self._handle_vulnerability_found
        logger.info("ControlPlaneTracer 已创建。run_name=%s tracer_id=%s", run_name, hex(id(self)))

    def notify_stage(self, stage: str, payload: dict[str, Any] | None = None) -> None:
        progress = STAGE_PROGRESS.get(stage)
        if progress is None or stage in self._emitted_stages:
            return
        self._emitted_stages.add(stage)
        base_payload = {
            "stage": stage,
            "progress": progress,
        }
        if payload:
            base_payload.update(payload)
        self._emitter.publish(event_type="progress", payload=base_payload)

    def emit_progress_log(
        self,
        *,
        stage: str,
        message: str,
        level: str = "info",
        code: str | None = None,
        category: str = "runtime",
        progress: int | None = None,
        meta: dict[str, Any] | None = None,
    ) -> None:
        """发送可直接在前端展示的进度日志事件。"""
        normalized_message = str(message or "").strip()
        if not normalized_message:
            return
        payload: dict[str, Any] = {
            "stage": stage,
            "message": normalized_message,
            "level": str(level or "info").strip().lower() or "info",
            "category": str(category or "runtime").strip().lower() or "runtime",
        }
        if code:
            payload["code"] = str(code).strip()
        if isinstance(progress, int):
            payload["progress"] = max(0, min(progress, 100))
        if isinstance(meta, dict) and meta:
            payload["meta"] = _build_object_payload(meta)
        self._emitter.publish(event_type="progress", payload=payload)

    def log_agent_creation(
        self,
        agent_id: str,
        name: str,
        task: str,
        parent_id: str | None = None,
        skills: list[str] | None = None,
    ) -> None:
        normalized_skills = _normalize_skill_list(skills)
        super().log_agent_creation(
            agent_id=agent_id,
            name=name,
            task=task,
            parent_id=parent_id,
            skills=normalized_skills,
        )
        self._emitter.publish(
            event_type="agent_created",
            payload={
                "agent_id": agent_id,
                "agent_name": name,
                "task_summary": _summarize_payload(task, max_length=300),
                "parent_agent_id": parent_id,
                "skills": normalized_skills,
            },
        )

    def log_tool_execution_start(self, agent_id: str, tool_name: str, args: dict[str, Any]) -> int:
        execution_id = super().log_tool_execution_start(
            agent_id=agent_id, tool_name=tool_name, args=args
        )
        tool_execution = self.tool_executions.get(execution_id, {})
        self._emitter.publish(
            event_type="tool_called",
            payload={
                "agent_id": agent_id,
                "tool_name": tool_name,
                "execution_id": execution_id,
                "args_summary": _summarize_payload(args),
                "args_json": _build_object_payload(args),
                "started_at": tool_execution.get("started_at"),
            },
        )
        return execution_id

    def emit_agent_thinking(
        self,
        *,
        agent_id: str,
        thought_id: str,
        mode: str,
        phase: str,
        text: str,
        next_tools: list[str] | None = None,
        visibility: str = "brief",
    ) -> None:
        normalized_mode = str(mode).strip().lower()
        if normalized_mode not in {"replace", "clear"}:
            normalized_mode = "replace"
        normalized_phase = str(phase).strip().lower()
        if normalized_phase not in {"analyze", "plan", "decide", "verify"}:
            normalized_phase = "analyze"
        normalized_visibility = str(visibility).strip().lower()
        if normalized_visibility not in {"brief", "detailed"}:
            normalized_visibility = "brief"
        normalized_next_tools = _normalize_skill_list(next_tools)
        self._emitter.publish(
            event_type="agent_thinking",
            payload={
                "agent_id": str(agent_id).strip(),
                "thought_id": str(thought_id).strip(),
                "mode": normalized_mode,
                "phase": normalized_phase,
                "text": _summarize_payload(text, max_length=1200),
                "next_tools": normalized_next_tools,
                "visibility": normalized_visibility,
                "ts": int(time.time() * 1000),
            },
        )

    def update_tool_execution(
        self, execution_id: int, status: str, result: Any | None = None
    ) -> None:
        super().update_tool_execution(execution_id=execution_id, status=status, result=result)
        tool_execution = self.tool_executions.get(execution_id, {})
        self._emitter.publish(
            event_type="tool_result",
            payload={
                "execution_id": execution_id,
                "agent_id": tool_execution.get("agent_id"),
                "tool_name": tool_execution.get("tool_name"),
                "status": status,
                "result_summary": _summarize_payload(result),
                "result_json": _build_tool_result_payload(result),
                "finished_at": tool_execution.get("completed_at"),
            },
        )

    def update_scan_final_fields(
        self,
        executive_summary: str,
        methodology: str,
        technical_analysis: str,
        recommendations: str,
    ) -> None:
        super().update_scan_final_fields(
            executive_summary=executive_summary,
            methodology=methodology,
            technical_analysis=technical_analysis,
            recommendations=recommendations,
        )
        self.notify_stage(
            "writing_reports",
            {
                "message": "扫描报告与漏洞索引已落盘",
            },
        )

    def _handle_vulnerability_found(self, report: dict[str, Any]) -> None:
        code_locations = report.get("code_locations")
        first_location = (
            code_locations[0] if isinstance(code_locations, list) and code_locations else {}
        )
        references = []
        if report.get("cve"):
            references.append(str(report["cve"]))
        if report.get("cwe"):
            references.append(str(report["cwe"]))
        poc_text = _join_non_empty_sections(
            report.get("poc_description"),
            report.get("poc_script_code"),
        )
        self._emitter.publish(
            event_type="finding_detected",
            payload={
                "report_id": report.get("id"),
                "title": report.get("title", ""),
                "severity": report.get("severity", "unknown"),
                "cvss_score": report.get("cvss"),
                "analysis_mode": "whitebox",
                "target": report.get("target"),
                "description": report.get("description"),
                "impact": report.get("impact"),
                "remediation": report.get("remediation_steps"),
                "code_location": _format_code_location(first_location),
                "code_snippet": first_location.get("snippet")
                if isinstance(first_location, dict)
                else None,
                "poc": poc_text or None,
                "references": references,
                "field_notes": {
                    "code_locations": code_locations if isinstance(code_locations, list) else [],
                    "finding_key": report.get("finding_key"),
                    "affected_environment": report.get("affected_environment"),
                    "threat_model": report.get("threat_model"),
                    "trigger_conditions": report.get("trigger_conditions"),
                    "validation": report.get("validation"),
                    "remediation_priority": report.get("remediation_priority"),
                    "priority_rationale": report.get("priority_rationale"),
                    "fix_verification": report.get("fix_verification"),
                },
                "metadata": {
                    "source": "specter_sourcecode_agent_engine",
                },
                "endpoint": report.get("endpoint"),
                "method": _sanitize_finding_method(report.get("method")),
                "report_excerpt": _build_finding_excerpt(report),
            },
        )


def _read_positive_int(*, value: Any, default: int) -> int:
    try:
        resolved = int(value)
    except (TypeError, ValueError):
        return default
    return max(resolved, 0)


def _normalize_skill_list(skills: list[str] | None) -> list[str]:
    normalized: list[str] = []
    seen: set[str] = set()
    for value in skills or []:
        skill_name = str(value).strip()
        if not skill_name or skill_name in seen:
            continue
        normalized.append(skill_name)
        seen.add(skill_name)
    return normalized


def _summarize_payload(payload: Any, *, max_length: int = 500) -> str:
    if payload is None:
        return ""
    content = str(payload)
    if len(content) <= max_length:
        return content
    return f"{content[:max_length]}..."


def _build_object_payload(
    value: Any, *, max_text_length: int | None = None
) -> dict[str, Any] | None:
    def _sanitize_json_value(item: Any) -> Any:
        if item is None:
            return None
        if isinstance(item, str):
            return _truncate_text(item, max_text_length=max_text_length)
        if isinstance(item, int | float | bool):
            return item
        if isinstance(item, dict):
            return {str(key): _sanitize_json_value(child) for key, child in item.items()}
        if isinstance(item, list | tuple):
            return [_sanitize_json_value(child) for child in item]
        return _truncate_text(str(item), max_text_length=max_text_length)

    if value is None:
        return None
    if isinstance(value, dict):
        return {str(key): _sanitize_json_value(child) for key, child in value.items()}
    if isinstance(value, list | tuple):
        return {"value": [_sanitize_json_value(child) for child in value]}
    if isinstance(value, str):
        return {"value": _truncate_text(value, max_text_length=max_text_length)}
    if isinstance(value, int | float | bool):
        return {"value": value}
    return {"text": _truncate_text(str(value), max_text_length=max_text_length)}


def _build_tool_result_payload(result: Any) -> dict[str, Any] | None:
    return _build_object_payload(result, max_text_length=_TOOL_RESULT_JSON_MAX_CHARS)


def _truncate_text(value: str, *, max_text_length: int | None) -> str:
    if max_text_length is None or max_text_length <= 0:
        return value
    if len(value) <= max_text_length:
        return value
    truncated_chars = len(value) - max_text_length
    return f"{value[:max_text_length]}...[truncated {truncated_chars} chars]"


def _build_finding_excerpt(report: dict[str, Any], *, max_length: int = 200) -> str | None:
    for field_name in ("description", "impact", "technical_analysis"):
        raw_value = report.get(field_name)
        if raw_value is None:
            continue
        excerpt = str(raw_value).strip()
        if excerpt:
            return _summarize_payload(excerpt, max_length=max_length)
    return None


def _join_non_empty_sections(*parts: Any) -> str:
    values = []
    for part in parts:
        if part is None:
            continue
        text = str(part).strip()
        if text:
            values.append(text)
    return "\n\n".join(values)


def _format_code_location(location: Any) -> str | None:
    if not isinstance(location, dict):
        return None
    file_path = str(location.get("file", "")).strip()
    if not file_path:
        return None
    start_line = location.get("start_line")
    end_line = location.get("end_line")
    if start_line is None:
        return file_path
    if end_line is not None and end_line != start_line:
        return f"{file_path}:{start_line}-{end_line}"
    return f"{file_path}:{start_line}"


def _sanitize_finding_method(value: Any) -> str | None:
    if value is None:
        return None
    method = str(value).strip()
    if not method:
        return None
    return method[:_FINDING_METHOD_MAX_LENGTH]


def _summarize_mapping_keys(payload: dict[str, Any], *, max_items: int = 12) -> list[str]:
    keys = list(payload.keys())
    if len(keys) <= max_items:
        return keys
    return [*keys[:max_items], "..."]
