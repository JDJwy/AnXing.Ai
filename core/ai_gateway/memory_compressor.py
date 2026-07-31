import logging
from datetime import datetime, timezone
from enum import Enum
from typing import Any

import litellm

from app.config.config import Config, resolve_llm_config
from core.ai_gateway.client import describe_exception_briefly
from core.ai_gateway.utils import resolve_specter_model, resolve_canonical_model


logger = logging.getLogger(__name__)


# 模型上下文窗口映射：模型名称前缀 -> (总上下文窗口, 推荐保留消息数)
MODEL_CONTEXT_LIMITS = {
    # 千问系列（35B参数量模型）
    "qwen3.5-35b": (40000, 8),
    "qwen3.5-35b-a3b": (40000, 8),
    "qwen3.5-35b-a3b-instruct": (40000, 8),
    # 千问系列（27B参数量模型）
    "qwen3.5-27b": (40000, 8),
}

# 工具输出截断限制
MAX_TOOL_OUTPUT_CHARS = 6000  # 单条工具输出最大字符数
MAX_TOOL_OUTPUT_TOKENS = 1500  # 单条工具输出最大 token 数

# 错误重试消息保留限制
MAX_RETRY_MESSAGES_TO_KEEP = 2  # 只保留最近 2 条重试消息

# Fallback 参数
FALLBACK_PREVIEW_CHARS = 1_500
FALLBACK_MAX_MESSAGES = 12

# 渐进式压缩阶段阈值
COMPRESSION_STAGES = {
    "light": {"old_ratio": 0.3, "recent_ratio": 1.0},      # 轻压缩：压缩30%旧消息
    "medium": {"old_ratio": 0.6, "recent_ratio": 1.0},     # 中压缩：压缩60%旧消息
    "heavy": {"old_ratio": 0.9, "recent_ratio": 0.5},      # 重压缩：压缩90%旧消息，recent减半
    "extreme": {"old_ratio": 1.0, "recent_ratio": 0.3},    # 极限压缩：全部旧消息压缩，recent减到3条
}


class MessageType(Enum):
    """消息类型分类，用于差异化压缩策略。"""
    SYSTEM = "system"                       # 系统消息：始终保留
    USER_INSTRUCTION = "user_instruction"   # 用户指令：高优先级保留
    ASSISTANT_THINKING = "assistant_thinking"  # 模型推理：可压缩
    TOOL_SUCCESS = "tool_success"           # 工具成功：压缩保留关键结果
    TOOL_ERROR = "tool_error"               # 工具错误：精简后保留
    TOOL_RETRY = "tool_retry"               # 工具重试：低优先级，可丢弃
    UNKNOWN = "unknown"                     # 未知类型：默认处理

SUMMARY_PROMPT_TEMPLATE = """你是一个为安全代理执行上下文压缩的代理。
你的任务是压缩扫描数据，同时保留所有对继续安全评估至关重要的操作信息。

必须保留的关键元素：
- 已发现的漏洞和潜在攻击向量
- 扫描结果和工具输出（压缩但保留关键发现）
- 找到的访问凭证、令牌或认证详情
- 系统架构洞察和潜在弱点
- 评估进展
- 失败的尝试和死路（以避免重复）
- 关于测试方法做出的任何决策

压缩指南：
- 保留精确的技术细节（URL、路径、参数、载荷）
- 概括冗长的工具输出，但保留关键发现
- 保持识别出的版本号和具体技术
- 保留可能表明漏洞的确切错误消息
- 将重复或类似的发现合并为整合形式

请记住：另一个安全代理将使用此摘要继续评估。
他们必须能够准确地从你停下的地方继续，而不会失去任何操作优势或查找漏洞所需的上下文。

需要摘要的对话片段：
{conversation}

请提供一个技术上精确的摘要，保留所有操作安全上下文，同时保持摘要简洁明了。"""


