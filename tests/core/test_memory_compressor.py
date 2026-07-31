"""memory_compressor 单元测试。

使用 setup_memory_compressor_module fixture 直接加载 memory_compressor 模块，
绕过 core.ai_gateway.__init__ 的循环导入链。
"""
from __future__ import annotations

import pathlib
import sys
from typing import Any

import pytest


_MEMORY_COMPRESSOR_MODULE: Any = None


def _load_memory_compressor() -> Any:
    """通过 SourceFileLoader 直接加载 memory_compressor 模块。"""
    import importlib.machinery
    import importlib.util

    # 预先注册被依赖的 mock 模块，避免触发完整的导入图
    if "core.ai_gateway.client" not in sys.modules:
        import types as _types

        _mock_client = _types.ModuleType("core.ai_gateway.client")

        def _describe_exception_briefly(error: Exception, max_len: int = 240) -> str:
            return str(error)[:max_len]

        def _call_llm_completion(*args: Any, **kwargs: Any) -> Any:
            return None

        _mock_client.describe_exception_briefly = _describe_exception_briefly
        _mock_client.call_llm_completion = _call_llm_completion
        sys.modules["core.ai_gateway.client"] = _mock_client

    # 预注册 session_engine 避免 __init__.py 触发完整导入链
    if "core.ai_gateway.session_engine" not in sys.modules:
        import types as _types
        _mock_session = _types.ModuleType("core.ai_gateway.session_engine")

        class _MockLLM:
            def __init__(self, *args: Any, **kwargs: Any) -> None: ...
            def generate(self, *args: Any, **kwargs: Any) -> Any: return None

        class _MockLLMRequestFailedError(Exception): ...

        _mock_session.LLM = _MockLLM
        _mock_session.LLMRequestFailedError = _MockLLMRequestFailedError
        sys.modules["core.ai_gateway.session_engine"] = _mock_session

    # 预注册 memory_compressor 自身，避免 session_engine 的循环导入
    if "core.ai_gateway.memory_compressor" not in sys.modules:
        import types as _types
        _mock_mc = _types.ModuleType("core.ai_gateway.memory_compressor")
        sys.modules["core.ai_gateway.memory_compressor"] = _mock_mc

    if "core.ai_gateway.utils" not in sys.modules:
        import types as _types

        _mock_utils = _types.ModuleType("core.ai_gateway.utils")

        def _resolve_specter_model(model: str) -> tuple[str | None, str | None]:
            return model, None

        def _resolve_canonical_model(model: str | None) -> str | None:
            return model

        _mock_utils.resolve_specter_model = _resolve_specter_model
        _mock_utils.resolve_canonical_model = _resolve_canonical_model
        sys.modules["core.ai_gateway.utils"] = _mock_utils

    if "app.config.config" not in sys.modules:
        import types as _types

        _mock_config = _types.ModuleType("app.config.config")

        class _MockConfig:
            @classmethod
            def get(cls, name: str) -> str | None:
                return None

        _mock_config.Config = _MockConfig

        def _resolve_llm_config() -> tuple[str | None, str | None, str | None]:
            return None, None, None

        _mock_config.resolve_llm_config = _resolve_llm_config
        sys.modules["app.config.config"] = _mock_config
        sys.modules["app.config"] = _types.ModuleType("app.config")
        sys.modules["app.config"].config = _mock_config
        sys.modules["app.config"].Config = _MockConfig
        sys.modules["app"] = _types.ModuleType("app")

    path = pathlib.Path.cwd() / "core" / "ai_gateway" / "memory_compressor.py"
    loader = importlib.machinery.SourceFileLoader("memory_compressor", str(path))
    spec = importlib.util.spec_from_loader("memory_compressor", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def mc() -> Any:
    """模块级 fixture：加载 memory_compressor 模块用于所有测试。"""
    global _MEMORY_COMPRESSOR_MODULE
    if _MEMORY_COMPRESSOR_MODULE is None:
        _MEMORY_COMPRESSOR_MODULE = _load_memory_compressor()
    return _MEMORY_COMPRESSOR_MODULE


def _message(index: int) -> dict[str, str]:
    return {"role": "user", "content": f"message {index} " + ("x" * 200)}


def _assistant_message(index: int, text: str) -> dict[str, str]:
    return {"role": "assistant", "content": text}


def test_truncate_within_limit(mc: Any) -> None:
    assert mc._truncate("hello", 10) == "hello"
    assert mc._truncate("  hello  ", 10) == "hello"


def test_truncate_exceeds_limit(mc: Any) -> None:
    result = mc._truncate("a" * 2000, 10)
    assert len(result) <= 100
    assert "[...truncated...]" in result
    assert result.startswith("a" * 10)


def test_truncate_empty(mc: Any) -> None:
    assert mc._truncate("   ", 10) == ""


def test_build_fallback_summary_empty(mc: Any) -> None:
    result = mc._build_fallback_summary([])
    # 新格式使用结构化 XML，验证关键字段存在
    assert "<total_messages>0</total_messages>" in result["content"]
    assert "<fallback>true</fallback>" in result["content"]
    assert result["role"] == "assistant"


def test_build_fallback_summary_few_messages(mc: Any) -> None:
    """消息数 ≤ FALLBACK_MAX_MESSAGES 时全部保留。"""
    msgs = [_message(i) for i in range(3)]
    result = mc._build_fallback_summary(msgs)
    content = result["content"]
    # 新格式验证
    assert "<fallback>true</fallback>" in content
    assert "LLM summarization failed" in content
    assert "[1/3]" in content
    assert "[2/3]" in content
    assert "[3/3]" in content
    assert "middle message(s) omitted" not in content


def test_build_fallback_summary_many_messages(mc: Any) -> None:
    """消息数 > FALLBACK_MAX_MESSAGES(12) 时保留头尾预览。"""
    msgs = [_message(i) for i in range(30)]
    result = mc._build_fallback_summary(msgs)
    content = result["content"]
    # 新格式验证
    assert "<fallback>true</fallback>" in content
    assert "[1/30]" in content
    assert "[6/30]" in content
    assert "[25/30]" in content
    assert "[30/30]" in content
    assert "middle message(s) omitted" in content
    assert "[15/30]" not in content


def test_build_fallback_summary_preserves_role(mc: Any) -> None:
    msgs = [
        {"role": "system", "content": "sys msg"},
        {"role": "assistant", "content": "assistant msg"},
        {"role": "tool", "content": "tool result"},
    ]
    result = mc._build_fallback_summary(msgs)
    content = result["content"]
    assert "system:" in content
    assert "assistant:" in content
    assert "tool:" in content
    assert "sys msg" in content
    assert "assistant msg" in content
    assert "tool result" in content


class TestSummarizeMessagesFallback:
    """验证 _summarize_messages 在异常和空响应时都走 fallback。"""

    def test_summarizer_uses_fallback_on_timeout(self, mc: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        def fake_completion(**_: Any) -> None:
            raise TimeoutError("request timed out")

        monkeypatch.setattr(mc, "resolve_llm_config", lambda: ("openai/gpt-5.4", "test-key", None))
        monkeypatch.setattr(mc.litellm, "completion", fake_completion)

        summary = mc._summarize_messages([_message(i) for i in range(20)], "openai/gpt-5.4", 5)
        # 新格式使用 XML 标签
        assert "<fallback>true</fallback>" in summary["content"]
        assert "LLM summarization failed" in summary["content"]

    def test_summarizer_uses_fallback_on_empty_response(self, mc: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        class _EmptyMsg:
            content = "   "

        class _EmptyChoice:
            message = _EmptyMsg()

        class _EmptyResponse:
            choices = [_EmptyChoice()]

        monkeypatch.setattr(mc, "resolve_llm_config", lambda: ("openai/gpt-5.4", "test-key", None))
        monkeypatch.setattr(mc.litellm, "completion", lambda **_: _EmptyResponse())

        summary = mc._summarize_messages([_message(1)], "openai/gpt-5.4", 5)
        # 新格式使用 XML 标签
        assert "<fallback>true</fallback>" in summary["content"]

    def test_summarizer_disables_litellm_retries(self, mc: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        captured: dict[str, Any] = {}

        class _Msg:
            content = "summary"

        class _Choice:
            message = _Msg()

        class _Response:
            choices = [_Choice()]

        def fake_completion(**kwargs: Any) -> object:
            captured.update(kwargs)
            return _Response()

        monkeypatch.setattr(mc, "resolve_llm_config", lambda: ("openai/gpt-5.4", "test-key", None))
        monkeypatch.setattr(mc.litellm, "completion", fake_completion)

        mc._summarize_messages([_message(1)], "openai/gpt-5.4", 5)
        assert captured["max_retries"] == 0
        assert captured["timeout"] == 5

    def test_summarizer_successful_compression(self, mc: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        class _Msg:
            content = "compressed summary text"

        class _Choice:
            message = _Msg()

        class _Response:
            choices = [_Choice()]

        monkeypatch.setattr(mc, "resolve_llm_config", lambda: ("openai/gpt-5.4", "test-key", None))
        monkeypatch.setattr(mc.litellm, "completion", lambda **_: _Response())

        summary = mc._summarize_messages([_message(i) for i in range(5)], "openai/gpt-5.4", 5)
        # 新格式：成功时没有 fallback 标记
        assert "<fallback>false</fallback>" in summary["content"]
        assert "compressed summary text" in summary["content"]
        # 新格式使用 <total_messages> 而不是 message_count=''
        assert "<total_messages>5</total_messages>" in summary["content"]


class TestMemoryCompressor:
    """验证 MemoryCompressor.compress_history 各种路径。"""

    def test_no_compression_when_below_threshold(self, mc: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(mc.Config, "get", lambda name: {"specter_llm": "openai/gpt-5.4"}.get(name))
        compressor = mc.MemoryCompressor(timeout=1)

        # 少量消息（少于 min_recent_messages），低于阈值，不触发压缩
        msgs = [_message(i) for i in range(5)]
        original = list(msgs)
        result = compressor.compress_history(msgs)
        assert result == original

    def test_compress_history_all_fallback_then_truncation(self, mc: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        """所有 chunk 都失败时，先走整体 fallback summary。
        如果 fallback 后仍超标，再走 truncation。"""
        monkeypatch.setattr(mc.Config, "get", lambda name: {"specter_llm": "openai/gpt-5.4"}.get(name))

        # 模拟 _get_message_tokens 返回大 token 数来触发压缩
        monkeypatch.setattr(mc, "_get_message_tokens", lambda *_: 5000)
        monkeypatch.setattr(
            mc,
            "_summarize_messages",
            lambda messages, *_, **__: None,
        )

        msgs = [_message(i) for i in range(20)]
        original_content = [msg["content"] for msg in msgs]
        compressor = mc.MemoryCompressor(timeout=1)
        # 设置低的 max_total_tokens 确保触发 truncation
        compressor.max_total_tokens = 100
        compressor.min_recent_messages = 2
        result = compressor.compress_history(msgs)

        assert len(result) < len(msgs)

        # 验证 L3 降级后原始消息未被修改（浅拷贝防护）
        for i, msg in enumerate(msgs):
            assert msg["content"] == original_content[i], f"原始消息 msgs[{i}] 被意外修改了!"

    def test_compress_history_partial_fallback(self, mc: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        """部分 chunk 成功时，失败 chunk 用 fallback，整体仍能返回压缩结果。"""
        monkeypatch.setattr(mc.Config, "get", lambda name: {"specter_llm": "openai/gpt-5.4"}.get(name))

        # 模拟 token 计数：普通消息 5000，压缩摘要 500（模拟摘要后变小）
        orig_token_counter = mc._get_message_tokens

        def smart_token_counter(msg, model):
            content = str(msg.get("content", ""))
            if "compressed" in content or "summary_batch" in content:
                return 500  # 压缩后的摘要很小
            return 5000  # 普通消息很大

        monkeypatch.setattr(mc, "_get_message_tokens", smart_token_counter)

        call_count = [0]

        def fail_first_chunk(messages, *_, **__):
            call_count[0] += 1
            if call_count[0] == 1:
                # 返回 None 表示 chunk 失败
                return None
            return {
                "role": "assistant",
                "content": f"<context_summary>\n  <metadata>\n    <total_messages>{len(messages)}</total_messages>\n    <fallback>false</fallback>\n  </metadata>\n  <compressed_summaries>\n    <summary_batch index='1'>\ncompressed\n    </summary_batch>\n  </compressed_summaries>\n</context_summary>",
            }

        monkeypatch.setattr(mc, "_summarize_messages", fail_first_chunk)

        msgs = [_message(i) for i in range(20)]
        compressor = mc.MemoryCompressor(timeout=1)
        compressor.max_total_tokens = 50000  # 足够大，让压缩后的结果通过验证
        compressor.min_recent_messages = 2
        result = compressor.compress_history(msgs)

        assert len(result) > 0
        compressed_contents = [msg["content"] for msg in result if "compressed" in msg["content"]]
        has_compressed = any("compressed" in c for c in compressed_contents)
        assert has_compressed

    def test_compress_history_no_old_messages(self, mc: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        """只有最近消息（无 old_msgs）时跳过压缩。"""
        monkeypatch.setattr(mc.Config, "get", lambda name: {"specter_llm": "openai/gpt-5.4"}.get(name))
        monkeypatch.setattr(mc, "_get_message_tokens", lambda *_: 100)

        msgs = [_message(i) for i in range(5)]
        compressor = mc.MemoryCompressor(timeout=1)
        result = compressor.compress_history(msgs)
        assert result == msgs

    def test_fallback_truncation_L3_clones_messages(self, mc: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        """验证 _fallback_truncation L3 创建了消息副本，不修改原始对象。"""
        monkeypatch.setattr(mc.Config, "get", lambda name: {"specter_llm": "openai/gpt-5.4"}.get(name))
        monkeypatch.setattr(mc, "_get_message_tokens", lambda *_: 100)

        compressor = mc.MemoryCompressor(timeout=1)
        compressor.max_total_tokens = 100
        recent = [_message(i) for i in range(5)]
        for msg in recent:
            msg["content"] = "x" * 3000

        original_contents = [msg["content"] for msg in recent]

        # 设置低阈值确保触发 L3
        compressor.max_total_tokens = 100
        compressor._fallback_truncation(
            system_msgs=[],
            recent_msgs=recent,
            current_total=200_000,
            model_name="openai/gpt-5.4",
        )

        for i, msg in enumerate(recent):
            assert msg["content"] == original_contents[i], f"recent[{i}] 被意外修改!"
