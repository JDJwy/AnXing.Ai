from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Any

import litellm

from app.config import Config


litellm.suppress_debug_info = True
logger = logging.getLogger(__name__)

MODE_NON_STREAM = "non_stream"
MODE_STREAM = "stream"

_ACTIVE_COMPLETION_MODE: str | None = None

_STREAM_EVENT_LABELS = {
    "response.created": "响应已创建",
    "response.in_progress": "响应处理中",
    "response.output_item.added": "已添加输出项",
    "response.content_part.added": "已添加内容片段",
    "response.output_text.delta": "文本增量输出",
    "response.output_text.done": "文本输出完成",
    "response.content_part.done": "内容片段完成",
    "response.output_item.done": "输出项完成",
    "response.completed": "响应已完成",
    "[DONE]": "流结束",
}


@dataclass
class _LitePromptTokensDetails:
    cached_tokens: int = 0


@dataclass
class _LiteUsage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    prompt_tokens_details: _LitePromptTokensDetails | None = None


@dataclass
class _LiteMessage:
    content: str


@dataclass
class _LiteChoice:
    message: _LiteMessage


@dataclass
class LiteLLMTextResponse:
    content: str
    usage: _LiteUsage | None = None

    @property
    def choices(self) -> list[_LiteChoice]:
        return [_LiteChoice(message=_LiteMessage(content=self.content))]


def normalize_completion_mode(mode: str | None) -> str:
    return MODE_STREAM if (mode or "").strip().lower() == MODE_STREAM else MODE_NON_STREAM


def get_completion_mode() -> str:
    global _ACTIVE_COMPLETION_MODE
    if _ACTIVE_COMPLETION_MODE is None:
        _ACTIVE_COMPLETION_MODE = normalize_completion_mode(
            Config.get("specter_llm_warmup_mode") or MODE_NON_STREAM
        )
    return _ACTIVE_COMPLETION_MODE


def set_completion_mode(mode: str) -> str:
    global _ACTIVE_COMPLETION_MODE
    _ACTIVE_COMPLETION_MODE = normalize_completion_mode(mode)
    return _ACTIVE_COMPLETION_MODE


def call_llm_completion(
    completion_kwargs: dict[str, Any],
    *,
    mode: str | None = None,
) -> Any:
    explicit_mode = mode is not None
    selected_mode = normalize_completion_mode(mode or get_completion_mode())
    if selected_mode == MODE_STREAM:
        try:
            return _stream_completion(completion_kwargs)
        except Exception as exc:
            if explicit_mode or not _should_try_non_stream_fallback(exc):
                raise
            logger.warning(
                "LLM completion stream mode failed; fallback to non_stream. error=%s",
                describe_exception_briefly(exc),
            )
            set_completion_mode(MODE_NON_STREAM)
            return litellm.completion(**completion_kwargs)
    try:
        return litellm.completion(**completion_kwargs)
    except Exception as exc:
        if explicit_mode or not _should_try_stream_fallback(exc):
            raise
        logger.warning(
            "LLM completion non_stream failed with stream-like payload; fallback to stream. error=%s",
            describe_exception_briefly(exc),
        )
        set_completion_mode(MODE_STREAM)
        return _stream_completion(completion_kwargs)


def describe_exception_briefly(error: Exception, max_len: int = 240) -> str:
    raw = str(error) or type(error).__name__
    event_summary = _summarize_stream_events(raw)
    if event_summary:
        error_type = type(error).__name__
        return f"{error_type}：{event_summary}"

    compact = raw.replace("\r", " ").replace("\n", " ")
    compact = re.sub(r"\s+", " ", compact).strip()
    if not compact:
        compact = type(error).__name__
    if len(compact) > max_len:
        compact = f"{compact[: max_len - 3]}..."

    replacements = {
        "APIError": "接口错误",
        "OpenAIException": "OpenAI 接口异常",
        "AuthenticationError": "鉴权失败",
        "RateLimitError": "触发限流",
        "Timeout": "请求超时",
    }
    for english, chinese in replacements.items():
        compact = compact.replace(english, chinese)
    return compact


def _stream_completion(completion_kwargs: dict[str, Any]) -> LiteLLMTextResponse:
    stream_kwargs = dict(completion_kwargs)
    stream_kwargs["stream"] = True

    text_parts: list[str] = []
    fallback_text = ""
    usage: _LiteUsage | None = None

    for chunk in litellm.completion(**stream_kwargs):
        for item in _iter_stream_payloads(chunk):
            usage = _extract_usage(item) or usage
            delta_text, done_text = _extract_stream_text(item)
            if delta_text:
                text_parts.append(delta_text)
            elif done_text and not text_parts:
                fallback_text = done_text

    return LiteLLMTextResponse(
        content="".join(text_parts) or fallback_text,
        usage=usage,
    )


