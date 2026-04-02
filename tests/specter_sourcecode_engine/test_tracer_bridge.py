from __future__ import annotations

from typing import Any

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


def _build_task_message(*, engine_config: dict[str, Any] | None = None) -> TaskScanMessage:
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
            "engine_config": engine_config or {},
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


def test_critical_events_are_not_rate_limited() -> None:
    publisher = RecordingPublisher()
    fixed_clock = lambda: 0.0  # noqa: E731
    emitter = TaskEventEmitter(
        task_message=_build_task_message(engine_config={"event_policy": {"max_events_per_second": 1}}),
        publisher=publisher,
        monotonic_clock=fixed_clock,
    )
    tracer = ControlPlaneTracer(run_name="exec-1", emitter=emitter)

    tracer.log_agent_creation(
        agent_id="agent-root",
        name="Root Agent",
        task="collect context",
        parent_id=None,
    )
    tool_execution_id = tracer.log_tool_execution_start(
        agent_id="agent-root",
        tool_name="terminal_execute",
        args={"command": "echo hi"},
    )
    tracer.update_tool_execution(execution_id=tool_execution_id, status="success", result={"stdout": "ok"})

    event_types = [item["payload"]["event_type"] for item in publisher.published]
    assert "agent_created" in event_types
    assert "tool_called" in event_types
    assert "tool_result" in event_types


def test_agent_created_event_contains_normalized_skills() -> None:
    publisher = RecordingPublisher()
    emitter = TaskEventEmitter(task_message=_build_task_message(), publisher=publisher)
    tracer = ControlPlaneTracer(run_name="exec-1", emitter=emitter)

    tracer.log_agent_creation(
        agent_id="agent-child",
        name="Auth Logic Agent",
        task="audit auth logic",
        parent_id="agent-root",
        skills=["owasp_router", " owasp_a01 ", "owasp_router", ""],
    )

    payloads = [item["payload"] for item in publisher.published]
    agent_created_events = [item for item in payloads if item["event_type"] == "agent_created"]

    assert len(agent_created_events) == 1
    assert agent_created_events[0]["payload"]["skills"] == ["owasp_router", "owasp_a01"]
    assert tracer.agents["agent-child"]["skills"] == ["owasp_router", "owasp_a01"]


def test_progress_events_are_sampled_and_flushed_before_next_event() -> None:
    publisher = RecordingPublisher()
    current_time = [0.0]

    def fake_clock() -> float:
        return current_time[0]

    emitter = TaskEventEmitter(
        task_message=_build_task_message(engine_config={"event_policy": {"max_events_per_second": 1}}),
        publisher=publisher,
        monotonic_clock=fake_clock,
    )

    emitter.publish(event_type="progress", payload={"stage": "building_rag", "message": "p1", "progress": 10})
    current_time[0] = 0.1
    emitter.publish(event_type="progress", payload={"stage": "building_rag", "message": "p2", "progress": 11})
    assert len(publisher.published) == 1

    current_time[0] = 0.4
    emitter.publish(event_type="tool_called", payload={"tool_name": "rag_query"})

    event_types = [item["payload"]["event_type"] for item in publisher.published]
    assert event_types == ["progress", "progress", "tool_called"]
    second_progress_payload = publisher.published[1]["payload"]["payload"]
    assert second_progress_payload["message"] == "p2"
    assert second_progress_payload["progress"] == 11


def test_tool_result_json_is_trimmed_for_large_payload() -> None:
    publisher = RecordingPublisher()
    emitter = TaskEventEmitter(task_message=_build_task_message(), publisher=publisher)
    tracer = ControlPlaneTracer(run_name="exec-1", emitter=emitter)

    tool_execution_id = tracer.log_tool_execution_start(
        agent_id="agent-root",
        tool_name="terminal_execute",
        args={"command": "cat large.log"},
    )
    tracer.update_tool_execution(
        execution_id=tool_execution_id,
        status="success",
        result={"stdout": "x" * 5000},
    )

    payloads = [item["payload"] for item in publisher.published]
    tool_result_events = [item for item in payloads if item["event_type"] == "tool_result"]
    assert len(tool_result_events) == 1
    result_json = tool_result_events[0]["payload"]["result_json"]
    assert isinstance(result_json, dict)
    stdout = str(result_json.get("stdout", ""))
    assert len(stdout) < 5000
    assert "[truncated " in stdout


def test_control_plane_tracer_emits_agent_thinking_event() -> None:
    publisher = RecordingPublisher()
    emitter = TaskEventEmitter(task_message=_build_task_message(), publisher=publisher)
    tracer = ControlPlaneTracer(run_name="exec-1", emitter=emitter)

    tracer.emit_agent_thinking(
        agent_id="agent-root",
        thought_id="th-1",
        mode="replace",
        phase="decide",
        text="准备调用代码检索工具。",
        next_tools=["search_files", "read_file"],
        visibility="brief",
    )

    payloads = [item["payload"] for item in publisher.published]
    thinking_events = [item for item in payloads if item["event_type"] == "agent_thinking"]
    assert len(thinking_events) == 1
    thinking_payload = thinking_events[0]["payload"]
    assert thinking_payload["agent_id"] == "agent-root"
    assert thinking_payload["mode"] == "replace"
    assert thinking_payload["phase"] == "decide"
    assert thinking_payload["next_tools"] == ["search_files", "read_file"]
    assert thinking_payload["visibility"] == "brief"
    assert isinstance(thinking_payload["ts"], int)
