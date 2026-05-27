import time
import weakref
from dataclasses import dataclass
from typing import Any

import litellm
from litellm import completion_cost, supports_reasoning
from litellm.utils import supports_prompt_caching, supports_vision

from app.config import Config
from core.ai_gateway.client import call_llm_completion, describe_exception_briefly
from core.ai_gateway.config import LLMConfig
from core.ai_gateway.memory_compressor import MemoryCompressor, _extract_message_text, _get_message_tokens
from core.ai_gateway.prompt_builder import render_system_prompt
from core.ai_gateway.utils import (
    _truncate_to_first_function,
    extract_native_refusal_text,
    fix_incomplete_tool_call,
    merge_tool_invocations,
    parse_native_tool_invocations,
    parse_tool_invocations,
)
from core.foundation.logging import format_tool_results_for_log, get_logger


logger = get_logger(__name__)

litellm.drop_params = True
litellm.modify_params = True

_LLM_INSTANCES: "weakref.WeakSet[LLM]" = weakref.WeakSet()


def get_llm_instances() -> list["LLM"]:
    return list(_LLM_INSTANCES)


class LLMRequestFailedError(Exception):
    def __init__(self, message: str, details: str | None = None):
        super().__init__(message)
        self.message = message
        self.details = details


@dataclass
class LLMResponse:
    content: str
    tool_invocations: list[dict[str, Any]] | None = None
    thinking_blocks: list[dict[str, Any]] | None = None


@dataclass
class RequestStats:
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    cost: float = 0.0
    requests: int = 0

    def to_dict(self) -> dict[str, int | float]:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cached_tokens": self.cached_tokens,
            "cost": round(self.cost, 4),
            "requests": self.requests,
        }


