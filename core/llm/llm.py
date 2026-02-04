import os
import re
import time
from dataclasses import dataclass
from typing import Any

import litellm
from jinja2 import Environment, FileSystemLoader, select_autoescape

from core.utils.logging import get_logger

logger = get_logger(__name__)
from litellm import completion, completion_cost, supports_reasoning
from litellm.utils import supports_prompt_caching, supports_vision

from app.config import Config
from core.llm.config import LLMConfig
from core.llm.memory_compressor import MemoryCompressor, _extract_message_text, _get_message_tokens
from core.llm.utils import (
    _truncate_to_first_function,
    fix_incomplete_tool_call,
    parse_tool_invocations,
)
from core.skills import load_skills
from core.tools import get_tools_prompt
from core.utils.resource_paths import get_strix_resource_path


litellm.drop_params = True
litellm.modify_params = True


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
        self._total_stats = RequestStats()
        self.memory_compressor = MemoryCompressor(model_name=config.model_name)
        self.system_prompt = self._load_system_prompt(agent_name)
        self._request_seq = 0
        self._current_iteration: int | None = None
        self._log_delta_messages: list[dict[str, Any]] | None = None

        reasoning = Config.get("strix_reasoning_effort")
        if reasoning:
            self._reasoning_effort = reasoning
        elif config.scan_mode == "quick":
            self._reasoning_effort = "medium"
        else:
            self._reasoning_effort = "high"

    def _load_system_prompt(self, agent_name: str | None) -> str:
        if not agent_name:
            return ""

        try:
            """
            /home/swift/workstation/github/strix/strix/agents/StrixAgent prompt_dir
            /home/swift/workstation/github/strix/strix/skills skills_dir
            """
            prompt_dir = get_strix_resource_path("agents", agent_name)
            skills_dir = get_strix_resource_path("skills")
            logger.debug(
                "事件=prompt_paths 说明=加载提示词路径 字段=prompt_dir=%s,skills_dir=%s",
                prompt_dir,
                skills_dir,
            )
            env = Environment(
                loader=FileSystemLoader([prompt_dir, skills_dir]),
                autoescape=select_autoescape(enabled_extensions=(), default_for_string=False),
            )

            skills_to_load = [
                *list(self.config.skills or []),
                f"scan_modes/{self.config.scan_mode}",
            ]
            skill_content = load_skills(skills_to_load)
            env.globals["get_skill"] = lambda name: skill_content.get(name, "")

            """
            打印tools目录中所有函数的xml格式的描述，比如函数参数 函数的意义 函数怎么做 等等
            """
            result = env.get_template("system_prompt.jinja").render(
                get_tools_prompt=get_tools_prompt,
                loaded_skill_names=list(skill_content.keys()),
                skills =skill_content,
            )
            """
            system_prompt.jinja中的内容
            包括模型返回的格式
            以及可调用的工具有哪些
            以及针对那种扫描模式，比如 quick deep，然后把skill中关于扫描模式的md文件加载最后
            """
            return str(result)
        except Exception as e:  # noqa: BLE001
            logger.error("事件=prompt_load 说明=加载 system prompt 失败 字段=error=%s", e)
            return ""

    def set_agent_identity(self, agent_name: str | None, agent_id: str | None) -> None:
        if agent_name:
            self.agent_name = agent_name
        if agent_id:
            self.agent_id = agent_id

    def set_iteration(self, iteration: int | None) -> None:
        self._current_iteration = iteration

    def set_log_delta_messages(self, messages: list[dict[str, Any]] | None) -> None:
        self._log_delta_messages = messages

    def generate(self, conversation_history: list[dict[str, Any]]) -> LLMResponse:
        """
        message包含系统提示词用户提示词等等，比如
        [{"role": "system", "content": self.system_prompt},
        {"role": "user", "content": self.user_prompt}]
        """
        messages = self._prepare_messages(conversation_history)
        max_retries = int(Config.get("strix_llm_max_retries") or "5")
        for attempt in range(max_retries + 1):
            try:
                self._total_stats.requests += 1
                response = completion(**self._build_completion_args(messages))
                self._update_usage_stats(response)

                content = ""
                if response and getattr(response, "choices", None):
                    content = response.choices[0].message.content or ""
                """
                _truncate_to_first_function只拿到第一个大模型返回的函数工具格式
                fix_incomplete_tool_call针对大模型的返回格式如果缺少<tool>这种标签缺失的格式进行修复

                """
                content = fix_incomplete_tool_call(_truncate_to_first_function(content))
                return LLMResponse(
                    content=content,
                    tool_invocations=parse_tool_invocations(content),
                    thinking_blocks=None,
                )
            except Exception as e:  # noqa: BLE001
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
        label = self._format_round_label(round_id)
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

    def _format_round_label(self, round_id: int) -> str:
        mapping = {
            1: "第一",
            2: "第二",
            3: "第三",
            4: "第四",
            5: "第五",
            6: "第六",
            7: "第七",
            8: "第八",
            9: "第九",
            10: "第十",
        }
        if round_id in mapping:
            return mapping[round_id]
        return f"第{round_id}"

    def _build_completion_args(self, messages: list[dict[str, Any]]) -> dict[str, Any]:
        if not self._supports_vision():
            messages = self._strip_images(messages)

        args: dict[str, Any] = {
            "model": self.config.model_name,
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

        return args

    def _debug_tool_io_enabled(self) -> bool:
        value = os.getenv("STRIX_DEBUG") or os.getenv("STRIX_LOG_DEBUG")
        if not value:
            return False
        return value.strip().lower() in {"1", "true", "yes", "on"}

    def _debug_print_tool_calls(self, content: str) -> None:
        if not self._debug_tool_io_enabled():
            return
        tool_blocks = re.findall(r"<function=[^>]+>.*?</function>", content, flags=re.DOTALL)
        for block in tool_blocks:
            print("[tool-call]\n" + block.strip(), flush=True)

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
        raise LLMRequestFailedError(f"LLM request failed: {type(e).__name__}", str(e)) from e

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
