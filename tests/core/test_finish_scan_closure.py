from __future__ import annotations

from types import SimpleNamespace

from core.capability_hub.delivery.finalization.finalization_actions import finish_scan
from core.ops_signal import scan_journal
from core.ops_signal.scan_journal import Tracer


def _set_tracer(monkeypatch, tracer: Tracer) -> None:
    monkeypatch.setattr(scan_journal, "_global_tracer", tracer)


def test_finish_scan_rejects_confirmed_findings_without_structured_reports(
    monkeypatch,
    tmp_path,
) -> None:
    monkeypatch.chdir(tmp_path)
    tracer = Tracer("exec-1")
    _set_tracer(monkeypatch, tracer)

    result = finish_scan(
        executive_summary="The scan identified 2 confirmed findings in the source code.",
        methodology="Static code review and focused validation.",
        technical_analysis="Confirmed findings include auth bypass and stored XSS.",
        recommendations="Fix the affected handlers.",
    )

    assert result["success"] is False
    assert result["scan_completed"] is False
    assert result["error"] == "missing_vulnerability_reports"
    assert result["claimed_confirmed_findings"] == 2
    assert result["structured_vulnerability_reports"] == 0
    assert tracer.scan_results is None
    assert not (tmp_path / "reports" / "exec-1" / "penetration_test_report.md").exists()


def test_finish_scan_allows_explicit_no_findings_without_structured_reports(
    monkeypatch,
    tmp_path,
) -> None:
    monkeypatch.chdir(tmp_path)
    tracer = Tracer("exec-1")
    _set_tracer(monkeypatch, tracer)

    result = finish_scan(
        executive_summary="No confirmed findings were identified in this scan.",
        methodology="Static code review and focused validation.",
        technical_analysis="Reviewed authentication and input handling paths.",
        recommendations="Continue routine hardening.",
    )

    assert result["success"] is True
    assert result["scan_completed"] is True
    assert result["vulnerabilities_found"] == 0
    assert (tmp_path / "reports" / "exec-1" / "penetration_test_report.md").exists()


def test_finish_scan_rejects_alive_subagent_thread_even_if_node_is_completed() -> None:
    from core.capability_hub.collab.agent_graph import graph_actions

    class AliveThread:
        def is_alive(self) -> bool:
            return True

    graph_actions._agent_graph["nodes"].clear()
    graph_actions._agent_graph["edges"].clear()
    graph_actions._running_agents.clear()

    try:
        graph_actions._agent_graph["nodes"]["root"] = {
            "id": "root",
            "name": "Root Agent",
            "task": "root task",
            "status": "running",
            "parent_id": None,
        }
        graph_actions._agent_graph["nodes"]["child"] = {
            "id": "child",
            "name": "Child Agent",
            "task": "child task",
            "status": "completed",
            "parent_id": "root",
        }
        graph_actions._running_agents["child"] = AliveThread()

        result = finish_scan(
            executive_summary="No confirmed findings were identified in this scan.",
            methodology="Static code review and focused validation.",
            technical_analysis="Reviewed authentication and input handling paths.",
            recommendations="Continue routine hardening.",
            agent_state=SimpleNamespace(agent_id="root", parent_id=None),
        )

        assert result["success"] is False
        assert result["error"] == "agents_still_active"
        assert result["total_active"] == 1
        assert result["active_agents"][0]["id"] == "child"
        assert result["active_agents"][0]["thread_alive"] is True
    finally:
        graph_actions._agent_graph["nodes"].clear()
        graph_actions._agent_graph["edges"].clear()
        graph_actions._running_agents.clear()
