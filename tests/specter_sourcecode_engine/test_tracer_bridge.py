from __future__ import annotations

from app.specter_sourcecode_engine.models import CANONICAL_ENGINE_TYPE, TaskScanMessage
from app.specter_sourcecode_engine.tracer_bridge import ControlPlaneTracer, TaskEventEmitter


class RecordingPublisher:
    def __init__(self) -> None:
        self.published: list[dict] = []

    def publish(self, *, exchange: str, routing_key: str, payload: dict) -> None:
        self.published.append(
            {
                "exchange": exchange,
                "routing_key": routing_key,
                "payload": payload,
            }
        )


def _build_task_message() -> TaskScanMessage:
    return TaskScanMessage.from_raw(
        {
            "message_id": "msg-1",
            "task_id": "task-1",
            "session_id": "session-1",
            "execution_id": "exec-1",
            "engine_type": CANONICAL_ENGINE_TYPE,
            "input": {"download_url": "https://example.com/source.zip"},
            "callback": {
                "exchange": "engine.event.exchange",
                "routing_key": "event.specter_sourcecode_agent_engine",
            },
            "engine_config": {},
        }
    )


def test_control_plane_tracer_emits_progress_and_findings() -> None:
    publisher = RecordingPublisher()
    emitter = TaskEventEmitter(task_message=_build_task_message(), publisher=publisher)
    tracer = ControlPlaneTracer(run_name="exec-1", emitter=emitter)

    tracer.notify_stage("building_rag", {"message": "开始构建"})
    tracer.notify_stage("building_rag", {"message": "不会重复发送"})
    tracer.add_vulnerability_report(
        title="SQL Injection",
        severity="high",
        description="漏洞描述",
        target="auth service",
        poc_description="PoC",
        cwe="CWE-89",
        code_locations=[
            {
                "file": "app.py",
                "start_line": 12,
                "snippet": "cursor.execute(query)",
            }
        ],
    )

    payloads = [item["payload"] for item in publisher.published]
    progress_events = [item for item in payloads if item["event_type"] == "progress"]
    finding_events = [item for item in payloads if item["event_type"] == "finding_detected"]

    assert len(progress_events) == 1
    assert progress_events[0]["payload"]["progress"] == 20
    assert len(finding_events) == 1
    assert finding_events[0]["payload"]["code_location"] == "app.py:12"
    assert finding_events[0]["payload"]["references"] == ["CWE-89"]


def test_control_plane_tracer_omits_missing_poc_payload() -> None:
    publisher = RecordingPublisher()
    emitter = TaskEventEmitter(task_message=_build_task_message(), publisher=publisher)
    tracer = ControlPlaneTracer(run_name="exec-1", emitter=emitter)

    tracer.add_vulnerability_report(
        title="Missing PoC",
        severity="medium",
        description="没有提供 PoC 内容",
        poc_description=None,
        poc_script_code=None,
    )

    payloads = [item["payload"] for item in publisher.published]
    finding_events = [item for item in payloads if item["event_type"] == "finding_detected"]

    assert len(finding_events) == 1
    assert finding_events[0]["payload"]["poc"] is None


def test_control_plane_tracer_clamps_finding_method_length() -> None:
    publisher = RecordingPublisher()
    emitter = TaskEventEmitter(task_message=_build_task_message(), publisher=publisher)
    tracer = ControlPlaneTracer(run_name="exec-1", emitter=emitter)

    raw_method = "TCP (Encapsulation protocol) / CIP service 0x05"
    tracer.add_vulnerability_report(
        title="Protocol Method Overflow",
        severity="high",
        description="协议方法过长",
        method=raw_method,
    )

    payloads = [item["payload"] for item in publisher.published]
    finding_events = [item for item in payloads if item["event_type"] == "finding_detected"]

    assert len(finding_events) == 1
    method = finding_events[0]["payload"]["method"]
    assert method == raw_method.strip()[:16]
    assert len(method) <= 16
