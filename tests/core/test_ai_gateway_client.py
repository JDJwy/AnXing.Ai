from types import SimpleNamespace

import pytest

import core.ai_gateway.client as client_module
from core.ai_gateway.client import (
    LLMPreflightFailedError,
    MODE_STREAM,
    _stream_completion,
    run_llm_preflight_check,
)


def test_stream_completion_collects_function_call_from_output_item(monkeypatch) -> None:
    chunks = [
        {
            "type": "response.output_item.done",
            "item": {
                "id": "fc_1",
                "type": "function_call",
                "name": "wait_for_message",
                "arguments": '{"timeout_seconds": 8}',
            },
        }
    ]

    monkeypatch.setattr(client_module.litellm, "completion", lambda **_: chunks)

    response = _stream_completion({"model": "openai/gpt-5.2", "messages": []})

    assert response.mode == MODE_STREAM
    assert response.tool_calls == [{"toolName": "wait_for_message", "args": {"timeout_seconds": 8}}]
    assert response.choices[0].message.tool_calls == response.tool_calls


def test_stream_completion_collects_incremental_function_arguments(monkeypatch) -> None:
    chunks = [
        {
            "type": "response.output_item.added",
            "item": {
                "id": "fc_2",
                "type": "function_call",
                "name": "terminal_execute",
                "arguments": "",
            },
        },
        {"type": "response.function_call_arguments.delta", "item_id": "fc_2", "delta": '{"command":"ls'},
        {"type": "response.function_call_arguments.delta", "item_id": "fc_2", "delta": ' -la"}'},
    ]
    monkeypatch.setattr(client_module.litellm, "completion", lambda **_: chunks)

    response = _stream_completion({"model": "openai/gpt-5.2", "messages": []})

    assert response.tool_calls == [{"toolName": "terminal_execute", "args": {"command": "ls -la"}}]


def test_run_llm_preflight_check_accepts_tool_call_only_response(monkeypatch) -> None:
    empty_message = SimpleNamespace(content="", tool_calls=None, function_call=None)
    empty_response = SimpleNamespace(choices=[SimpleNamespace(message=empty_message)])

    tool_message = SimpleNamespace(
        content="",
        tool_calls=[{"function": {"name": "wait_for_message", "arguments": '{"timeout_seconds": 3}'}}],
        function_call=None,
    )
    tool_response = SimpleNamespace(choices=[SimpleNamespace(message=tool_message)])

    call_modes: list[str] = []

    def fake_call_llm_completion(completion_kwargs, *, mode=None):
        del completion_kwargs
        call_modes.append(mode or "")
        if mode == "non_stream":
            return empty_response
        return tool_response

    monkeypatch.setattr(client_module, "call_llm_completion", fake_call_llm_completion)

    selected_mode = run_llm_preflight_check(
        model_name="openai/gpt-5.2",
        timeout_sec=30,
        api_key="k",
        api_base="https://example.com/v1",
    )

    assert selected_mode == "stream"
    assert call_modes == ["non_stream", "stream"]


def test_run_llm_preflight_check_raises_when_all_modes_empty(monkeypatch) -> None:
    empty_message = SimpleNamespace(content="", tool_calls=None, function_call=None)
    empty_response = SimpleNamespace(choices=[SimpleNamespace(message=empty_message)])
    monkeypatch.setattr(client_module, "call_llm_completion", lambda *_, **__: empty_response)

    with pytest.raises(LLMPreflightFailedError):
        run_llm_preflight_check(
            model_name="openai/gpt-5.2",
            timeout_sec=30,
            api_key="k",
            api_base="https://example.com/v1",
        )
