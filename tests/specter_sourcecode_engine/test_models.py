from __future__ import annotations

import hashlib

import pytest

from app.specter_sourcecode_engine.models import (
    ARTIFACT_UPLOAD_REFRESH_PROTOCOL_MQ_REQUEST_REPLY_V1,
    CANONICAL_ENGINE_TYPE,
    NetworkTargetInputSpec,
    SourceArchiveInputSpec,
    TaskCancelMessage,
    TaskControlMessage,
    TaskScanMessage,
    parse_injected_skills,
)


def test_parse_injected_skills_accepts_verified_source_skill() -> None:
    content = "# SQL 注入专项审计\n\n仅检查参数化查询。"
    skills = parse_injected_skills(
        [
            {
                "id": "SK-SQL-001",
                "alias": "cp_sql_audit",
                "name": "SQL 注入专项审计",
                "engine_type": "source",
                "content": content,
                "version": 2,
                "sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
            }
        ],
        expected_engine_type="source",
    )

    assert skills[0].alias == "cp_sql_audit"
    assert skills[0].content == content


def test_parse_injected_skills_rejects_wrong_engine_type() -> None:
    with pytest.raises(ValueError, match="不适用于当前引擎"):
        parse_injected_skills(
            [
                {
                    "id": "SK-PENTEST-001",
                    "alias": "cp_web_auth",
                    "name": "Web 认证审计",
                    "engine_type": "pentest",
                    "content": "认证检查步骤",
                }
            ],
            expected_engine_type="source",
        )


def test_task_scan_message_from_raw() -> None:
    message = TaskScanMessage.from_raw(
        {
            "message_id": "msg-1",
            "task_id": "task-1",
            "session_id": "session-1",
            "execution_id": "exec-1",
            "engine_type": CANONICAL_ENGINE_TYPE,
            "input": {
                "download_url": "https://example.com/source.zip",
                "sha256": "abc",
                "size": 123,
            },
            "callback": {
                "exchange": "engine.event.exchange",
                "routing_key": "event.specter_sourcecode_agent_engine",
            },
            "artifacts": [
                {
                    "artifact_type": "report",
                    "bucket": "reports",
                    "object_key": "report.md",
                    "content_type": "text/markdown",
                    "upload_url": "https://example.com/upload",
                    "upload_url_expires_in": 86400,
                    "upload_url_refresh": {
                        "protocol": "mq_request_reply.v1",
                        "refresh_token": "refresh-token-1",
                        "request": {
                            "event_type": "artifact.upload_url.refresh.request",
                            "exchange": "engine.request.exchange",
                            "routing_key": "artifact.upload_url.refresh.request",
                            "timeout_sec": 120,
                        },
                        "reply": {
                            "success_event_type": "artifact.upload_url.refresh.succeeded",
                            "failure_event_type": "artifact.upload_url.refresh.failed",
                            "exchange": "engine.task.exchange",
                            "routing_key": "artifact.upload_url.refresh.reply.specter_sourcecode_agent_engine",
                        },
                    },
                }
            ],
            "engine_config": {
                "scan_mode": "deep",
            },
        }
    )

    assert message.execution_id == "exec-1"
    assert (
        message.callback.routing_key_for("progress")
        == "event.specter_sourcecode_agent_engine.progress"
    )
    assert message.artifacts[0].artifact_type == "report"
    assert message.artifacts[0].upload_url_expires_in == 86400
    assert message.artifacts[0].upload_url_refresh is not None
    assert (
        message.artifacts[0].upload_url_refresh.protocol
        == ARTIFACT_UPLOAD_REFRESH_PROTOCOL_MQ_REQUEST_REPLY_V1
    )
    assert (
        message.artifacts[0].upload_url_refresh.refresh_token
        == "refresh-token-1"
    )
    assert message.artifacts[0].upload_url_refresh.request is not None
    assert (
        message.artifacts[0].upload_url_refresh.request.routing_key
        == "artifact.upload_url.refresh.request"
    )
    assert message.artifacts[0].upload_url_refresh.reply is not None
    assert (
        message.artifacts[0].upload_url_refresh.reply.routing_key
        == "artifact.upload_url.refresh.reply.specter_sourcecode_agent_engine"
    )
    assert isinstance(message.input_spec, SourceArchiveInputSpec)


def test_task_scan_message_parses_network_targets_without_download_url() -> None:
    message = TaskScanMessage.from_raw(
        {
            "message_id": "msg-network-1",
            "task_id": "task-1",
            "session_id": "session-1",
            "execution_id": "exec-network-1",
            "engine_type": CANONICAL_ENGINE_TYPE,
            "input": {
                "kind": "network_targets",
                "targets": [
                    {"type": "web_application", "target_url": "a.example.com"},
                    {"type": "ip_address", "target_ip": "192.168.1.10"},
                ],
            },
            "engine_config": {"scan_mode": "web"},
            "callback": {
                "exchange": "engine.event.exchange",
                "routing_key": "event.specter_sourcecode_agent_engine",
            },
        }
    )

    assert isinstance(message.input_spec, NetworkTargetInputSpec)
    assert message.input_spec.targets == [
        {"type": "web_application", "target_url": "https://a.example.com"},
        {"type": "ip_address", "target_ip": "192.168.1.10"},
    ]


