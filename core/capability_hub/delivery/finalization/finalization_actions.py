import re
from typing import Any

from core.capability_hub.capability_registry import register_tool


def _validate_root_agent(agent_state: Any) -> dict[str, Any] | None:
    if agent_state and hasattr(agent_state, "parent_id") and agent_state.parent_id is not None:
        return {
            "success": False,
            "error": "finish_scan_wrong_agent",
            "message": "This tool can only be used by the root/main agent",
            "suggestion": "If you are a subagent, use agent_finish from the agent mesh tool instead",
        }
    return None


def _check_active_agents(agent_state: Any = None) -> dict[str, Any] | None:
    try:
        from core.capability_hub.collab.agent_graph.graph_actions import (
            _agent_graph,
            _running_agents,
        )

        if agent_state and agent_state.agent_id:
            current_agent_id = agent_state.agent_id
        else:
            return None

        active_agents = []
        stopping_agents = []

        seen_agent_ids: set[str] = set()
        for agent_id, node in _agent_graph["nodes"].items():
            if agent_id == current_agent_id:
                continue

            status = node.get("status", "unknown")
            if status == "running":
                seen_agent_ids.add(agent_id)
                active_agents.append(
                    {
                        "id": agent_id,
                        "name": node.get("name", "Unknown"),
                        "task": node.get("task", "Unknown task")[:300],
                        "status": status,
                    }
                )
            elif status == "stopping":
                seen_agent_ids.add(agent_id)
                stopping_agents.append(
                    {
                        "id": agent_id,
                        "name": node.get("name", "Unknown"),
                        "task": node.get("task", "Unknown task")[:300],
                        "status": status,
                    }
                )

        active_agents.extend(
            _collect_live_thread_agents(
                current_agent_id=current_agent_id,
                seen_agent_ids=seen_agent_ids,
                agent_graph=_agent_graph,
                running_agents=_running_agents,
            )
        )

        if active_agents or stopping_agents:
            response: dict[str, Any] = {
                "success": False,
                "error": "agents_still_active",
                "message": "Cannot finish scan: agents are still active",
            }

            if active_agents:
                response["active_agents"] = active_agents

            if stopping_agents:
                response["stopping_agents"] = stopping_agents

            response["suggestions"] = [
                "Use wait_for_message to wait for all agents to complete",
                "Use send_message_to_agent if you need agents to complete immediately",
                "Use view_agent_graph to inspect current agent states",
            ]

            response["total_active"] = len(active_agents) + len(stopping_agents)

            return response

    except ImportError:
        pass
    except Exception:
        import logging

        logging.exception("Error checking active agents")

    return None


def _collect_live_thread_agents(
    *,
    current_agent_id: str,
    seen_agent_ids: set[str],
    agent_graph: dict[str, Any],
    running_agents: dict[str, Any],
) -> list[dict[str, Any]]:
    live_agents: list[dict[str, Any]] = []
    for agent_id, thread in running_agents.items():
        if agent_id == current_agent_id or agent_id in seen_agent_ids:
            continue
        if not thread.is_alive():
            continue

        node = agent_graph["nodes"].get(agent_id, {})
        live_agents.append(
            {
                "id": agent_id,
                "name": node.get("name", "Unknown"),
                "task": node.get("task", "Unknown task")[:300],
                "status": node.get("status", "unknown"),
                "thread_alive": True,
            }
        )
    return live_agents


_FINDING_COUNT_RE_FRAGMENT = (
    r"\d{1,3}|one|two|three|four|five|six|seven|eight|nine|ten|"
    r"一|二|两|三|四|五|六|七|八|九|十"
)
_FINDING_COUNT_PATTERNS = (
    re.compile(
        rf"\b(?P<count>{_FINDING_COUNT_RE_FRAGMENT})\s+"
        r"(?:confirmed\s+)?(?:findings?|vulnerabilit(?:y|ies))\b",
        re.IGNORECASE,
    ),
    re.compile(
        rf"\b(?:found|identified|discovered|reported)\s+"
        rf"(?P<count>{_FINDING_COUNT_RE_FRAGMENT})\s+"
        r"(?:confirmed\s+)?(?:findings?|vulnerabilit(?:y|ies))\b",
        re.IGNORECASE,
    ),
    re.compile(
        rf"(?:共|总计|合计|发现|确认发现|已确认)\s*"
        rf"(?P<count>{_FINDING_COUNT_RE_FRAGMENT})\s*"
        r"(?:个|条)?\s*(?:确认发现|漏洞|问题|风险)"
    ),
)
_NO_FINDING_PATTERNS = (
    re.compile(
        r"\b(?:no|zero|0)\s+(?:confirmed\s+)?"
        r"(?:findings?|vulnerabilit(?:y|ies)|security\s+issues?)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:did\s+not|didn't|do\s+not|don't)\s+find\s+any\s+"
        r"(?:confirmed\s+)?(?:findings?|vulnerabilit(?:y|ies)|security\s+issues?)\b",
        re.IGNORECASE,
    ),
    re.compile(r"(?:未发现|没有发现|无)(?:已确认|确认)?(?:漏洞|问题|风险|发现)"),
    re.compile(r"0\s*(?:个|条)?\s*(?:确认发现|漏洞|问题|风险)"),
)
_CONFIRMED_FINDING_PATTERNS = (
    re.compile(r"\bconfirmed\s+(?:findings?|vulnerabilit(?:y|ies))\b", re.IGNORECASE),
    re.compile(
        r"\b(?:findings?|vulnerabilit(?:y|ies))\s+(?:were\s+)?confirmed\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:vulnerabilit(?:y|ies)|security\s+issues?)\s+"
        r"(?:found|identified|discovered)\b",
        re.IGNORECASE,
    ),
    re.compile(r"(?:确认发现|已确认.{0,16}(?:漏洞|问题|风险)|发现.{0,16}(?:漏洞|问题|风险))"),
)


