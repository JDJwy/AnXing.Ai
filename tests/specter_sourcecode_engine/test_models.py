from __future__ import annotations

import pytest

from app.specter_sourcecode_engine.models import TaskCancelMessage, TaskScanMessage


def test_task_scan_message_from_raw() -> None:
    message = TaskScanMessage.from_raw(
        {
            "message_id": "msg-1",
            "task_id": "task-1",
            "session_id": "session-1",
            "execution_id": "exec-1",
            "engine_type": "specter_sourcecode",
            "input": {
                "download_url": "https://example.com/source.zip",
                "sha256": "abc",
                "size": 123,
            },
            "callback": {
                "exchange": "engine.event.exchange",
                "routing_key": "event.sourcecode",
            },
            "artifacts": [
                {
                    "artifact_type": "report",
                    "bucket": "reports",
                    "object_key": "report.md",
                    "content_type": "text/markdown",
                    "upload_url": "https://example.com/upload",
                }
            ],
            "engine_config": {
                "scan_mode": "deep",
            },
        }
    )

    assert message.execution_id == "exec-1"
    assert message.callback.routing_key_for("progress") == "event.sourcecode.progress"
    assert message.artifacts[0].artifact_type == "report"


def test_task_scan_message_requires_execution_id() -> None:
    with pytest.raises(ValueError, match="execution_id"):
        TaskScanMessage.from_raw(
            {
                "input": {"download_url": "https://example.com/source.zip"},
                "callback": {"exchange": "engine.event.exchange"},
            }
        )


def test_task_cancel_message_requires_cancel_command() -> None:
    with pytest.raises(ValueError, match="cancel"):
        TaskCancelMessage.from_raw(
            {
                "execution_id": "exec-1",
                "command": "stop",
            }
        )