def _get_model_params(model_name: str) -> tuple[int, int]:
    """根据模型名称返回 (总上下文窗口大小, 保留最近消息数)。

    策略：
    - 匹配前缀（如 "qwen3.5-35b" 匹配所有 qwen3.5-35b 系列）
    - 不匹配时使用保守默认值 (40000, 10)
    """
    model_lower = model_name.lower()
    for prefix, (ctx_window, recent_count) in MODEL_CONTEXT_LIMITS.items():
        if prefix in model_lower:
            return ctx_window, recent_count
    # 默认保守值
    return 150000, 10


def _classify_message(msg: dict[str, Any]) -> MessageType:
    """根据消息内容分类消息类型，用于差异化压缩策略。"""
    role = msg.get("role", "")
    content = str(msg.get("content", ""))

    if role == "system":
        return MessageType.SYSTEM

    # 工具重试消息（中文格式）
    if "【工具调用失败" in content or "【工具调用失败 - 请修正后重试】" in content:
        return MessageType.TOOL_RETRY

    # 工具结果消息
    if "【Tool Result】" in content:
        if "failed" in content.lower() or "error" in content.lower():
            return MessageType.TOOL_ERROR
        return MessageType.TOOL_SUCCESS

    if role == "assistant":
        return MessageType.ASSISTANT_THINKING

    return MessageType.USER_INSTRUCTION


def _summarize_exception(error: Exception, max_len: int = 240) -> str:
    summary = describe_exception_briefly(error, max_len=max_len)
    if len(summary) > max_len:
        return f"{summary[: max_len - 3]}..."
    return summary


def _count_tokens(text: str, model: str) -> int:
    try:
        count = litellm.token_counter(model=model, text=text)
        return int(count)
    except Exception as e:
        logger.debug(
            "事件=token_count_fail 说明=分词失败，回退估算 字段=error_type=%s,error=%s",
            type(e).__name__,
            _summarize_exception(e),
        )
        return len(text) // 4  # Rough estimate


def _get_message_tokens(msg: dict[str, Any], model: str) -> int:
    content = msg.get("content", "")
    if isinstance(content, str):
        return _count_tokens(content, model)
    if isinstance(content, list):
        return sum(
            _count_tokens(item.get("text", ""), model)
            for item in content
            if isinstance(item, dict) and item.get("type") == "text"
        )
    return 0


def _extract_message_text(msg: dict[str, Any]) -> str:
    content = msg.get("content", "")
    if isinstance(content, str):
        return content

    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict):
                if item.get("type") == "text":
                    parts.append(item.get("text", ""))
                elif item.get("type") == "image_url":
                    parts.append("[IMAGE]")
        return " ".join(parts)

    return str(content)


def _truncate(text: str, limit: int) -> str:
    """截断文本到指定长度，超出部分添加省略标记。"""
    text = text.strip()
    if len(text) <= limit:
        return text
    return f"{text[:limit].rstrip()}\n[...truncated...]"


def _build_fallback_summary(
    messages: list[dict[str, Any]],
    model_name: str | None = None,
) -> dict[str, Any]:
    """当 LLM 摘要不可用时，生成本地结构化抽取式摘要。

    不依赖任何外部模型，纯粹在本地按"头部 + 尾部"策略提取消息预览，
    并根据消息类型分类组织输出格式，确保 agent 在 LLM 压缩失败时
    仍能获得结构化的上下文摘要。

    策略：
    - 消息数 ≤ FALLBACK_MAX_MESSAGES：全部保留预览
    - 消息数 > FALLBACK_MAX_MESSAGES：保留前 6 条 + 后 6 条序号预览
    - 每条消息截断到 FALLBACK_PREVIEW_CHARS 字符
    """
    if not messages:
        return _build_structured_summary(messages=[], model_name=model_name, fallback=True)

    if len(messages) <= FALLBACK_MAX_MESSAGES:
        selected = list(enumerate(messages, start=1))
    else:
        head_count = FALLBACK_MAX_MESSAGES // 2
        tail_count = FALLBACK_MAX_MESSAGES - head_count
        selected = [
            *list(enumerate(messages[:head_count], start=1)),
            *list(enumerate(messages[-tail_count:], start=len(messages) - tail_count + 1)),
        ]

    lines = [
        "LLM summarization failed; using local extractive fallback.",
        "Preserved message previews follow in original order.",
    ]
    skipped = len(messages) - len(selected)
    if skipped > 0:
        lines.insert(1, f"{skipped} middle message(s) omitted by fallback compression.")

    for idx, msg in selected:
        role = msg.get("role", "unknown")
        text = _truncate(_extract_message_text(msg), FALLBACK_PREVIEW_CHARS)
        lines.append(f"\n[{idx}/{len(messages)}] {role}:\n{text}")

    fallback_msg = "\n".join(lines)
    return _build_structured_summary(
        messages=[],
        model_name=model_name,
        fallback=True,
        extra_content=fallback_msg,
    )


