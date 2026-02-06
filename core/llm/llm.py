import hashlib
import re
import time
import weakref
from dataclasses import dataclass
from typing import Any

import litellm
from jinja2 import Environment, FileSystemLoader, select_autoescape

from core.utils.logging import format_tool_results_for_log, get_logger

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

_LLM_INSTANCES: "weakref.WeakSet[LLM]" = weakref.WeakSet()


def get_llm_instances() -> list["LLM"]:
    """获取当前存活的 LLM 实例列表。"""
    return list(_LLM_INSTANCES)


class LLMRequestFailedError(Exception):
    def __init__(self, message: str, details: str | None = None):
        """初始化 LLM 请求失败异常，可附带详情信息。"""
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
        """序列化统计数据，用于日志或上报。"""
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cached_tokens": self.cached_tokens,
            "cost": round(self.cost, 4),
            "requests": self.requests,
        }


class LLM:
    def __init__(self, config: LLMConfig, agent_name: str | None = None):
        """初始化 LLM 客户端状态并加载系统提示词。"""
        self.config = config
        self.agent_name = agent_name
        self.agent_id: str | None = None
        self._total_stats = RequestStats()
        _LLM_INSTANCES.add(self)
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
        """渲染系统提示词模板，注入工具与技能内容。"""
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

            tools_prompt = get_tools_prompt()

            skills_to_load = [
                *list(self.config.skills or []),
                f"scan_modes/{self.config.scan_mode}",
            ]
            logger.debug(
                "事件=prompt_skills_request 说明=请求加载技能 字段=skills_to_load=%s,scan_mode=%s",
                skills_to_load,
                self.config.scan_mode,
            )
            skill_content = load_skills(skills_to_load)
            loaded_skill_names = list(skill_content.keys())
            loaded_set = set(loaded_skill_names)
            missing = []
            for name in skills_to_load:
                key = name[:-3] if name.endswith(".md") else name
                key = key.replace("\\", "/")
                if key not in loaded_set:
                    missing.append(key)

            def _first_line(text: str) -> str:
                """返回首个非空行，截断用于日志展示。"""
                for line in text.splitlines():
                    stripped = line.strip()
                    if stripped:
                        return stripped[:120]
                return ""

            # 日志辅助函数：生成文本短哈希，便于对比提示词变更。
            def _short_hash(text: str) -> str:
                """返回短哈希字符串，便于日志关联。"""
                if not text:
                    return ""
                return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]

            # 日志辅助函数：提取锚点附近片段，快速定位关键段落是否存在。
            def _anchor_preview(text: str, anchor: str, span: int = 80) -> str:
                """返回锚点附近的简短预览文本，用于日志。"""
                idx = text.find(anchor)
                if idx == -1:
                    return ""
                start = max(0, idx - span)
                end = min(len(text), idx + len(anchor) + span)
                return text[start:end].replace("\n", "\\n")

            # 日志辅助函数：抽样提示词的开头/中间/结尾，观察整体结构。
            def _sample_sections(text: str, width: int = 120) -> tuple[str, str, str]:
                """返回开头/中间/结尾样本，用于日志观察结构。"""
                if not text:
                    return ("", "", "")
                if len(text) <= width * 3:
                    begin = text[:width]
                    middle = text[width : width * 2]
                    end = text[-width:]
                    return (
                        begin.replace("\n", "\\n"),
                        middle.replace("\n", "\\n"),
                        end.replace("\n", "\\n"),
                    )
                mid = len(text) // 2
                begin = text[:width]
                middle = text[mid - width // 2 : mid + width // 2]
                end = text[-width:]
                return (
                    begin.replace("\n", "\\n"),
                    middle.replace("\n", "\\n"),
                    end.replace("\n", "\\n"),
                )

            skill_previews = {k: _first_line(v) for k, v in skill_content.items()}
            total_skill_chars = sum(len(v) for v in skill_content.values())
            logger.debug(
                "事件=prompt_skills_loaded 说明=技能加载结果 字段=loaded=%s,missing=%s,count=%s,total_chars=%s,skill_previews=%s",
                loaded_skill_names,
                missing,
                len(loaded_skill_names),
                total_skill_chars,
                skill_previews,
            )
            if loaded_skill_names:
                skills_parts = ["<specialized_knowledge>"]
                for name in loaded_skill_names:
                    skills_parts.append(f"<{name}>")
                    skills_parts.append(skill_content.get(name, ""))
                    skills_parts.append(f"</{name}>")
                skills_parts.append("</specialized_knowledge>")
                skills_block = "\n".join(skills_parts)
            else:
                skills_block = ""

            skills_len = len(skills_block)
            skills_lines = skills_block.count("\n") + 1 if skills_block else 0
            tools_len = len(tools_prompt)
            tools_lines = tools_prompt.count("\n") + 1 if tools_prompt else 0
            tools_count = tools_prompt.count("<tool name=")
            tools_hash = _short_hash(tools_prompt)
            skills_hash = _short_hash(skills_block)
            env.globals["get_skill"] = lambda name: skill_content.get(name, "")

            """
            打印tools目录中所有函数的xml格式的描述，比如函数参数 函数的意义 函数怎么做 等等
            """
            result = env.get_template("system_prompt.jinja").render(
                get_tools_prompt=lambda: tools_prompt,
                loaded_skill_names=loaded_skill_names,
                skills=skill_content,
            )
            """
            system_prompt.jinja中的内容
            包括模型返回的格式
            以及可调用的工具有哪些
            以及针对那种扫描模式，比如 quick deep，然后把skill中关于扫描模式的md文件加载最后
            """
            prompt_text = str(result)
            total_len = len(prompt_text)
            total_lines = prompt_text.count("\n") + 1 if prompt_text else 0
            prompt_hash = _short_hash(prompt_text)
            anchor_tool_start = _anchor_preview(prompt_text, "<tool_usage>")
            anchor_tool_end = _anchor_preview(prompt_text, "</tool_usage>")
            anchor_skills = _anchor_preview(prompt_text, "<specialized_knowledge>")
            sample_begin, sample_middle, sample_end = _sample_sections(prompt_text)
            logger.debug(
                "事件=prompt_render_stats 说明=系统提示词统计 字段=total_len=%s,total_lines=%s,tools_len=%s,tools_lines=%s,skills_len=%s,skills_lines=%s,tools_count=%s",
                total_len,
                total_lines,
                tools_len,
                tools_lines,
                skills_len,
                skills_lines,
                tools_count,
            )
            logger.debug(
                "事件=prompt_render_hash 说明=系统提示词指纹 字段=prompt=%s,tools=%s,skills=%s",
                prompt_hash,
                tools_hash,
                skills_hash,
            )
            logger.debug(
                "事件=prompt_render_anchors 说明=关键锚点预览 字段=tool_usage_start=%s,tool_usage_end=%s,skills_start=%s",
                anchor_tool_start,
                anchor_tool_end,
                anchor_skills,
            )
            logger.debug(
                "事件=prompt_render_sample 说明=系统提示词采样 字段=begin=%s,middle=%s,end=%s",
                sample_begin,
                sample_middle,
                sample_end,
            )
            return prompt_text
        except Exception as e:  # noqa: BLE001
            logger.error("事件=prompt_load 说明=加载 system prompt 失败 字段=error=%s", e)
            return ""

    def set_agent_identity(self, agent_name: str | None, agent_id: str | None) -> None:
        """设置提示词中使用的 agent 标识信息。"""
        if agent_name:
            self.agent_name = agent_name
        if agent_id:
            self.agent_id = agent_id

    def set_iteration(self, iteration: int | None) -> None:
        """设置当前迭代编号，用于日志显示。"""
        self._current_iteration = iteration

    def set_log_delta_messages(self, messages: list[dict[str, Any]] | None) -> None:
        """设置用于日志输出的增量消息列表。"""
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
        """基于历史消息与系统提示词构建模型消息列表。"""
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
        """输出请求消息摘要与详细日志。"""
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
        """根据模型能力组装 completion 参数。"""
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
        """判断是否启用工具 I/O 调试日志。"""
        value = Config.get("strix_debug") or Config.get("strix_log_debug")
        if not value:
            return False
        return value.strip().lower() in {"1", "true", "yes", "on"}

    def _debug_print_tool_calls(self, content: str) -> None:
        """在开启调试时输出工具调用块到 stdout。"""
        if not self._debug_tool_io_enabled():
            return
        tool_blocks = re.findall(r"<function=[^>]+>.*?</function>", content, flags=re.DOTALL)
        for block in tool_blocks:
            print("[tool-call]\n" + block.strip(), flush=True)

    def _update_usage_stats(self, response: Any) -> None:
        """累加 completion 响应中的 token 与费用统计。"""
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
        """根据错误状态码判断是否重试。"""
        code = getattr(e, "status_code", None) or getattr(
            getattr(e, "response", None), "status_code", None
        )
        return code is None or litellm._should_retry(code)

    def _raise_error(self, e: Exception) -> None:
        """封装并抛出 LLMRequestFailedError。"""
        raise LLMRequestFailedError(f"LLM request failed: {type(e).__name__}", str(e)) from e

    def _is_anthropic(self) -> bool:
        """判断模型是否为 Anthropic/Claude。"""
        if not self.config.model_name:
            return False
        return any(p in self.config.model_name.lower() for p in ["anthropic/", "claude"])

    def _supports_vision(self) -> bool:
        """判断模型是否支持视觉输入。"""
        try:
            return bool(supports_vision(model=self.config.model_name))
        except Exception:  # noqa: BLE001
            return False

    def _supports_reasoning(self) -> bool:
        """判断模型是否支持 reasoning_effort。"""
        try:
            return bool(supports_reasoning(model=self.config.model_name))
        except Exception:  # noqa: BLE001
            return False

    def _strip_images(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """对不支持视觉的模型移除图片内容。"""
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
        """在支持时为 system 消息添加缓存控制提示。"""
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