def _iter_stream_payloads(chunk: Any) -> list[Any]:
    if isinstance(chunk, bytes):
        chunk = chunk.decode("utf-8", errors="ignore")

    if isinstance(chunk, str):
        payloads: list[Any] = []
        for raw_line in chunk.splitlines():
            line = raw_line.strip()
            if not line or line.startswith("event:"):
                continue
            if not line.startswith("data:"):
                payloads.append(line)
                continue
            data = line[5:].strip()
            if not data:
                continue
            if data == "[DONE]":
                payloads.append({"type": "[DONE]"})
                continue
            try:
                payloads.append(json.loads(data))
            except json.JSONDecodeError:
                payloads.append(data)
        return payloads or [chunk]

    return [chunk]


def _extract_stream_text(chunk: Any) -> tuple[str, str]:
    chunk_type = _get_attr(chunk, "type")
    if chunk_type == "response.output_text.delta":
        return str(_get_attr(chunk, "delta") or ""), ""
    if chunk_type == "response.output_text.done":
        return "", str(_get_attr(chunk, "text") or "")

    if chunk_type == "response.content_part.done":
        part = _get_attr(chunk, "part")
        if _get_attr(part, "type") == "output_text":
            return "", str(_get_attr(part, "text") or "")

    delta_parts: list[str] = []
    fallback_parts: list[str] = []
    for choice in _get_attr(chunk, "choices") or []:
        delta = _get_attr(choice, "delta")
        if delta:
            delta_parts.extend(_extract_text_fragments(_get_attr(delta, "content")))
        message = _get_attr(choice, "message")
        if message:
            fallback_parts.extend(_extract_text_fragments(_get_attr(message, "content")))

    if delta_parts:
        return "".join(delta_parts), ""
    if fallback_parts:
        return "", "".join(fallback_parts)

    response = _get_attr(chunk, "response")
    if response:
        output_parts: list[str] = []
        for item in _get_attr(response, "output") or []:
            for content in _get_attr(item, "content") or []:
                if _get_attr(content, "type") == "output_text":
                    output_parts.append(str(_get_attr(content, "text") or ""))
        if output_parts:
            return "", "".join(output_parts)

    return "", ""


def _extract_text_fragments(content: Any) -> list[str]:
    if isinstance(content, str):
        return [content]
    if isinstance(content, list):
        fragments: list[str] = []
        for item in content:
            if isinstance(item, str):
                fragments.append(item)
            elif _get_attr(item, "type") in {"text", "output_text"}:
                text = _get_attr(item, "text")
                if text:
                    fragments.append(str(text))
        return fragments
    return []


def _extract_usage(chunk: Any) -> _LiteUsage | None:
    usage = _get_attr(chunk, "usage")
    if usage is None:
        response = _get_attr(chunk, "response")
        usage = _get_attr(response, "usage")
    if usage is None:
        return None

    prompt_details = _get_attr(usage, "prompt_tokens_details") or _get_attr(
        usage, "input_tokens_details"
    )
    cached_tokens = int(_get_attr(prompt_details, "cached_tokens", 0) or 0)
    return _LiteUsage(
        prompt_tokens=int(
            _get_attr(usage, "prompt_tokens", _get_attr(usage, "input_tokens", 0)) or 0
        ),
        completion_tokens=int(
            _get_attr(usage, "completion_tokens", _get_attr(usage, "output_tokens", 0)) or 0
        ),
        prompt_tokens_details=_LitePromptTokensDetails(cached_tokens=cached_tokens),
    )


def _summarize_stream_events(raw: str) -> str:
    event_names: list[str] = []
    for match in re.finditer(r"event:\s*([^\n]+)", raw):
        event_name = match.group(1).strip()
        if event_name and event_name not in event_names:
            event_names.append(event_name)

    if "[DONE]" in raw and "[DONE]" not in event_names:
        event_names.append("[DONE]")

    if not event_names:
        return ""

    labels = [_STREAM_EVENT_LABELS.get(name, name) for name in event_names]
    final_text = ""
    for match in re.finditer(r'"text":"([^"]*)"', raw):
        if match.group(1):
            final_text = match.group(1)

    summary = f"服务端返回了流式事件序列（{'、'.join(labels[:6])}"
    if len(labels) > 6:
        summary += "等"
    summary += "）"
    if final_text:
        summary += f"，最终文本为“{final_text}”"
    summary += "，当前调用方式未直接完成解析"
    return summary


def _get_attr(obj: Any, key: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _should_try_stream_fallback(error: Exception) -> bool:
    text = str(error).lower()
    if not text:
        return False
    # Upstream gateway may return SSE chunks while non-stream mode expects a full JSON object.
    stream_markers = (
        "chat.completion.chunk",
        "response.output_text.delta",
        "empty or invalid response from llm endpoint",
        "\ndata:",
        "data: {\"id\":\"chatcmpl-",
    )
    return any(marker in text for marker in stream_markers)


def _should_try_non_stream_fallback(error: Exception) -> bool:
    text = str(error).lower()
    if not text:
        return False
    non_stream_markers = (
        "streaming is not supported",
        "does not support streaming",
        "stream must be",
        "invalid stream",
    )
    return any(marker in text for marker in non_stream_markers)