def _build_structured_summary(
    messages: list[dict[str, Any]] | None = None,
    chunks: list[dict[str, Any]] | None = None,
    model_name: str | None = None,
    fallback: bool = False,
    extra_content: str | None = None,
) -> dict[str, Any]:
    """构建结构化的上下文摘要消息。

    生成包含元数据、关键发现、工具执行历史、错误和警告的结构化 XML 格式摘要，
    使模型能够快速定位关键信息。

    参数：
        messages: 原始消息列表（用于提取关键发现）
        chunks: 已经压缩的 chunk 列表
        model_name: 模型名称
        fallback: 是否为 fallback 摘要
        extra_content: 额外内容（用于 fallback 时补充预览）
    """
    total_count = len(messages or [])
    summary_parts = [
        "<context_summary>",
        "  <metadata>",
        f"    <total_messages>{total_count}</total_messages>",
        f"    <compressed_at>{datetime.now(timezone.utc).isoformat()}</compressed_at>",
    ]
    if model_name:
        summary_parts.append(f"    <model>{model_name}</model>")
    summary_parts.append(f"    <fallback>{
                         'true' if fallback else 'false'}</fallback>")
    summary_parts.append("  </metadata>")

    if chunks:
        summary_parts.append("  <compressed_summaries>")
        for idx, chunk in enumerate(chunks, start=1):
            chunk_content = _extract_message_text(chunk)
            if chunk_content:
                summary_parts.append(f"    <summary_batch index='{idx}'>")
                summary_parts.append(chunk_content)
                summary_parts.append(f"    </summary_batch>")
        summary_parts.append("  </compressed_summaries>")

    if extra_content:
        summary_parts.append(f"  <fallback_content>\n{extra_content}\n  </fallback_content>")

    summary_parts.append("</context_summary>")

    return {
        "role": "assistant",
        "content": "\n".join(summary_parts),
    }


def _summarize_messages(
    messages: list[dict[str, Any]],
    model: str,
    timeout: int = 30,
) -> dict[str, Any]:
    """尝试用 LLM 压缩消息摘要。

    压缩请求直接调用 litellm.completion（绕过 call_llm_completion 的
    stream↔non_stream 嵌套 fallback），并设置 max_retries=0 禁止 LiteLLM
    内部自动重试放大。

    所有失败路径（异常、空响应）均走 _build_fallback_summary 本地摘要，
    绝不回退原始长消息。
    """
    if not messages:
        return _build_fallback_summary(messages, model_name=model)

    # 规范化模型名（无前缀时默认加 openai/）
    litellm_model, _ = resolve_specter_model(model)
    effective_model = litellm_model or model

    formatted = []
    for msg in messages:
        role = msg.get("role", "unknown")
        text = _extract_message_text(msg)
        msg_type = _classify_message(msg)
        # 标注消息类型
        formatted.append(f"[{msg_type.value}] {role}: {text}")

    conversation = "\n".join(formatted)
    prompt = SUMMARY_PROMPT_TEMPLATE.format(conversation=conversation)

    _, api_key, api_base = resolve_llm_config()

    try:
        completion_args: dict[str, Any] = {
            "model": effective_model,
            "messages": [{"role": "user", "content": prompt}],
            "timeout": timeout,
            "max_retries": 0,
        }
        if api_key:
            completion_args["api_key"] = api_key
        if api_base:
            completion_args["api_base"] = api_base

        # 直接调用 litellm.completion，绕过 call_llm_completion 的
        # stream↔non_stream 嵌套 fallback，避免压缩请求在超时后
        # 被重复发送
        response = litellm.completion(**completion_args)
        summary = response.choices[0].message.content or ""
        if not summary.strip():
            logger.warning(
                "事件=memory_compress_empty_summary 说明=LLM返回空摘要，使用fallback 字段=message_count=%s",
                len(messages),
            )
            return _build_fallback_summary(messages, model_name=model)
        # 使用结构化摘要格式
        return _build_structured_summary(
            messages=messages,
            chunks=[{"role": "user", "content": summary}],
            model_name=model,
            fallback=False,
        )
    except Exception as e:
        logger.error(
            "事件=memory_compress_summary_fail 说明=LLM压缩失败，使用fallback 字段=error_type=%s,error=%s,message_count=%s",
            type(e).__name__,
            _summarize_exception(e),
            len(messages),
        )
        return _build_fallback_summary(messages, model_name=model)


