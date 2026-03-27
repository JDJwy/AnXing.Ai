from types import SimpleNamespace

from core.ai_gateway.utils import (
    extract_native_refusal_text,
    merge_tool_invocations,
    parse_native_tool_invocations,
    parse_tool_arguments,
)


def test_parse_native_tool_invocations_supports_tool_calls_and_function_call() -> None:
    message = SimpleNamespace(
        tool_calls=[
            {
                "function": {
                    "name": "terminal_execute",
                    "arguments": '{"command":"ls -la"}',
                }
            }
        ],
        function_call={
            "name": "wait_for_message",
            "arguments": '{"timeout_seconds": 10}',
        },
    )

    invocations = parse_native_tool_invocations(message)

    assert invocations == [
        {"toolName": "terminal_execute", "args": {"command": "ls -la"}},
        {"toolName": "wait_for_message", "args": {"timeout_seconds": 10}},
    ]


def test_extract_native_refusal_text_supports_string_and_array() -> None:
    assert extract_native_refusal_text(SimpleNamespace(refusal="拒绝回答")) == "拒绝回答"
    refusal = [
        {"type": "refusal", "text": "第一段"},
        {"type": "refusal", "text": "第二段"},
    ]
    assert extract_native_refusal_text(SimpleNamespace(refusal=refusal)) == "第一段\n第二段"


def test_merge_tool_invocations_deduplicates_entries() -> None:
    native = [{"toolName": "wait_for_message", "args": {"timeout_seconds": 10}}]
    xml = [
        {"toolName": "wait_for_message", "args": {"timeout_seconds": 10}},
        {"toolName": "agent_finish", "args": {"summary": "done"}},
    ]

    merged = merge_tool_invocations(native, xml)

    assert merged == [
        {"toolName": "wait_for_message", "args": {"timeout_seconds": 10}},
        {"toolName": "agent_finish", "args": {"summary": "done"}},
    ]


def test_parse_tool_arguments_handles_invalid_json() -> None:
    assert parse_tool_arguments('{"k":"v"}') == {"k": "v"}
    assert parse_tool_arguments("not json") == {"_raw_arguments": "not json"}
