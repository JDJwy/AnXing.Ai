from __future__ import annotations

import pytest

from app.specter_sourcecode_engine.models import (
    ARTIFACT_UPLOAD_REFRESH_PROTOCOL_MQ_REQUEST_REPLY_V1,
    CANONICAL_ENGINE_TYPE,
    TaskCancelMessage,
    TaskScanMessage,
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
