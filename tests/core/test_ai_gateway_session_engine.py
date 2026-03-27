from types import SimpleNamespace

import core.ai_gateway.session_engine as session_engine_module
from core.ai_gateway.config import LLMConfig
from core.ai_gateway.session_engine import LLM


def _build_llm() -> LLM:
    return LLM(LLMConfig(model_name="openai/gpt-5.2", scan_mode="deep"))


def test_generate_parses_native_tool_calls_when_content_empty(monkeypatch) -> None:
    message = SimpleNamespace(
        content="",
        tool_calls=[
            {
                "function": {
                    "name": "wait_for_message",
                    "arguments": '{"timeout_seconds": 12}',
                }
            }
        ],
        function_call=None,
        refusal=None,
    )
    fake_response = SimpleNamespace(
        choices=[SimpleNamespace(message=message)],
        usage=None,
        _specter_completion_mode="non_stream",
    )
    monkeypatch.setattr(session_engine_module, "call_llm_completion", lambda *_: fake_response)
    llm = _build_llm()

    result = llm.generate([{"role": "user", "content": "do it"}])

    assert result.content == ""
    assert result.tool_invocations == [
        {"toolName": "wait_for_message", "args": {"timeout_seconds": 12}}
    ]


def test_generate_uses_refusal_text_when_content_empty(monkeypatch) -> None:
    message = SimpleNamespace(content="", tool_calls=None, function_call=None, refusal="拒绝执行")
    fake_response = SimpleNamespace(
        choices=[SimpleNamespace(message=message)],
        usage=None,
        _specter_completion_mode="non_stream",
    )
    monkeypatch.setattr(session_engine_module, "call_llm_completion", lambda *_: fake_response)
    llm = _build_llm()

    result = llm.generate([{"role": "user", "content": "do it"}])

    assert result.content == "拒绝执行"
    assert result.tool_invocations is None


def test_generate_keeps_xml_tool_parsing_backward_compatible(monkeypatch) -> None:
    message = SimpleNamespace(
        content=(
            "<function=wait_for_message>\n"
            "<parameter=timeout_seconds>5</parameter>\n"
            "</function>"
        ),
        tool_calls=None,
        function_call=None,
        refusal=None,
    )
    fake_response = SimpleNamespace(
        choices=[SimpleNamespace(message=message)],
        usage=None,
        _specter_completion_mode="non_stream",
    )
    monkeypatch.setattr(session_engine_module, "call_llm_completion", lambda *_: fake_response)
    llm = _build_llm()

    result = llm.generate([{"role": "user", "content": "do it"}])

    assert result.tool_invocations == [
        {"toolName": "wait_for_message", "args": {"timeout_seconds": "5"}}
    ]
