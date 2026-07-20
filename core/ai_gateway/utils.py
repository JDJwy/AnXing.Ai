import html
import json
import re
from typing import Any


_INVOKE_OPEN = re.compile(r'<invoke\s+name=["\']([^"\']+)["\']>')
_PARAM_NAME_ATTR = re.compile(r'<parameter\s+name=["\']([^"\']+)["\']>')
_FUNCTION_CALLS_TAG = re.compile(r"</?function_calls>")
_STRIP_TAG_QUOTES = re.compile(r"<(function|parameter)\s*=\s*([^>]*?)>")


def normalize_tool_format(content: str) -> str:
    """Convert alternative tool-call XML formats to the expected one.

    Handles:
      <function_calls>...</function_calls>  → stripped
      <invoke name="X">                     → <function=X>
      <parameter name="X">                  → <parameter=X>
      </invoke>                             → </function>
      <function="X">                        → <function=X>
      <parameter="X">                       → <parameter=X>
    """
    if "<invoke" in content or "<function_calls" in content:
        content = _FUNCTION_CALLS_TAG.sub("", content)
        content = _INVOKE_OPEN.sub(r"<function=\1>", content)
        content = _PARAM_NAME_ATTR.sub(r"<parameter=\1>", content)
        content = content.replace("</invoke>", "</function>")

    return _STRIP_TAG_QUOTES.sub(
        lambda m: f"<{m.group(1)}={m.group(2).strip().strip(chr(34) + chr(39))}>", content
    )


SPECTER_MODEL_MAP: dict[str, str] = {
    "claude-sonnet-4.6": "anthropic/claude-sonnet-4-6",
    "claude-opus-4.6": "anthropic/claude-opus-4-6",
    "gpt-5.2": "openai/gpt-5.2",
    "gpt-5.1": "openai/gpt-5.1",
    "gpt-5": "openai/gpt-5",
    "gemini-3-pro-preview": "gemini/gemini-3-pro-preview",
    "gemini-3-flash-preview": "gemini/gemini-3-flash-preview",
    "glm-5": "openrouter/z-ai/glm-5",
    "glm-4.7": "openrouter/z-ai/glm-4.7",
}


def resolve_specter_model(model_name: str | None) -> tuple[str | None, str | None]:
    """Resolve a specter/ model into names for API calls and capability lookups.

    Returns (api_model, canonical_model):
    - api_model: openai/<base> for API calls (Specter API is OpenAI-compatible)
    - canonical_model: actual provider model name for litellm capability lookups
    Non-specter models return the same name for both.
    """
    if not model_name or not model_name.startswith("specter/"):
        return model_name, model_name

    base_model = model_name[len("specter/") :]
    api_model = f"openai/{base_model}"
    canonical_model = SPECTER_MODEL_MAP.get(base_model, api_model)
    return api_model, canonical_model


def _truncate_to_first_function(content: str) -> str:
    if not content:
        return content

    function_starts = [
        match.start() for match in re.finditer(r"<function=|<invoke\s+name=", content)
    ]

    if len(function_starts) >= 2:
        second_function_start = function_starts[1]

        return content[:second_function_start].rstrip()

    return content


def parse_tool_invocations(content: str) -> list[dict[str, Any]] | None:
    content = normalize_tool_format(content)
    content = fix_incomplete_tool_call(content)

    tool_invocations: list[dict[str, Any]] = []

    fn_regex_pattern = r"<function=([^>]+)>\n?(.*?)</function>"
    fn_param_regex_pattern = r"<parameter=([^>]+)>(.*?)</parameter>"

    fn_matches = re.finditer(fn_regex_pattern, content, re.DOTALL)

    for fn_match in fn_matches:
        fn_name = fn_match.group(1)
        fn_body = fn_match.group(2)

        param_matches = re.finditer(fn_param_regex_pattern, fn_body, re.DOTALL)

        args = {}
        for param_match in param_matches:
            param_name = param_match.group(1)
            param_value = param_match.group(2).strip()

            param_value = html.unescape(param_value)
            args[param_name] = param_value

        tool_invocations.append({"toolName": fn_name, "args": args})

    return tool_invocations if tool_invocations else None


def parse_native_tool_invocations(message: Any) -> list[dict[str, Any]]:
    """从原生响应结构中提取工具调用，统一为 engine 内部格式。"""
    invocations: list[dict[str, Any]] = []
    for tool_call in _ensure_list(_read_attr(message, "tool_calls") or []):
        invocation = _normalize_native_tool_call(tool_call)
        if invocation is not None:
            invocations.append(invocation)

    function_call = _read_attr(message, "function_call")
    invocation = _normalize_native_tool_call(function_call)
    if invocation is not None:
        invocations.append(invocation)
    return invocations