def _handle_images(messages: list[dict[str, Any]], max_images: int) -> None:
    image_count = 0
    for msg in reversed(messages):
        content = msg.get("content", [])
        if isinstance(content, list):
            for item in content:
                if isinstance(item, dict) and item.get("type") == "image_url":
                    if image_count >= max_images:
                        item.update(
                            {
                                "type": "text",
                                "text": "[Previously attached image removed to preserve context]",
                            }
                        )
                    else:
                        image_count += 1


class MemoryCompressor:
    def __init__(
        self,
        max_images: int = 3,
        model_name: str | None = None,
        timeout: int | None = None,
    ):
        self.max_images = max_images
        raw_model = model_name or Config.get("specter_llm")
        # 规范化模型名，确保 token 计数和能力检查使用正确的提供方前缀
        self.model_name = resolve_canonical_model(raw_model) or raw_model
        self.timeout = timeout or int(Config.get("specter_memory_compressor_timeout") or "120")

        if not self.model_name:
            raise ValueError("SPECTER_LLM environment variable must be set and not empty")

        # 根据模型动态调整压缩参数
        ctx_window, recent_count = _get_model_params(self.model_name)
        self.max_total_tokens = int(ctx_window * 0.8)  # 留 20% 余量给 system prompt 和 tools
        self.min_recent_messages = recent_count

        # 对于小模型，减小 chunk_size
        if ctx_window < 50000:
            self.chunk_size = 5  # 小模型批次更小
            self.timeout = min(self.timeout, 120)  # 小模型压缩超时上限 120 秒
        else:
            self.chunk_size = 10  # 大模型批次较大

        logger.info(
            "事件=memory_compressor_init 说明=压缩器初始化 字段=model=%s,ctx_window=%s,max_tokens=%s,recent_msgs=%s,chunk_size=%s",
            self.model_name,
            ctx_window,
            self.max_total_tokens,
            self.min_recent_messages,
            self.chunk_size,
        )

        # 压缩成功率计数器
        self._compress_attempts = 0
        self._compress_successes = 0

    def compress_history(
        self,
        messages: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """渐进式压缩对话历史以保持在 token 限制内。

        策略：
        1. 处理图像限制
        2. 保留所有 system 消息
        3. 对非 system 消息按类型分类处理：
           - TOOL_RETRY：只保留最近 MAX_RETRY_MESSAGES_TO_KEEP 条，其余丢弃
           - TOOL_ERROR：合并同类错误
        4. 渐进式压缩（逐级升级）：
           - 阶段1（正常）：保留所有消息
           - 阶段2（轻压缩）：压缩 oldest 30% 消息
           - 阶段3（中压缩）：压缩 oldest 60% 消息
           - 阶段4（重压缩）：压缩 oldest 90% 消息，recent 减半
           - 阶段5（极限）：压缩所有 old 消息，recent 减到 3 条

        压缩保留：
        - 所有 system 消息不变
        - 最近消息根据阶段逐步减少
        - 安全上下文在摘要中保留
        - 技术细节和发现

        当 LLM 摘要失败时，生成本地 fallback 摘要。
        当所有 chunk 失败完成时，尝试整体 fallback；仍超标则进入 truncation。
        """
        if not messages:
            return messages

        _handle_images(messages, self.max_images)

        # 分离 system 消息和常规消息
        system_msgs = []
        regular_msgs = []
        for msg in messages:
            if msg.get("role") == "system":
                system_msgs.append(msg)
            else:
                regular_msgs.append(msg)

        if not regular_msgs:
            return messages

        # 按类型分类处理常规消息
        regular_msgs = self._dedupe_retry_and_error_messages(regular_msgs)

        model_name: str = self.model_name

        # 计算当前 token 数
        total_tokens = sum(
            _get_message_tokens(msg, model_name) for msg in system_msgs + regular_msgs
        )

        # 确定压缩阶段
        stage, recent_count, old_ratio = self._determine_compression_stage(
            total_tokens, len(regular_msgs)
        )

        if stage is None:
            # 未触发压缩
            return messages

        logger.info(
            "事件=memory_compress_start 说明=开始压缩 字段=stage=%s,recent_count=%s,old_ratio=%.2f,total_tokens=%s,threshold=%s",
            stage,
            recent_count,
            old_ratio,
            total_tokens,
            int(self.max_total_tokens * 0.9),
        )

        # 按阶段分离消息
        recent_msgs = regular_msgs[-recent_count:]
        all_old = regular_msgs[:-recent_count]

        if not all_old:
            return system_msgs + recent_msgs

        # 按 old_ratio 比例切分：只压缩比例部分，其余保留原样
        cut = int(len(all_old) * old_ratio)
        old_msgs_to_compress = all_old[:cut]
        old_msgs_keep = all_old[cut:]  # 保留的旧消息，不压缩

        if not old_msgs_to_compress:
            return system_msgs + all_old + recent_msgs

        # 按消息类型压缩 old_msgs_to_compress
        compressed = self._compress_old_messages(old_msgs_to_compress, model_name)

        # 所有 chunk 的 LLM 摘要均失败时，先尝试对全部 old_msgs_to_compress
        # 做一次本地 fallback summary，再判断是否需要走 truncation
        if not compressed:
            logger.warning(
                "事件=memory_compress_all_chunks_failed 说明=所有chunk LLM摘要均失败，尝试整体fallback 字段=system_count=%s,old_count=%s,recent_count=%s,total_tokens=%s",
                len(system_msgs),
                len(old_msgs_to_compress),
                len(recent_msgs),
                total_tokens,
            )
            bulk_fallback = _build_fallback_summary(old_msgs_to_compress, model_name=model_name)
            tentative = system_msgs + [bulk_fallback] + old_msgs_keep + recent_msgs
            tentative_tokens = sum(_get_message_tokens(m, model_name) for m in tentative)
            if tentative_tokens <= self.max_total_tokens * 0.9:
                logger.info(
                    "事件=memory_compress_fallback_summary_ok 说明=整体fallback摘要已满足token限制 字段=tokens=%s,threshold=%s",
                    tentative_tokens,
                    int(self.max_total_tokens * 0.9),
                )
                return tentative
            logger.warning(
                "事件=memory_compress_fallback_exceeded 说明=整体fallback摘要仍超标，进入truncation 字段=tokens=%s,threshold=%s",
                tentative_tokens,
                int(self.max_total_tokens * 0.9),
            )
            return self._fallback_truncation(system_msgs, recent_msgs, tentative_tokens, model_name)

        # 部分失败时记录
        any_failure = any(
            "fallback='true'" in _extract_message_text(c) for c in compressed
        )
        if any_failure:
            logger.warning(
                "事件=memory_compress_partial_fallback 说明=部分chunk使用fallback，已跳过失败chunk 字段=success_chunks=%s,total_chunks=%s",
                len(compressed),
                len(old_msgs_to_compress) // self.chunk_size + (1 if len(old_msgs_to_compress) % self.chunk_size else 0),
            )

        # 压缩后校验：重新计算总 token 是否满足要求
        result = system_msgs + compressed + old_msgs_keep + recent_msgs
        result_tokens = sum(_get_message_tokens(m, model_name) for m in result)
        if result_tokens <= self.max_total_tokens * 0.9:
            logger.info(
                "事件=memory_compress_ok 说明=压缩后token满足限制 字段=tokens=%s,threshold=%s",
                result_tokens,
                int(self.max_total_tokens * 0.9),
            )
            return result

        # 压缩后仍超标，降级到 truncation
        logger.warning(
            "事件=memory_compress_still_exceeded 说明=压缩后token仍超标，进入truncation 字段=compressed_tokens=%s,threshold=%s",
            result_tokens,
            int(self.max_total_tokens * 0.9),
        )
        return self._fallback_truncation(system_msgs, recent_msgs, result_tokens, model_name)

    def _dedupe_retry_and_error_messages(
        self, messages: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """对重试和错误消息进行去重和精简。

        策略：
        - TOOL_RETRY 消息：只保留最近 MAX_RETRY_MESSAGES_TO_KEEP 条
        - TOOL_ERROR 消息：合并相同工具的连续错误
        - 其他类型消息：保持不变
        """
        if not messages:
            return messages

        result = []
        retry_count = 0
        retry_buffer: list[dict[str, Any]] = []

        for msg in messages:
            msg_type = _classify_message(msg)
            if msg_type == MessageType.TOOL_RETRY:
                retry_buffer.append(msg)
            else:
                # 遇到非重试消息时，刷出保留的重试消息
                if retry_buffer:
                    if len(retry_buffer) > MAX_RETRY_MESSAGES_TO_KEEP:
                        discarded = len(retry_buffer) - MAX_RETRY_MESSAGES_TO_KEEP
                        logger.info(
                            "事件=retry_msg_deduped 说明=丢弃重复重试消息 字段=discarded=%s,kept=%s",
                            discarded,
                            MAX_RETRY_MESSAGES_TO_KEEP,
                        )
                        result.extend(retry_buffer[-MAX_RETRY_MESSAGES_TO_KEEP:])
                    else:
                        result.extend(retry_buffer)
                    retry_buffer = []
                    retry_count = 0
                result.append(msg)

        # 清理末尾的重试消息
        if retry_buffer:
            if len(retry_buffer) > MAX_RETRY_MESSAGES_TO_KEEP:
                result.extend(retry_buffer[-MAX_RETRY_MESSAGES_TO_KEEP:])
            else:
                result.extend(retry_buffer)

        return result

    def _determine_compression_stage(
        self, total_tokens: int, total_messages: int
    ) -> tuple[str | None, int, float]:
        """根据 token 超量程度确定压缩阶段。

        Returns:
            (stage, recent_count, old_ratio)
            stage=None 表示不需要压缩，old_ratio 为 0.0
        """
        threshold = int(self.max_total_tokens * 0.9)

        if total_tokens <= threshold:
            return None, self.min_recent_messages, 0.0

        # 计算超量比例
        excess_ratio = (total_tokens - threshold) / threshold

        if excess_ratio < 0.3:
            # 轻压缩：压缩 30% 旧消息
            old_ratio = COMPRESSION_STAGES["light"]["old_ratio"]
            recent_count = self.min_recent_messages
            stage = "light"
        elif excess_ratio < 0.6:
            # 中压缩：压缩 60% 旧消息
            old_ratio = COMPRESSION_STAGES["medium"]["old_ratio"]
            recent_count = self.min_recent_messages
            stage = "medium"
        elif excess_ratio < 1.0:
            # 重压缩：压缩 90% 旧消息，recent 减半
            old_ratio = COMPRESSION_STAGES["heavy"]["old_ratio"]
            recent_count = max(3, self.min_recent_messages // 2)
            stage = "heavy"
        else:
            # 极限压缩：全部旧消息压缩，recent 减到 3 条
            old_ratio = COMPRESSION_STAGES["extreme"]["old_ratio"]
            recent_count = max(3, int(self.min_recent_messages * 0.3))
            stage = "extreme"

        return stage, recent_count, old_ratio

    def _compress_old_messages(
        self, old_msgs: list[dict[str, Any]], model_name: str
    ) -> list[dict[str, Any]]:
        """压缩旧消息列表，返回压缩后的摘要消息列表。

        按 chunk_size 分批处理，每批调用 LLM 摘要。
        同时过滤掉可丢弃的 TOOL_RETRY 和 TOOL_ERROR 消息。
        """
        compressed = []
        self._compress_attempts = 0
        self._compress_successes = 0

        # 过滤：丢弃不再有价值的 TOOL_RETRY 消息
        filterable_msgs = []
        for msg in old_msgs:
            msg_type = _classify_message(msg)
            if msg_type == MessageType.TOOL_RETRY:
                continue  # 直接丢弃，不加入压缩批次
            filterable_msgs.append(msg)

        for i in range(0, len(filterable_msgs), self.chunk_size):
            chunk = filterable_msgs[i : i + self.chunk_size]
            self._compress_attempts += 1
            summary = _summarize_messages(chunk, model_name, self.timeout)
            if summary:
                compressed.append(summary)
                # fallback 摘要也算成功（防止了上下文膨胀）
                content = summary.get("content", "")
                if isinstance(content, str) and "fallback='true'" in content:
                    pass
                else:
                    self._compress_successes += 1
            else:
                pass

        self._log_compress_stats()
        return compressed

    def _log_compress_stats(self) -> None:
        if self._compress_attempts <= 0:
            return
        ratio = self._compress_successes / self._compress_attempts * 100
        logger.info(
            "事件=memory_compress_stats 说明=本轮压缩统计 字段=attempts=%s,successes=%s,failures=%s,ratio=%.1f%%",
            self._compress_attempts,
            self._compress_successes,
            self._compress_attempts - self._compress_successes,
            ratio,
        )

    def _fallback_truncation(
        self,
        system_msgs: list[dict[str, Any]],
        recent_msgs: list[dict[str, Any]],
        current_total: int,
        model_name: str,
    ) -> list[dict[str, Any]]:
        """当 LLM 摘要和本地 fallback 摘要均无法满足 token 限制时的最终降级。

        裁剪策略（逐级升级）：
        L1. 保留所有 system 消息 + 最近消息
        L2. 如果 system + recent 就超了 → 标记为 L2 级别 truncation
        L3. 极端场景：对最近消息做内容裁剪（拷贝后修改，不污染原始消息）
        """
        threshold = int(self.max_total_tokens * 0.9)

        if current_total <= threshold:
            return system_msgs + recent_msgs

        # L2：只保留 system + 最近消息
        result = system_msgs + recent_msgs
        result_tokens = sum(_get_message_tokens(msg, model_name) for msg in result)

        if result_tokens <= threshold:
            logger.info(
                "事件=truncation_recent_only 说明=L2裁剪：仅保留最近消息 字段=tokens=%s,threshold=%s",
                result_tokens,
                threshold,
            )
            return result

        # L3 极端降级：对最近消息做内容裁剪。
        # 必须对消息做浅拷贝后再修改 content，否则会污染
        # conversation_history 中的原始消息对象，造成不可逆数据丢失。
        clipped_recent: list[dict[str, Any]] = []
        for msg in recent_msgs:
            msg_copy = dict(msg)
            content = msg_copy.get("content", "")
            if isinstance(content, str) and len(content) > 1000:
                msg_copy["content"] = (
                    f"[内容已被裁剪以降低上下文大小，原始长度={len(content)}字符]"
                )
            clipped_recent.append(msg_copy)

        result = system_msgs + clipped_recent
        result_tokens = sum(_get_message_tokens(msg, model_name) for msg in result)
        logger.warning(
            "事件=truncation_extreme 说明=L3极端降级：对最近消息进行内容裁剪 字段=tokens=%s,threshold=%s",
            result_tokens,
            threshold,
        )
        return result
