from __future__ import annotations

from core.capability_hub.delivery.finding_docs.finding_actions import create_vulnerability_report


_CVSS_XML = """
<attack_vector>N</attack_vector>
<attack_complexity>L</attack_complexity>
<privileges_required>N</privileges_required>
<user_interaction>N</user_interaction>
<scope>U</scope>
<confidentiality>H</confidentiality>
<integrity>H</integrity>
<availability>H</availability>
"""


class _FakeTracer:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def get_existing_vulnerabilities(self) -> list[dict]:
        return []

    def add_vulnerability_report(self, **kwargs):  # noqa: ANN003
        self.calls.append(kwargs)
        return "vuln-0001"


def _base_payload() -> dict[str, str]:
    return {
        "title": "Test Finding",
        "description": "desc",
        "impact": "impact",
        "target": "target",
        "technical_analysis": "analysis",
        "poc_description": "poc",
        "poc_script_code": "print('poc')",
        "remediation_steps": "fix",
        "cvss_breakdown": _CVSS_XML,
    }


def test_http_method_kept_and_uppercased(monkeypatch) -> None:
    tracer = _FakeTracer()
    captured: dict[str, dict] = {}

    monkeypatch.setattr("core.ops_signal.scan_journal.get_global_tracer", lambda: tracer)

    def _fake_check_duplicate(candidate: dict, existing_reports: list[dict]) -> dict:
        captured["candidate"] = candidate
        return {"is_duplicate": False}

    monkeypatch.setattr("core.ai_gateway.dedupe.check_duplicate", _fake_check_duplicate)

    payload = _base_payload()
    payload["endpoint"] = "/api/login"
    payload["method"] = "post"

    result = create_vulnerability_report(**payload)

    assert result["success"] is True
    assert tracer.calls[0]["method"] == "POST"
    assert tracer.calls[0]["endpoint"] == "/api/login"
    assert captured["candidate"]["method"] == "POST"


def test_non_http_method_normalized_to_other_and_endpoint_backfilled(monkeypatch) -> None:
    tracer = _FakeTracer()

    monkeypatch.setattr("core.ops_signal.scan_journal.get_global_tracer", lambda: tracer)
    monkeypatch.setattr(
        "core.ai_gateway.dedupe.check_duplicate",
        lambda candidate, existing_reports: {"is_duplicate": False},
    )

    payload = _base_payload()
    payload["method"] = "TCP (Encapsulation protocol) / CIP service 0x05"

    result = create_vulnerability_report(**payload)

    assert result["success"] is True
    assert tracer.calls[0]["method"] == "OTHER"
    assert tracer.calls[0]["endpoint"].startswith("protocol=")
    assert "TCP (Encapsulation protocol)" in tracer.calls[0]["endpoint"]
    assert len(tracer.calls[0]["method"]) <= 16


def test_non_http_method_does_not_override_existing_endpoint(monkeypatch) -> None:
    tracer = _FakeTracer()

    monkeypatch.setattr("core.ops_signal.scan_journal.get_global_tracer", lambda: tracer)
    monkeypatch.setattr(
        "core.ai_gateway.dedupe.check_duplicate",
        lambda candidate, existing_reports: {"is_duplicate": False},
    )

    payload = _base_payload()
    payload["endpoint"] = "EtherNet/IP Explicit Messaging over TCP/44818"
    payload["method"] = "TCP (Encapsulation protocol) / CIP service 0x05"

    result = create_vulnerability_report(**payload)

    assert result["success"] is True
    assert tracer.calls[0]["method"] == "OTHER"
    assert tracer.calls[0]["endpoint"] == "EtherNet/IP Explicit Messaging over TCP/44818"
    assert len(tracer.calls[0]["method"]) <= 16