def test_task_scan_message_parses_network_targets_from_task_payload() -> None:
    message = TaskScanMessage.from_raw(
        {
            "message_id": "msg-network-2",
            "task_id": "task-1",
            "session_id": "session-1",
            "execution_id": "exec-network-2",
            "engine_type": CANONICAL_ENGINE_TYPE,
            "task": {
                "targets": [{"type": "ip_address", "target_ip": "192.168.1.10"}],
            },
            "engine_config": {"scan_mode": "web"},
            "callback": {
                "exchange": "engine.event.exchange",
                "routing_key": "event.specter_sourcecode_agent_engine",
            },
        }
    )

    assert isinstance(message.input_spec, NetworkTargetInputSpec)
    assert message.input_spec.targets == [
        {"type": "ip_address", "target_ip": "192.168.1.10"},
    ]


def test_task_scan_message_requires_execution_id() -> None:
    with pytest.raises(ValueError, match="execution_id"):
        TaskScanMessage.from_raw(
            {
                "message_id": "msg-1",
                "task_id": "task-1",
                "session_id": "session-1",
                "engine_type": CANONICAL_ENGINE_TYPE,
                "input": {"download_url": "https://example.com/source.zip"},
                "callback": {
                    "exchange": "engine.event.exchange",
                    "routing_key": "event.specter_sourcecode_agent_engine",
                },
            }
        )


def test_task_scan_message_requires_message_id() -> None:
    with pytest.raises(ValueError, match="message_id"):
        TaskScanMessage.from_raw(
            {
                "task_id": "task-1",
                "session_id": "session-1",
                "execution_id": "exec-1",
                "engine_type": CANONICAL_ENGINE_TYPE,
                "input": {"download_url": "https://example.com/source.zip"},
                "callback": {
                    "exchange": "engine.event.exchange",
                    "routing_key": "event.specter_sourcecode_agent_engine",
                },
            }
        )


def test_task_scan_message_requires_canonical_engine_type() -> None:
    with pytest.raises(ValueError, match=CANONICAL_ENGINE_TYPE):
        TaskScanMessage.from_raw(
            {
                "message_id": "msg-1",
                "task_id": "task-1",
                "session_id": "session-1",
                "execution_id": "exec-1",
                "engine_type": "specter_sourcecode",
                "input": {"download_url": "https://example.com/source.zip"},
                "callback": {
                    "exchange": "engine.event.exchange",
                    "routing_key": "event.specter_sourcecode_agent_engine",
                },
            }
        )


def test_task_scan_message_requires_callback_routing_key() -> None:
    with pytest.raises(ValueError, match="callback.routing_key"):
        TaskScanMessage.from_raw(
            {
                "message_id": "msg-1",
                "task_id": "task-1",
                "session_id": "session-1",
                "execution_id": "exec-1",
                "engine_type": CANONICAL_ENGINE_TYPE,
                "input": {"download_url": "https://example.com/source.zip"},
                "callback": {
                    "exchange": "engine.event.exchange",
                },
            }
        )


def test_task_cancel_message_requires_cancel_command() -> None:
    with pytest.raises(ValueError, match="cancel"):
        TaskCancelMessage.from_raw(
            {
                "message_id": "msg-1",
                "task_id": "task-1",
                "session_id": "session-1",
                "execution_id": "exec-1",
                "engine_type": CANONICAL_ENGINE_TYPE,
                "command": "stop",
            }
        )


def test_task_cancel_message_requires_canonical_engine_type() -> None:
    with pytest.raises(ValueError, match=CANONICAL_ENGINE_TYPE):
        TaskCancelMessage.from_raw(
            {
                "message_id": "msg-1",
                "task_id": "task-1",
                "session_id": "session-1",
                "execution_id": "exec-1",
                "engine_type": "specter_sourcecode",
                "command": "cancel",
            }
        )


def test_task_control_message_from_raw_user_message() -> None:
    message = TaskControlMessage.from_raw(
        {
            "message_id": "msg-1",
            "command": "user_message",
            "task_id": "task-1",
            "session_id": "session-1",
            "execution_id": "exec-1",
            "engine_type": CANONICAL_ENGINE_TYPE,
            "target_agent_id": "agent-root",
            "content": "请解释这个漏洞",
            "created_at": "2026-05-26T10:00:00Z",
        }
    )

    assert message.command == "user_message"
    assert message.target_agent_id == "agent-root"
    assert message.content == "请解释这个漏洞"


def test_task_control_message_from_raw_user_message_allows_null_target_agent_id() -> None:
    message = TaskControlMessage.from_raw(
        {
            "message_id": "msg-1",
            "command": "user_message",
            "task_id": "task-1",
            "session_id": "session-1",
            "execution_id": "exec-1",
            "engine_type": CANONICAL_ENGINE_TYPE,
            "target_agent_id": None,
            "content": "你是谁",
            "created_at": "2026-05-26T10:00:00Z",
        }
    )

    assert message.command == "user_message"
    assert message.target_agent_id is None
    assert message.content == "你是谁"


def test_task_control_message_from_raw_end_interaction() -> None:
    message = TaskControlMessage.from_raw(
        {
            "message_id": "msg-2",
            "command": "end_interaction",
            "task_id": "task-1",
            "session_id": "session-1",
            "execution_id": "exec-1",
            "engine_type": CANONICAL_ENGINE_TYPE,
            "created_at": "2026-05-26T10:30:00Z",
        }
    )

    assert message.command == "end_interaction"
    assert message.target_agent_id is None
    assert message.content is None


def test_task_control_message_requires_content_for_user_message() -> None:
    with pytest.raises(ValueError, match="content"):
        TaskControlMessage.from_raw(
            {
                "message_id": "msg-1",
                "command": "user_message",
                "task_id": "task-1",
                "session_id": "session-1",
                "execution_id": "exec-1",
                "engine_type": CANONICAL_ENGINE_TYPE,
                "created_at": "2026-05-26T10:00:00Z",
            }
        )
