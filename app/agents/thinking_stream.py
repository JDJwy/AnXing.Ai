from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Any

from app.config import Config


_ALLOWED_PHASES = {"analyze", "plan", "decide", "verify"}
_ALLOWED_VISIBILITY = {"brief", "detailed"}
_SECRET_PATTERNS = (
    re.compile(r"(?i)(api[_-]?key|token|password|secret)\s*[:=]\s*([^\s,;]+)"),
    re.compile(r"(?i)(authorization)\s*[:=]\s*([^\s,;]+)"),
)
_PROMPT_HINT_PATTERNS = (
    re.compile(r"(?i)^\s*you are "),
    re.compile(r"(?i)<function>"),
    re.compile(r"(?i)</function>"),
    re.compile(r"(?i)tool schema"),
)


def _read_bool(name: str, *, default: bool) -> bool:
    value = Config.get(name)
    if value is None:
        return default
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _read_int(name: str, *, default: int, minimum: int, maximum: int) -> int:
    value = Config.get(name)
    try:
        resolved = int(str(value).strip()) if value is not None else default
    except ValueError:
        resolved = default
    return max(minimum, min(resolved, maximum))


def _read_visibility() -> str:
    value = str(Config.get("thinking_visibility") or "brief").strip().lower()
    if value in {"off"}:
        return "off"
    if value in _ALLOWED_VISIBILITY:
        return value
    return "brief"


@dataclass(frozen=True)
class ThinkingStreamConfig:
    enabled: bool
    visibility: str
    throttle_ms: int
    max_chars: int

    @classmethod
    def load(cls) -> "ThinkingStreamConfig":
        return cls(
            enabled=_read_bool("thinking_stream_enabled", default=True),
            visibility=_read_visibility(),
            throttle_ms=_read_int(
                "thinking_throttle_ms",
                default=300,
                minimum=50,
                maximum=2000,
            ),
            max_chars=_read_int(
                "thinking_max_chars",
                default=300,
                minimum=80,
                maximum=2000,
            ),
        )


class AgentThinkingStream:
    def __init__(
        self,
        *,
        agent_id: str,
        tracer: Any,
        config: ThinkingStreamConfig,
        enabled: bool,
    ) -> None:
        self._agent_id = str(agent_id).strip()
        self._tracer = tracer
        self._config = config
        self._enabled = enabled
        self._last_replace_at = 0.0
        self._seq = 0

    def emit_replace(self, *, phase: str, text: str, next_tools: list[str] | None = None) -> None:
        if not self._enabled:
            return
        now = time.monotonic()
        if now - self._last_replace_at < self._config.throttle_ms / 1000.0:
            return
        self._last_replace_at = now
        normalized_phase = str(phase).strip().lower()
        if normalized_phase not in _ALLOWED_PHASES:
            normalized_phase = "analyze"
        sanitized_text = _sanitize_text(text, max_chars=self._config.max_chars)
        self._seq += 1
        self._emit(
            mode="replace",
            phase=normalized_phase,
            text=sanitized_text,
            next_tools=_normalize_next_tools(next_tools),
            thought_id=f"th_{int(time.time() * 1000)}_{self._seq}",
        )

    def emit_clear(self) -> None:
        if not self._enabled:
            return
        self._emit(
            mode="clear",
            phase="verify",
            text="",
            next_tools=[],
            thought_id=f"th_{int(time.time() * 1000)}_clear",
        )

    def _emit(
        self,
        *,
        mode: str,
        phase: str,
        text: str,
        next_tools: list[str],
        thought_id: str,
    ) -> None:
        emitter = getattr(self._tracer, "emit_agent_thinking", None)
        if not callable(emitter):
            return
        emitter(
            agent_id=self._agent_id,
            thought_id=thought_id,
            mode=mode,
            phase=phase,
            text=text,
            next_tools=next_tools,
            visibility=self._config.visibility,
        )


def create_agent_thinking_stream(*, agent_id: str, parent_id: str | None, tracer: Any) -> AgentThinkingStream:
    config = ThinkingStreamConfig.load()
    enabled = (
        config.enabled
        and config.visibility != "off"
        and parent_id is None
        and callable(getattr(tracer, "emit_agent_thinking", None))
    )
    return AgentThinkingStream(
        agent_id=agent_id,
        tracer=tracer,
        config=config,
        enabled=enabled,
    )


def _sanitize_text(text: str, *, max_chars: int) -> str:
    normalized_lines: list[str] = []
    for raw_line in str(text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if any(pattern.search(line) for pattern in _PROMPT_HINT_PATTERNS):
            continue
        for pattern in _SECRET_PATTERNS:
            line = pattern.sub(r"\1=[REDACTED]", line)
        normalized_lines.append(line)
    merged_text = " ".join(normalized_lines).strip()
    if not merged_text:
        return ""
    if len(merged_text) <= max_chars:
        return merged_text
    return f"{merged_text[:max_chars]}..."


def _normalize_next_tools(next_tools: list[str] | None) -> list[str]:
    if not isinstance(next_tools, list):
        return []
    normalized: list[str] = []
    seen: set[str] = set()
    for value in next_tools:
        tool_name = str(value).strip()
        if not tool_name or tool_name in seen:
            continue
        normalized.append(tool_name[:64])
        seen.add(tool_name)
        if len(normalized) >= 8:
            break
    return normalized
