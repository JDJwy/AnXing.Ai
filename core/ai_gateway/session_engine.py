import contextlib
import json
import random
import time
import weakref
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import litellm
from litellm import completion_cost, supports_function_calling, supports_reasoning
from litellm.utils import supports_prompt_caching, supports_vision

from app.config import Config
from core.ai_gateway.utils import resolve_specter_model, resolve_canonical_model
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
from core.capability_hub import get_openai_tools_format, get_tool_names
from core.foundation.logging import format_tool_results_for_log, get_logger


logger = get_logger(__name__)

litellm.drop_params = True
litellm.modify_params = True

_LLM_INSTANCES: "weakref.WeakSet[LLM]" = weakref.WeakSet()


def _is_internal_agent_identity_message(message: dict[str, Any]) -> bool:
    """过滤仅供模型识别自身身份的内部消息，避免泄漏到终端。"""
    return "<agent_identity>" in _extract_message_text(message)


def _extract_reasoning_content(message: Any) -> str:
    """读取模型显式返回的推理字段，不推断或构造隐藏推理。"""
    for field_name in ("reasoning_content", "reasoning", "thinking"):
        value = getattr(message, field_name, None)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _is_deepseek_model(model_name: str | None) -> bool:
    if not model_name:
        return False
    return "deepseek" in model_name.lower()


def _reasoning_text_from_thinking_blocks(blocks: Any) -> str:
    """从历史消息的 thinking_blocks 中还原推理文本。"""
    if not isinstance(blocks, list):
        return ""
    parts: list[str] = []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        text = block.get("text") or block.get("reasoning") or block.get("content")
        if isinstance(text, str) and text.strip():
            parts.append(text.strip())
    return "\n".join(parts)


