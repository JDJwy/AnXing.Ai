from __future__ import annotations

from core.ai_gateway.config import LLMConfig
from core.ai_gateway.memory_compressor import MemoryCompressor
from core.ai_gateway.session_engine import LLM


def test_llm_config_captures_api_settings_for_later_calls(monkeypatch) -> None:
    monkeypatch.setenv("SPECTER_LLM", "openai/test-model")
    monkeypatch.setenv("LLM_API_KEY", "task-secret")
    monkeypatch.setenv("LLM_API_BASE", "https://llm.example/v1")
    monkeypatch.setenv("SPECTER_LLM_MAX_RETRIES", "7")
    monkeypatch.setenv("SPECTER_REASONING_EFFORT", "medium")

    llm_config = LLMConfig(skills=[])

    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("LLM_API_BASE", raising=False)
    monkeypatch.delenv("SPECTER_LLM_MAX_RETRIES", raising=False)
    monkeypatch.delenv("SPECTER_REASONING_EFFORT", raising=False)

    llm = LLM(llm_config)
    monkeypatch.setattr(llm, "_supports_vision", lambda: False)
    monkeypatch.setattr(llm, "_supports_reasoning", lambda: False)

    completion_args = llm._build_completion_args([{"role": "user", "content": "hello"}])

    assert llm_config.api_key == "task-secret"
    assert llm_config.api_base == "https://llm.example/v1"
    assert llm_config.max_retries == 7
    assert llm._reasoning_effort == "medium"
    assert completion_args["api_key"] == "task-secret"
    assert completion_args["api_base"] == "https://llm.example/v1"


def test_memory_compressor_uses_captured_api_settings(monkeypatch) -> None:
    captured: dict[str, object] = {}

    class FakeMessage:
        content = "summary"

    class FakeChoice:
        message = FakeMessage()

    class FakeResponse:
        def __init__(self) -> None:
            self.choices = [FakeChoice()]

    def fake_call_llm_completion(completion_args: dict):
        captured["completion_args"] = completion_args
        return FakeResponse()

    monkeypatch.setattr(
        "core.ai_gateway.memory_compressor._get_message_tokens",
        lambda _msg, _model: 20_000,
    )
    monkeypatch.setattr(
        "core.ai_gateway.memory_compressor.call_llm_completion",
        fake_call_llm_completion,
    )
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("LLM_API_BASE", raising=False)

    compressor = MemoryCompressor(
        model_name="openai/test-model",
        timeout=30,
        api_key="task-secret",
        api_base="https://llm.example/v1",
    )
    messages = [{"role": "user", "content": f"message {idx}"} for idx in range(20)]

    compressed = compressor.compress_history(messages)

    completion_args = captured["completion_args"]
    assert completion_args["api_key"] == "task-secret"
    assert completion_args["api_base"] == "https://llm.example/v1"
    assert compressed[0]["content"].startswith("<context_summary")