def extract_native_refusal_text(message: Any) -> str:
    """提取模型拒答文本，避免被误判为空响应。"""
    refusal = _read_attr(message, "refusal")
    if isinstance(refusal, str):
        return refusal.strip()
    if isinstance(refusal, list):
        parts: list[str] = []
        for item in refusal:
            text = _read_attr(item, "text")
            if isinstance(text, str) and text.strip():
                parts.append(text.strip())
        return "\n".join(parts).strip()
    return ""


def merge_tool_invocations(
    preferred: list[dict[str, Any]] | None,
    fallback: list[dict[str, Any]] | None,
) -> list[dict[str, Any]] | None:
    """合并两组工具调用并去重，优先保留 preferred。"""
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    for collection in (preferred or [], fallback or []):
        for item in collection:
            key = _tool_invocation_key(item)
            if key in seen:
                continue
            seen.add(key)
            merged.append(item)
    return merged or None


def fix_incomplete_tool_call(content: str) -> str:
    """Fix incomplete tool calls by adding missing closing tag.

    Handles both ``<function=…>`` and ``<invoke name="…">`` formats.
    """
    has_open = "<function=" in content or "<invoke " in content
    count_open = content.count("<function=") + content.count("<invoke ")
    has_close = "</function>" in content or "</invoke>" in content
    if has_open and count_open == 1 and not has_close:
        content = content.rstrip()
        content = content + "function>" if content.endswith("</") else content + "\n</function>"
    return content


def parse_tool_arguments(raw_args: Any) -> dict[str, Any]:
    """把工具参数统一为字典，兼容 JSON 字符串与对象。"""
    if isinstance(raw_args, dict):
        return raw_args
    if raw_args is None:
        return {}
    if isinstance(raw_args, str):
        text = raw_args.strip()
        if not text:
            return {}
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            return {"_raw_arguments": text}
        if isinstance(parsed, dict):
            return parsed
        return {"_arguments": parsed}
    return {"_arguments": raw_args}


def format_tool_call(tool_name: str, args: dict[str, Any]) -> str:
    """格式化工具调用，支持两种格式。

    原生 JSON 优先（无 XML 标签），降级为 XML 格式以兼容历史消息。
    """
    # 尝试判断是否应该用 JSON 格式：如果没有 XML 格式的历史依赖
    # 这里使用纯文本描述格式
    parts = [f"[Tool Call: {tool_name}]"]
    for key, value in args.items():
        parts.append(f"  {key}: {value}")
    return "\n".join(parts)


def clean_content(content: str) -> str:
    if not content:
        return ""

    content = normalize_tool_format(content)
    content = fix_incomplete_tool_call(content)

    tool_pattern = r"<function=[^>]+>.*?</function>"
    cleaned = re.sub(tool_pattern, "", content, flags=re.DOTALL)

    incomplete_tool_pattern = r"<function=[^>]+>.*$"
    cleaned = re.sub(incomplete_tool_pattern, "", cleaned, flags=re.DOTALL)

    partial_tag_pattern = r"<f(?:u(?:n(?:c(?:t(?:i(?:o(?:n(?:=(?:[^>]*)?)?)?)?)?)?)?)?)?$"
    cleaned = re.sub(partial_tag_pattern, "", cleaned)

    hidden_xml_patterns = [
        r"<inter_agent_message>.*?</inter_agent_message>",
        r"<agent_completion_report>.*?</agent_completion_report>",
    ]
    for pattern in hidden_xml_patterns:
        cleaned = re.sub(pattern, "", cleaned, flags=re.DOTALL | re.IGNORECASE)

    cleaned = re.sub(r"\n\s*\n", "\n\n", cleaned)

    return cleaned.strip()


def _read_attr(obj: Any, key: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _ensure_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def _normalize_native_tool_call(raw_call: Any) -> dict[str, Any] | None:
    if raw_call is None:
        return None
    function_part = _read_attr(raw_call, "function", raw_call)
    tool_name = _read_attr(function_part, "name") or _read_attr(raw_call, "name")
    if not isinstance(tool_name, str) or not tool_name.strip():
        return None
    raw_args = _read_attr(function_part, "arguments")
    if raw_args is None:
        raw_args = _read_attr(raw_call, "arguments")
    return {
        "toolName": tool_name.strip(),
        "args": parse_tool_arguments(raw_args),
    }


def _tool_invocation_key(item: dict[str, Any]) -> str:
    tool_name = str(item.get("toolName") or item.get("tool_name") or "")
    args = item.get("args")
    try:
        args_key = json.dumps(args, ensure_ascii=False, sort_keys=True)
    except TypeError:
        args_key = str(args)
    return f"{tool_name}::{args_key}"