def _ensure_assistant_reasoning_content(
    messages: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """为 DeepSeek 思考模式补齐 assistant 消息的 reasoning_content 字段。

    DeepSeek 在思考模式（deepseek-v4-flash 默认开启）下，如果请求携带 tools
    且最后一条消息是 assistant，该消息必须带 reasoning_content 字段，否则返回
    HTTP 400：The reasoning_content in the thinking mode must be passed back to
    the API.

    历史消息可能来自旧版本引擎、上下文压缩摘要或子代理继承，均可能缺少该字段。
    这里在发送前统一补齐：优先保留真实推理内容，其次从 thinking_blocks 还原，
    最后用空字符串占位（DeepSeek 接受空串占位）。
    """
    result: list[dict[str, Any]] = []
    for msg in messages:
        if msg.get("role") != "assistant":
            result.append(msg)
            continue
        current = msg.get("reasoning_content")
        if isinstance(current, str) and current:
            result.append(msg)
            continue
        reasoning = _reasoning_text_from_thinking_blocks(msg.get("thinking_blocks"))
        if not reasoning and isinstance(current, str):
            reasoning = current
        result.append({**msg, "reasoning_content": reasoning})
    return result


def _format_response_usage(response: Any) -> str:
    usage = getattr(response, "usage", None)
    if usage is None:
        return "Token: 服务未返回"
    input_tokens = getattr(usage, "prompt_tokens", getattr(usage, "input_tokens", 0)) or 0
    output_tokens = getattr(usage, "completion_tokens", getattr(usage, "output_tokens", 0)) or 0
    return f"Token: 输入 {input_tokens} | 输出 {output_tokens}"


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
    reasoning_content: str = ""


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
        self.memory_compressor = MemoryCompressor(model_name=config.model_name)
        self.system_prompt = self._load_system_prompt(agent_name)
        self._request_seq = 0
        self._current_iteration: int | None = None
        self._log_delta_messages: list[dict[str, Any]] | None = None
        self._current_log_request_id = "-"

        reasoning = Config.get("specter_reasoning_effort")
        if reasoning:
            self._reasoning_effort = reasoning
        elif hasattr(config, "mode_config") and config.mode_config is not None:
            # 从模式配置中读取 reasoning_effort
            self._reasoning_effort = config.mode_config.reasoning_effort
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
        self._current_log_request_id = f"llm_{uuid4().hex}"
        messages = self._prepare_messages(conversation_history)
        max_retries = int(Config.get("specter_llm_max_retries") or "5")
        quota_max_retries = int(Config.get("specter_llm_quota_retries") or "2")
        quota_base_delay = int(Config.get("specter_llm_quota_base_delay") or "10")
        # 预计算实际传给 litellm 的模型名（含提供方前缀），用于日志打印
        log_model, _ = resolve_specter_model(self.config.model_name)
        log_model = log_model or self.config.model_name or ""
        for attempt in range(max_retries + 1):
            request_start = time.time()
            logger.info(
                "",
                extra={
                    "llm_request_id": self._current_log_request_id,
                    "log_block_title": "LLM 请求开始",
                    "log_block_sections": [
                        (
                            "调用信息",
                            "\n".join(
                                [
                                    f"模型: {log_model}",
                                    f"Agent: {self.agent_id or 'unknown'}",
                                    f"迭代: {self._current_iteration if self._current_iteration is not None else '-'}",
                                    f"尝试: {attempt + 1}/{max_retries + 1}",
                                    f"消息数: {len(messages)} | 超时: {self.config.timeout}s",
                                ]
                            ),
                        ),
                    ],
                },
            )
            try:
                self._total_stats.requests += 1
                response = call_llm_completion(self._build_completion_args(messages))
                self._update_usage_stats(response)
                elapsed_ms = int((time.time() - request_start) * 1000)
                content = ""
                native_tool_calls: list[dict[str, Any]] | None = None
                native_refusal = ""
                reasoning_content = ""
                if response and getattr(response, "choices", None):
                    message = response.choices[0].message
                    content = (getattr(message, "content", None) or "").strip()
                    native_tool_calls = parse_native_tool_invocations(message)
                    native_refusal = extract_native_refusal_text(message)
                    reasoning_content = _extract_reasoning_content(message)

                # 只使用原生 JSON tool_calls
                if native_tool_calls:
                    parsed_tool_calls = merge_tool_invocations(native_tool_calls, None)
                    normalized_content = content
                else:
                    # 尝试 XML 解析作为历史对话回放兼容（旧格式消息的向后兼容）
                    normalized_content = fix_incomplete_tool_call(
                        _truncate_to_first_function(content)
                    )
                    xml_tool_calls = parse_tool_invocations(normalized_content)
                    if xml_tool_calls:
                        logger.debug(
                            "事件=xml_tool_call_history 说明=解析到历史 XML 格式工具调用（仅用于历史兼容）"
                        )
                    parsed_tool_calls = merge_tool_invocations(None, xml_tool_calls)

                if not normalized_content and native_refusal:
                    normalized_content = native_refusal
                response_mode = getattr(
                    response,
                    "_specter_completion_mode",
                    getattr(response, "mode", "non_stream"),
                )
                response_sections = [
                    (
                        "调用结果",
                        "\n".join(
                            [
                                f"模型: {log_model}",
                                f"耗时: {elapsed_ms}ms",
                                f"响应模式: {response_mode}",
                                f"原生工具调用: {len(native_tool_calls or [])} | 已解析工具调用: {len(parsed_tool_calls or [])}",
                                _format_response_usage(response),
                            ]
                        ),
                    ),
                ]
                if normalized_content:
                    response_sections.append(("模型输出", normalized_content))
                if reasoning_content:
                    response_sections.append(("模型返回的推理内容", reasoning_content))
                if parsed_tool_calls:
                    response_sections.append(
                        ("工具调用", json.dumps(parsed_tool_calls, ensure_ascii=False, indent=2, default=str))
                    )
                logger.info(
                    "",
                    extra={
                        "llm_request_id": self._current_log_request_id,
                        "log_block_title": "LLM 响应完成",
                        "log_block_sections": response_sections,
                    },
                )
                return LLMResponse(
                    content=normalized_content,
                    tool_invocations=parsed_tool_calls,
                    thinking_blocks=[{"type": "reasoning", "text": reasoning_content}]
                    if reasoning_content
                    else None,
                    reasoning_content=reasoning_content,
                )
            except Exception as e:  # noqa: BLE001
                elapsed_ms = int((time.time() - request_start) * 1000)
                is_quota = self._is_quota_error(e)
                retry_type = "quota" if is_quota else "general"
                effective_max = quota_max_retries if is_quota else max_retries
                logger.warning(
                    "事件=llm_call_error 说明=大模型调用失败 字段=model=%s,agent_id=%s,iteration=%s,attempt=%d/%d,elapsed_ms=%d,error=%s,retry_type=%s",
                    log_model,
                    self.agent_id or "unknown",
                    self._current_iteration if self._current_iteration is not None else -1,
                    attempt + 1,
                    max_retries + 1,
                    elapsed_ms,
                    describe_exception_briefly(e),
                    retry_type,
                    extra={"llm_request_id": self._current_log_request_id},
                )
                if attempt >= effective_max or not self._should_retry(e, is_quota):
                    self._raise_error(e)
                wait = self._backoff_delay(attempt, is_quota, quota_base_delay)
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
        log_model, _ = resolve_specter_model(self.config.model_name)
        model_name = log_model or self.config.model_name or ""
        if self._current_iteration is not None:
            round_id = self._current_iteration
        else:
            self._request_seq += 1
            round_id = self._request_seq
        log_messages = self._log_delta_messages if self._log_delta_messages is not None else messages
        conversation_lines: list[str] = []
        for msg in log_messages:
            role = msg.get("role", "unknown")
            if role == "system" or _is_internal_agent_identity_message(msg):
                continue
            text = _extract_message_text(msg)
            if text:
                text = format_tool_results_for_log(text)
            conversation_lines.append(f"[{role}]")
            if text:
                for line in text.splitlines():
                    conversation_lines.append(f"  {line}")
            else:
                conversation_lines.append("  [empty]")
        self._log_delta_messages = None

        total_chars = 0
        total_tokens = 0
        for msg in messages:
            text = _extract_message_text(msg)
            chars = len(text)
            tokens = _get_message_tokens(msg, model_name)
            total_chars += chars
            total_tokens += tokens
        sections: list[tuple[str, str]] = [
            (
                "上下文统计",
                f"迭代: {round_id}\n总字符数: {total_chars}\n总 Token: {total_tokens}",
            )
        ]
        if conversation_lines:
            sections.append(("本轮会话增量（已排除内部系统提示词）", "\n".join(conversation_lines)))
        logger.info(
            "",
            extra={
                "llm_request_id": self._current_log_request_id,
                "log_block_title": "LLM 请求上下文",
                "log_block_sections": sections,
            },
        )

    def _build_completion_args(self, messages: list[dict[str, Any]]) -> dict[str, Any]:
        if not self._supports_vision():
            messages = self._strip_images(messages)

        # 使用规范化后的模型名传递给 litellm（无前缀时默认加 openai/）
        litellm_model, _ = resolve_specter_model(self.config.model_name)

        # DeepSeek 思考模式：assistant 消息必须回传 reasoning_content，
        # 否则在"最后一条为 assistant + tools"时会被服务端以 400 拒绝。
        if _is_deepseek_model(litellm_model or self.config.model_name):
            messages = _ensure_assistant_reasoning_content(messages)

        args: dict[str, Any] = {
            "model": litellm_model or self.config.model_name,
            "messages": messages,
            "timeout": self.config.timeout,
        }

        if api_key := Config.get("llm_api_key"):
            args["api_key"] = api_key
        if api_base := (
            Config.get("llm_api_base")
            or Config.get("openai_api_base")
            or Config.get("litellm_base_url")
            or Config.get("ollama_api_base")
        ):
            args["api_base"] = api_base
        if self._supports_reasoning():
            args["reasoning_effort"] = self._reasoning_effort

        # 原生 JSON 工具调用：通过 tools 参数将工具定义传递给模型，
        # 模型会以原生 JSON tool_calls 格式响应。
        if self._supports_native_tools():
            # 获取模式工具白名单，按模式过滤工具
            allowed_tool_set = None
            if hasattr(self.config, "mode_config") and self.config.mode_config:
                allowed_tool_set = self.config.mode_config.allowed_tools
            tools_spec = get_openai_tools_format(allowed_tools=allowed_tool_set)
            if tools_spec:
                args["tools"] = tools_spec
                # tool_choice="auto" 兼容 DashScope（不支持 "required"）
                args["tool_choice"] = "auto"

        return args

    # 已知支持原生 tools 但 litellm 能力表未覆盖的模型白名单
    _NATIVE_TOOLS_WHITELIST = frozenset({
        "dashscope/qwen3.5-35b-a3b",
        "dashscope/qwen3.5-35b-a3b-instruct",
    })

    def _supports_native_tools(self) -> bool:
        """判断当前模型是否支持原生 tools 参数（OpenAI-compatible tool calling）。

        白名单优先——已知支持但 litellm 能力表未覆盖的模型直接返回 True。
        其他模型使用 litellm 静态检测；无法判断时默认传 tools。
        ollama 本地模型不保证原生 tools 支持，排除在外。
        """
        model = (resolve_canonical_model(self.config.model_name) or self.config.model_name or "").lower()
        if not model:
            return False
        if model in self._NATIVE_TOOLS_WHITELIST:
            return True
        if model.startswith("ollama"):
            return False
        try:
            return bool(supports_function_calling(model))
        except Exception:
            return True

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

    def _should_retry(self, e: Exception, is_quota: bool = False) -> bool:
        """判断异常是否应该触发重试。

        区分两类错误：
        - Quota/限流错误（429 或错误消息含 quota/rate_limit 等关键词）：
          仅重试有限的次数（由 specter_llm_quota_retries 控制），
          且退避间隔更长。
        - 其他可重试错误（408, 409, 500+）：使用标准重试策略。
        - 未知错误（无 status_code）：不再重试，直接失败。
        """
        code = getattr(e, "status_code", None) or getattr(
            getattr(e, "response", None), "status_code", None
        )
        if code is None:
            return False
        return litellm._should_retry(code)

    @staticmethod
    def _is_quota_error(e: Exception) -> bool:
        """检测是否为 quota/限流错误。

        优先检查 status_code，其次通过错误消息关键词判断，
        覆盖不同提供商（OpenAI、Anthropic、DashScope 等）的表述差异。
        """
        code = getattr(e, "status_code", None) or getattr(
            getattr(e, "response", None), "status_code", None
        )
        if code == 429:
            return True

        error_text = str(e).lower()
        quota_keywords = (
            "quota",
            "quota_exceeded",
            "insufficient_quota",
            "rate_limit",
            "rate limit",
            "ratelimit",
            "too many requests",
            "too_many_requests",
            "request_throttled",
            "throttle",
            "exceeded your current quota",
            "billing",
        )
        for keyword in quota_keywords:
            if keyword in error_text:
                return True
        return False

    @staticmethod
    def _backoff_delay(
        attempt: int,
        is_quota: bool = False,
        quota_base_delay: int = 10,
    ) -> float:
        """计算退避等待时间（秒），含随机抖动避免惊群效应。

        普通错误：min(30, 2 * (2**attempt)) + jitter
          2s → 4s → 8s → 16s → 30s → 30s

        Quota 错误：min(60, quota_base_delay * (2**attempt)) + jitter
          10s → 20s → 40s → 60s → 60s（以默认 base=10 为例）
        """
        if is_quota:
            base = quota_base_delay * (2**attempt)
            max_wait = 60
        else:
            base = 2 * (2**attempt)
            max_wait = 30

        wait = min(max_wait, base)
        # 添加 ±50% 随机抖动，避免多个请求同时重试
        jitter = random.uniform(-wait * 0.5, wait * 0.5)
        return max(0.5, wait + jitter)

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
            model = resolve_canonical_model(self.config.model_name) or self.config.model_name
            return bool(supports_vision(model=model))
        except Exception:  # noqa: BLE001
            return False

    def _supports_reasoning(self) -> bool:
        try:
            model = resolve_canonical_model(self.config.model_name) or self.config.model_name
            return bool(supports_reasoning(model=model))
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
        model = resolve_canonical_model(self.config.model_name) or self.config.model_name
        if not messages or not supports_prompt_caching(model):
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
