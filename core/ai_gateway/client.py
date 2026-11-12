from __future__ import annotations

import contextlib
import json
import logging
import re
from dataclasses import dataclass
from typing import Any

import litellm

from app.config import Config
from core.ai_gateway.utils import parse_native_tool_invocations, parse_tool_arguments, resolve_specter_model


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
    tool_calls: list[dict[str, Any]] | None = None
    function_call: dict[str, Any] | None = None
    refusal: str | None = None
    reasoning_content: str = ""


@dataclass
class _LiteChoice:
    message: _LiteMessage


@dataclass
class LiteLLMTextResponse:
    content: str
    usage: _LiteUsage | None = None
    tool_calls: list[dict[str, Any]] | None = None
    function_call: dict[str, Any] | None = None
    refusal: str | None = None
    mode: str = MODE_STREAM
    reasoning_content: str = ""

    @property
    def choices(self) -> list[_LiteChoice]:
        return [
            _LiteChoice(
                message=_LiteMessage(
                    content=self.content,
                    tool_calls=self.tool_calls,
                    function_call=self.function_call,
                    refusal=self.refusal,
                    reasoning_content=self.reasoning_content,
                )
            )
        ]


class LLMPreflightFailedError(RuntimeError):
    """LLM 预检失败。"""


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
            return _attach_completion_mode(_stream_completion(completion_kwargs), MODE_STREAM)
        except Exception as exc:
            if explicit_mode or not _should_try_non_stream_fallback(exc):
                raise
            logger.warning(
                "LLM completion stream mode failed; fallback to non_stream. error=%s",
                describe_exception_briefly(exc),
            )
            set_completion_mode(MODE_NON_STREAM)
            return _attach_completion_mode(litellm.completion(**completion_kwargs), MODE_NON_STREAM)
    try:
        return _attach_completion_mode(litellm.completion(**completion_kwargs), MODE_NON_STREAM)
    except Exception as exc:
        if explicit_mode or not _should_try_stream_fallback(exc):
            raise
        logger.warning(
            "LLM completion non_stream failed with stream-like payload; fallback to stream. error=%s",
            describe_exception_briefly(exc),
        )
        set_completion_mode(MODE_STREAM)
        return _attach_completion_mode(_stream_completion(completion_kwargs), MODE_STREAM)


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
    tool_collector = _StreamToolCallCollector()
    refusal_parts: list[str] = []
    reasoning_parts: list[str] = []

    for chunk in litellm.completion(**stream_kwargs):
        for item in _iter_stream_payloads(chunk):
            usage = _extract_usage(item) or usage
            delta_text, done_text = _extract_stream_text(item)
            if delta_text:
                text_parts.append(delta_text)
            elif done_text and not text_parts:
                fallback_text = done_text
            tool_collector.consume(item)
            refusal = _extract_stream_refusal(item)
            if refusal:
                refusal_parts.append(refusal)
            reasoning_parts.extend(_extract_stream_reasoning(item))

    tool_calls = tool_collector.finalize()
    refusal_text = "\n".join(part for part in refusal_parts if part).strip()

    return LiteLLMTextResponse(
        content="".join(text_parts) or fallback_text,
        usage=usage,
        tool_calls=tool_calls or None,
        refusal=refusal_text or None,
        mode=MODE_STREAM,
        reasoning_content="".join(reasoning_parts),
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


def _extract_stream_reasoning(chunk: Any) -> list[str]:
    """从流式事件中收集推理内容（DeepSeek delta.reasoning_content 等）。"""
    parts: list[str] = []
    for choice in _get_attr(chunk, "choices") or []:
        for holder in (_get_attr(choice, "delta"), _get_attr(choice, "message")):
            value = _get_attr(holder, "reasoning_content")
            if isinstance(value, str) and value:
                parts.append(value)
    response = _get_attr(chunk, "response")
    for item in _get_attr(response, "output") or []:
        if _get_attr(item, "type") != "reasoning":
            continue
        for summary in _get_attr(item, "summary") or []:
            text = _get_attr(summary, "text")
            if isinstance(text, str) and text:
                parts.append(text)
    return parts


def _extract_stream_refusal(chunk: Any) -> str:
    chunk_type = _get_attr(chunk, "type")
    if chunk_type == "response.output_item.done":
        item = _get_attr(chunk, "item")
        if _get_attr(item, "type") == "refusal":
            refusal_text = _get_attr(item, "refusal") or _get_attr(item, "content")
            if isinstance(refusal_text, str):
                return refusal_text.strip()
    for choice in _get_attr(chunk, "choices") or []:
        delta = _get_attr(choice, "delta")
        if isinstance(_get_attr(delta, "refusal"), str):
            return str(_get_attr(delta, "refusal")).strip()
        message = _get_attr(choice, "message")
        if isinstance(_get_attr(message, "refusal"), str):
            return str(_get_attr(message, "refusal")).strip()
    return ""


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


def _attach_completion_mode(response: Any, mode: str) -> Any:
    with contextlib.suppress(Exception):
        setattr(response, "_specter_completion_mode", mode)
    return response


def _response_has_effective_payload(response: Any) -> bool:
    choices = getattr(response, "choices", None)
    if not choices:
        return False
    message = _get_attr(choices[0], "message")
    content = _get_attr(message, "content")
    if isinstance(content, str) and content.strip():
        return True
    return bool(parse_native_tool_invocations(message))


def run_llm_preflight_check(
    *,
    model_name: str,
    timeout_sec: int,
    api_key: str | None = None,
    api_base: str | None = None,
) -> str:
    """执行轻量 LLM 预检并返回可用模式。"""
    litellm_model, _ = resolve_specter_model(model_name)
    if not litellm_model:
        raise LLMPreflightFailedError("模型名为空，无法执行预检。")

    completion_kwargs: dict[str, Any] = {
        "model": litellm_model,
        "messages": [
            {"role": "system", "content": "你是一个有帮助的助手。"},
            {"role": "user", "content": "Reply with just 'OK'."},
        ],
        "timeout": timeout_sec,
    }
    if api_key:
        completion_kwargs["api_key"] = api_key
    if api_base:
        completion_kwargs["api_base"] = api_base

    errors: dict[str, str] = {}
    for mode in (MODE_NON_STREAM, MODE_STREAM):
        try:
            response = call_llm_completion(completion_kwargs, mode=mode)
        except Exception as exc:  # noqa: BLE001
            errors[mode] = describe_exception_briefly(exc)
            continue
        if _response_has_effective_payload(response):
            return mode
        errors[mode] = "模型响应为空且不包含可解析工具调用"

    raise LLMPreflightFailedError(
        "LLM 预检失败："
        f"non_stream={errors.get(MODE_NON_STREAM, 'unknown')};"
        f" stream={errors.get(MODE_STREAM, 'unknown')}"
    )


def _get_attr(obj: Any, key: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


class _StreamToolCallCollector:
    def __init__(self) -> None:
        self._calls: dict[str, dict[str, Any]] = {}
        self._ordered_ids: list[str] = []

    def consume(self, chunk: Any) -> None:
        chunk_type = _get_attr(chunk, "type")
        if chunk_type in {"response.output_item.added", "response.output_item.done"}:
            self._consume_response_output_item(_get_attr(chunk, "item"))
        elif chunk_type in {"response.function_call_arguments.delta", "response.function_call_arguments.done"}:
            call_id = _call_identifier(chunk)
            if call_id:
                self._upsert_call(
                    call_id=call_id,
                    name=_get_attr(chunk, "name"),
                    arguments=_get_attr(chunk, "delta") or _get_attr(chunk, "arguments"),
                    append=chunk_type.endswith(".delta"),
                )

        for choice in _get_attr(chunk, "choices") or []:
            delta = _get_attr(choice, "delta")
            self._consume_chat_completion_tool_calls(delta, append=True)
            message = _get_attr(choice, "message")
            if message is not None:
                for native in parse_native_tool_invocations(message):
                    tool_name = native.get("toolName")
                    if isinstance(tool_name, str) and tool_name:
                        self._upsert_call(
                            call_id=f"message::{tool_name}::{len(self._ordered_ids)}",
                            name=tool_name,
                            arguments=json.dumps(native.get("args", {}), ensure_ascii=False),
                            append=False,
                        )

        response = _get_attr(chunk, "response")
        for item in _get_attr(response, "output") or []:
            self._consume_response_output_item(item)

    def finalize(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        seen: set[str] = set()
        for call_id in self._ordered_ids:
            call = self._calls.get(call_id)
            if not call:
                continue
            tool_name = str(call.get("name") or "").strip()
            if not tool_name:
                continue
            args = parse_tool_arguments(call.get("arguments"))
            key = f"{tool_name}::{json.dumps(args, ensure_ascii=False, sort_keys=True)}"
            if key in seen:
                continue
            seen.add(key)
            result.append({"toolName": tool_name, "args": args})
        return result

    def _consume_response_output_item(self, item: Any) -> None:
        if _get_attr(item, "type") != "function_call":
            return
        call_id = _call_identifier(item)
        if not call_id:
            return
        self._upsert_call(
            call_id=call_id,
            name=_get_attr(item, "name"),
            arguments=_get_attr(item, "arguments"),
            append=False,
        )

    def _consume_chat_completion_tool_calls(self, delta: Any, *, append: bool) -> None:
        for tool_call in _get_attr(delta, "tool_calls") or []:
            function_part = _get_attr(tool_call, "function")
            call_id = _call_identifier(tool_call)
            if not call_id:
                call_index = _get_attr(tool_call, "index")
                call_id = f"delta::{call_index if call_index is not None else len(self._ordered_ids)}"
            self._upsert_call(
                call_id=call_id,
                name=_get_attr(function_part, "name") or _get_attr(tool_call, "name"),
                arguments=_get_attr(function_part, "arguments") or _get_attr(tool_call, "arguments"),
                append=append,
            )

    def _upsert_call(
        self,
        *,
        call_id: str,
        name: Any,
        arguments: Any,
        append: bool,
    ) -> None:
        if call_id not in self._calls:
            self._calls[call_id] = {"name": "", "arguments": ""}
            self._ordered_ids.append(call_id)
        call = self._calls[call_id]
        if isinstance(name, str) and name.strip():
            call["name"] = name.strip()
        if arguments is None:
            return
        argument_text = str(arguments)
        if append:
            call["arguments"] = f"{call.get('arguments', '')}{argument_text}"
        else:
            call["arguments"] = argument_text


def _call_identifier(item: Any) -> str | None:
    for key in ("id", "item_id", "call_id"):
        value = _get_attr(item, key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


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