def _validate_structured_finding_closure(
    *,
    executive_summary: str,
    methodology: str,
    technical_analysis: str,
    recommendations: str,
    structured_finding_count: int,
) -> dict[str, Any] | None:
    combined_text = (
        f"{executive_summary}\n\n"
        f"{methodology}\n\n"
        f"{technical_analysis}\n\n"
        f"{recommendations}"
    )
    claimed_count = _extract_claimed_finding_count(combined_text)
    if claimed_count is not None and claimed_count > structured_finding_count:
        return _build_missing_structured_finding_response(
            structured_finding_count=structured_finding_count,
            claimed_finding_count=claimed_count,
        )
    if structured_finding_count == 0 and _claims_confirmed_findings(combined_text):
        return _build_missing_structured_finding_response(
            structured_finding_count=structured_finding_count,
            claimed_finding_count=None,
        )
    return None


def _claims_confirmed_findings(text: str) -> bool:
    if _declares_no_findings(text):
        return False
    if _extract_claimed_finding_count(text) not in (None, 0):
        return True
    return any(pattern.search(text) for pattern in _CONFIRMED_FINDING_PATTERNS)


def _declares_no_findings(text: str) -> bool:
    return any(pattern.search(text) for pattern in _NO_FINDING_PATTERNS)


def _extract_claimed_finding_count(text: str) -> int | None:
    if _declares_no_findings(text):
        return 0
    for pattern in _FINDING_COUNT_PATTERNS:
        match = pattern.search(text)
        if match is None:
            continue
        count = _parse_finding_count(match.group("count"))
        if count is not None:
            return count
    return None


def _parse_finding_count(raw_value: str) -> int | None:
    normalized = str(raw_value).strip().lower()
    if not normalized:
        return None
    if normalized.isdigit():
        return int(normalized)
    english_numbers = {
        "one": 1,
        "two": 2,
        "three": 3,
        "four": 4,
        "five": 5,
        "six": 6,
        "seven": 7,
        "eight": 8,
        "nine": 9,
        "ten": 10,
    }
    chinese_numbers = {
        "一": 1,
        "二": 2,
        "两": 2,
        "三": 3,
        "四": 4,
        "五": 5,
        "六": 6,
        "七": 7,
        "八": 8,
        "九": 9,
        "十": 10,
    }
    return english_numbers.get(normalized) or chinese_numbers.get(normalized)


def _build_missing_structured_finding_response(
    *,
    structured_finding_count: int,
    claimed_finding_count: int | None,
) -> dict[str, Any]:
    message = (
        "Cannot finish scan: the final report claims confirmed findings, but "
        f"only {structured_finding_count} structured vulnerability report(s) exist. "
        "Before finishing, each confirmed vulnerability must be recorded with "
        "create_vulnerability_report, then finish_scan must be called again. "
        "If there are no confirmed vulnerabilities, revise the final report to say so explicitly."
    )
    response: dict[str, Any] = {
        "success": False,
        "scan_completed": False,
        "error": "missing_vulnerability_reports",
        "message": message,
        "structured_vulnerability_reports": structured_finding_count,
    }
    if claimed_finding_count is not None:
        response["claimed_confirmed_findings"] = claimed_finding_count
    return response


@register_tool(sandbox_execution=False)
def finish_scan(  # noqa: PLR0911
    executive_summary: str,
    methodology: str,
    technical_analysis: str,
    recommendations: str,
    agent_state: Any = None,
) -> dict[str, Any]:
    validation_error = _validate_root_agent(agent_state)
    if validation_error:
        return validation_error

    active_agents_error = _check_active_agents(agent_state)
    if active_agents_error:
        return active_agents_error

    validation_errors = []

    if not executive_summary or not executive_summary.strip():
        validation_errors.append("Executive summary cannot be empty")
    if not methodology or not methodology.strip():
        validation_errors.append("Methodology cannot be empty")
    if not technical_analysis or not technical_analysis.strip():
        validation_errors.append("Technical analysis cannot be empty")
    if not recommendations or not recommendations.strip():
        validation_errors.append("Recommendations cannot be empty")

    if validation_errors:
        return {"success": False, "message": "Validation failed", "errors": validation_errors}

    try:
        from core.ops_signal.scan_journal import get_global_tracer

        tracer = get_global_tracer()
        if tracer:
            closure_error = _validate_structured_finding_closure(
                executive_summary=executive_summary.strip(),
                methodology=methodology.strip(),
                technical_analysis=technical_analysis.strip(),
                recommendations=recommendations.strip(),
                structured_finding_count=len(tracer.vulnerability_reports),
            )
            if closure_error:
                return closure_error

            tracer.update_scan_final_fields(
                executive_summary=executive_summary.strip(),
                methodology=methodology.strip(),
                technical_analysis=technical_analysis.strip(),
                recommendations=recommendations.strip(),
            )

            vulnerability_count = len(tracer.vulnerability_reports)

            return {
                "success": True,
                "scan_completed": True,
                "message": "Scan completed successfully",
                "vulnerabilities_found": vulnerability_count,
            }

        import logging

        logging.warning("Current tracer not available - scan results not stored")

    except (ImportError, AttributeError) as e:
        return {"success": False, "message": f"Failed to complete scan: {e!s}"}
    else:
        return {
            "success": True,
            "scan_completed": True,
            "message": "Scan completed (not persisted)",
            "warning": "Results could not be persisted - tracer unavailable",
        }