class LLM:
    def __init__(self, config: LLMConfig, agent_name: str | None = None):
        self.config = config
        self.agent_name = agent_name
        self.agent_id: str | None = None
        self._active_skills: list[str] = list(config.skills or [])
        self._total_stats = RequestStats()
        _LLM_INSTANCES.add(self)
        self.memory_compressor = MemoryCompressor(
            model_name=config.model_name,
            timeout=getattr(config, "memory_compressor_timeout", None),
            api_key=getattr(config, "api_key", None),
            api_base=getattr(config, "api_base", None),
        )
        self.system_prompt = self._load_system_prompt(agent_name)
        self._request_seq = 0
        self._current_iteration: int | None = None
        self._log_delta_messages: list[dict[str, Any]] | None = None

        reasoning = getattr(config, "reasoning_effort", None) or Config.get(
            "specter_reasoning_effort"
        )
        if reasoning:
            self._reasoning_effort = reasoning
        elif config.scan_mode == "quick":
            self._reasoning_effort = "medium"
        else:
            self._reasoning_effort = "high"

    def _load_system_prompt(self, agent_name: str | None) -> str:
        return render_system_prompt(agent_name, self.config, skill_names_override=self._active_skills)

    def set_agent_identity(self, agent_name: str | None, agent_id: str | None) -> None:
        if agent_name:
            self.agent_name = agent_name
        if agent_id:
            self.agent_id = agent_id

    def set_iteration(self, iteration: int | None) -> None:
        self._current_iteration = iteration

    def set_log_delta_messages(self, messages: list[dict[str, Any]] | None) -> None:
        self._log_delta_messages = messages

    def add_skills(self, skill_names: list[str]) -> list[str]:
        added: list[str] = []
        for skill_name in skill_names:
            if not skill_name or skill_name in self._active_skills:
                continue
            self._active_skills.append(skill_name)
            added.append(skill_name)

        if not added:
            return []

        updated_prompt = self._load_system_prompt(self.agent_name)
        if updated_prompt:
            self.system_prompt = updated_prompt
            self.config.skills = list(self._active_skills)

        return added

    def generate(self, conversation_history: list[dict[str, Any]]) -> LLMResponse:
        messages = self._prepare_messages(conversation_history)
        max_retries = int(
            getattr(self.config, "max_retries", None)
            or Config.get("specter_llm_max_retries")
            or "5"
        )
        for attempt in range(max_retries + 1):
            request_start = time.time()
            logger.info(
                "事件=llm_call_start 说明=开始调用大模型 字段=model=%s,agent_id=%s,iteration=%s,attempt=%d/%d,messages=%d,timeout=%s",
                self.config.model_name,
                self.agent_id or "unknown",
                self._current_iteration if self._current_iteration is not None else -1,
                attempt + 1,
                max_retries + 1,
                len(messages),
                self.config.timeout,
            )
            try:
                self._total_stats.requests += 1
                response = call_llm_completion(self._build_completion_args(messages))
                self._update_usage_stats(response)
                elapsed_ms = int((time.time() - request_start) * 1000)
                logger.info(
                    "事件=llm_call_end 说明=大模型调用完成 字段=model=%s,agent_id=%s,iteration=%s,attempt=%d/%d,elapsed_ms=%d",
                    self.config.model_name,
                    self.agent_id or "unknown",
                    self._current_iteration if self._current_iteration is not None else -1,
                    attempt + 1,
                    max_retries + 1,
                    elapsed_ms,
                )

                content = ""
                native_tool_calls: list[dict[str, Any]] | None = None
                native_refusal = ""
                if response and getattr(response, "choices", None):
                    message = response.choices[0].message
                    content = (getattr(message, "content", None) or "").strip()
                    native_tool_calls = parse_native_tool_invocations(message)
                    native_refusal = extract_native_refusal_text(message)

                normalized_content = fix_incomplete_tool_call(_truncate_to_first_function(content))
                xml_tool_calls = parse_tool_invocations(normalized_content)
                parsed_tool_calls = merge_tool_invocations(native_tool_calls, xml_tool_calls)
                if not normalized_content and native_refusal:
                    normalized_content = native_refusal
                response_mode = getattr(
                    response,
                    "_specter_completion_mode",
                    getattr(response, "mode", "non_stream"),
                )
                logger.info(
                    "事件=llm_response_parse 说明=模型响应解析完成 字段=mode=%s,has_content=%s,native_tool_calls=%s,parsed_tool_calls=%s",
                    response_mode,
                    bool(normalized_content),
                    len(native_tool_calls or []),
                    len(parsed_tool_calls or []),
                )
                return LLMResponse(
                    content=normalized_content,
                    tool_invocations=parsed_tool_calls,
                    thinking_blocks=None,
                )
            except Exception as e:  # noqa: BLE001
                elapsed_ms = int((time.time() - request_start) * 1000)
                logger.warning(
                    "事件=llm_call_error 说明=大模型调用失败 字段=model=%s,agent_id=%s,iteration=%s,attempt=%d/%d,elapsed_ms=%d,error=%s",
                    self.config.model_name,
                    self.agent_id or "unknown",
                    self._current_iteration if self._current_iteration is not None else -1,
                    attempt + 1,
                    max_retries + 1,
                    elapsed_ms,
                    describe_exception_briefly(e),
                )
                if attempt >= max_retries or not self._should_retry(e):
                    self._raise_error(e)
                wait = min(10, 2 * (2**attempt))
                time.sleep(wait)

        raise LLMRequestFailedError("LLM request failed: retries exhausted")

    def _prepare_messages(self, conversation_history: list[dict[str, Any]]) -> list[dict[str, Any]]:
        messages = [{"role": "system", "content": self.system_prompt}]
        if self.agent_name:
            messages.append(
                {
                    "role": "user",
                    "content": (
                        f"\n\n<agent_identity>\n"
                        f"<meta>Internal metadata: do not echo or reference.</meta>\n"
                        f"<agent_name>{self.agent_name}</agent_name>\n"
                        f"<agent_id>{self.agent_id}</agent_id>\n"
                        f"</agent_identity>\n\n"
                    ),
                }
            )

        compressed = list(self.memory_compressor.compress_history(conversation_history))
        conversation_history.clear()
        conversation_history.extend(compressed)
        messages.extend(compressed)
        if self._is_anthropic() and self.config.enable_prompt_caching:
            messages = self._add_cache_control(messages)

        self._log_request_message_summary(messages)

        return messages

    def _log_request_message_summary(self, messages: list[dict[str, Any]]) -> None:
        model_name = self.config.model_name
        if not messages:
            lines = [
                "事件=conversation_request 说明=本次请求消息摘要",
                "    total_chars: 0",
                "    total_tokens: 0",
            ]
            logger.info("\n".join(lines))
            return

        if self._current_iteration is not None:
            round_id = self._current_iteration
        else:
            self._request_seq += 1
            round_id = self._request_seq
        label = f"第{round_id - 1}"
        log_messages = self._log_delta_messages if self._log_delta_messages is not None else messages
        detail_lines = [f"================== {label}轮迭代 =================="]
        for msg in log_messages:
            role = msg.get("role", "unknown")
            if role == "system" and round_id > 1:
                continue
            if role == "system":
                detail_lines.append("[system]")
                detail_lines.append("  ----------------系统提示词---------------")
                detail_lines.append("----------------------------------------")
                continue
            text = _extract_message_text(msg)
            if text:
                text = format_tool_results_for_log(text)
            detail_lines.append(f"[{role}]")
            if text:
                for line in text.splitlines():
                    detail_lines.append(f"  {line}")
            else:
                detail_lines.append("  [empty]")
            detail_lines.append("----------------------------------------")
        detail_lines.append("==================")
        self._log_delta_messages = None
        logger.debug("\n".join(detail_lines))

        lines = ["事件=conversation_request 说明=本次请求消息摘要"]
        total_chars = 0
        total_tokens = 0
        for msg in messages:
            text = _extract_message_text(msg)
            chars = len(text)
            tokens = _get_message_tokens(msg, model_name)
            total_chars += chars
            total_tokens += tokens
        lines.append(f"    total_chars: {total_chars}")
        lines.append(f"    total_tokens: {total_tokens}")
        logger.info("\n".join(lines))

    def _build_completion_args(self, messages: list[dict[str, Any]]) -> dict[str, Any]:
        if not self._supports_vision():
            messages = self._strip_images(messages)

        args: dict[str, Any] = {
            "model": self.config.model_name,
            "messages": messages,
            "timeout": self.config.timeout,
        }

        if api_key := (getattr(self.config, "api_key", None) or Config.get("llm_api_key")):
            args["api_key"] = api_key
        if api_base := (
            getattr(self.config, "api_base", None)
            or Config.get("llm_api_base")
            or Config.get("openai_api_base")
            or Config.get("litellm_base_url")
            or Config.get("ollama_api_base")
        ):
            args["api_base"] = api_base
        if self._supports_reasoning():
            args["reasoning_effort"] = self._reasoning_effort

        return args

    def _update_usage_stats(self, response: Any) -> None:
        try:
            if hasattr(response, "usage") and response.usage:
                input_tokens = getattr(response.usage, "prompt_tokens", 0)
                output_tokens = getattr(response.usage, "completion_tokens", 0)

                cached_tokens = 0
                if hasattr(response.usage, "prompt_tokens_details"):
                    prompt_details = response.usage.prompt_tokens_details
                    if hasattr(prompt_details, "cached_tokens"):
                        cached_tokens = prompt_details.cached_tokens or 0
            else:
                input_tokens = 0
                output_tokens = 0
                cached_tokens = 0

            try:
                cost = completion_cost(response) or 0.0
            except Exception:  # noqa: BLE001
                cost = 0.0

            self._total_stats.input_tokens += input_tokens
            self._total_stats.output_tokens += output_tokens
            self._total_stats.cached_tokens += cached_tokens
            self._total_stats.cost += cost

        except Exception:  # noqa: BLE001, S110  # nosec B110
            pass

    def _should_retry(self, e: Exception) -> bool:
        code = getattr(e, "status_code", None) or getattr(
            getattr(e, "response", None), "status_code", None
        )
        return code is None or litellm._should_retry(code)

    def _raise_error(self, e: Exception) -> None:
        raise LLMRequestFailedError(
            f"LLM request failed: {type(e).__name__}",
            describe_exception_briefly(e),
        ) from e

    def _is_anthropic(self) -> bool:
        if not self.config.model_name:
            return False
        return any(p in self.config.model_name.lower() for p in ["anthropic/", "claude"])

    def _supports_vision(self) -> bool:
        try:
            return bool(supports_vision(model=self.config.model_name))
        except Exception:  # noqa: BLE001
            return False

    def _supports_reasoning(self) -> bool:
        try:
            return bool(supports_reasoning(model=self.config.model_name))
        except Exception:  # noqa: BLE001
            return False

    def _strip_images(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        result = []
        for msg in messages:
            content = msg.get("content")
            if isinstance(content, list):
                text_parts = []
                for item in content:
                    if isinstance(item, dict) and item.get("type") == "text":
                        text_parts.append(item.get("text", ""))
                    elif isinstance(item, dict) and item.get("type") == "image_url":
                        text_parts.append("[Image removed - model doesn't support vision]")
                result.append({**msg, "content": "\n".join(text_parts)})
            else:
                result.append(msg)
        return result

    def _add_cache_control(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not messages or not supports_prompt_caching(self.config.model_name):
            return messages

        result = list(messages)

        if result[0].get("role") == "system":
            content = result[0]["content"]
            result[0] = {
                **result[0],
                "content": [
                    {"type": "text", "text": content, "cache_control": {"type": "ephemeral"}}
                ]
                if isinstance(content, str)
                else content,
            }
        return result
