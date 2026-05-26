from __future__ import annotations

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
