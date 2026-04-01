from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from core.rag import ensure_scan_rag_health, get_rag_summary, get_retriever_for_scan
from core.ops_signal.scan_journal import get_global_tracer
from core.capability_hub.capability_registry import register_tool


def _current_scan_id() -> str | None:
    tracer = get_global_tracer()
    if tracer is None or not getattr(tracer, "scan_config", None):
        return None
    return tracer.scan_config.get("scan_id")


def _format_results(results: list[dict[str, Any]], title: str) -> dict[str, Any]:
    return {"message": title, "results": results, "count": len(results)}


def _intent_from_text(query: str | None) -> str:
    text = (query or "").lower()
    if not text:
        return "general"
    keywords = {
        "sqli": {"sql", "injection", "query", "database"},
        "ssrf": {"ssrf", "url", "fetch", "request", "http"},
        "auth": {"auth", "authorize", "permission", "jwt", "token"},
        "file_upload": {"upload", "multipart", "file", "path traversal"},
        "deserialization": {"deserialize", "pickle", "yaml", "objectinputstream"},
    }
    for intent, tokens in keywords.items():
        if any(token in text for token in tokens):
            return intent
    return "general"


def _collect_diagnostics(
    retriever: Any,
    results: Iterable[Any],
) -> dict[str, Any]:
    if hasattr(retriever, "summarize_results"):
        try:
            return retriever.summarize_results(list(results))
        except Exception:  # noqa: BLE001
            return {"graph_expansion_used": False, "evidence_paths": []}
    return {"graph_expansion_used": False, "evidence_paths": []}


async def _get_retriever_or_error() -> tuple[Any | None, dict[str, Any] | None, dict[str, Any] | None]:
    scan_id = _current_scan_id()
    if not scan_id:
        return None, {"error": "RAG is unavailable because no active scan_id was found."}, None
    summary = get_rag_summary(scan_id) or {}
    rag_status = (summary.get("rag_health_status") or "").lower()
    rag_disabled_reason = summary.get("rag_disabled_reason")
    if rag_status == "disabled":
        if rag_disabled_reason in {
            "embedding_unavailable",
            "embedding_auth_failed",
            "embedding_network_error",
            "embedding_rate_limited",
        }:
            disabled_error = (
                "RAG is disabled for this scan because embedding provider is unavailable "
                f"(reason={rag_disabled_reason}). "
                "Use read_file/grep/terminal workflows."
            )
        elif rag_disabled_reason == "build_cooldown_active":
            disabled_error = (
                "RAG build is cooling down after consecutive failures. "
                "Use read_file/grep/terminal workflows."
            )
        else:
            disabled_error = (
                "RAG is disabled for this scan because vector-quality and retrieval-smoke "
                "checks failed. Use read_file/grep/terminal workflows."
            )
        return (
            None,
            {"error": disabled_error},
            summary,
        )
    retriever = get_retriever_for_scan(scan_id)
    if retriever is None:
        return (
            None,
            {
                "error": (
                    "RAG knowledge base is not ready for this scan. "
                    "It is only available for white-box code targets."
                )
            },
            summary,
        )
    if rag_status == "pending_smoke":
        updated = await ensure_scan_rag_health(scan_id)
        if updated:
            summary = updated
            rag_status = (summary.get("rag_health_status") or "").lower()
        if rag_status == "disabled":
            return (
                None,
                {
                    "error": (
                        "RAG is disabled for this scan after smoke-test validation. "
                        "Use read_file/grep/terminal workflows."
                    )
                },
                summary,
            )
    return retriever, None, summary


@register_tool(sandbox_execution=False)
async def rag_health_check(
    agent_state: Any,
) -> dict[str, Any]:
    _ = agent_state
    scan_id = _current_scan_id()
    if not scan_id:
        return {"error": "RAG health check unavailable: no active scan_id."}
    summary = get_rag_summary(scan_id) or {}
    health = summary.get("rag_health") or {}
    if not health:
        return {"error": "RAG health check unavailable: no health metrics found."}
    rag_status = summary.get("rag_health_status")
    if rag_status == "pending_smoke":
        message = (
            "RAG health check completed. Stage A passed (vector checks); "
            "Stage B smoke test has not run yet and will trigger on first rag_query."
        )
    else:
        message = "RAG health check completed."
    return {
        "message": message,
        "rag_health_status": rag_status,
        "rag_policy": summary.get("rag_policy"),
        "rag_force_usage": summary.get("rag_force_usage"),
        "rag_build_outcome": summary.get("rag_build_outcome"),
        "rag_backend": summary.get("rag_backend"),
        "rag_disabled_reason": summary.get("rag_disabled_reason"),
        "rag_smoke_note": (
            "StageA passed; StageB pending and will run on first rag_query."
            if rag_status == "pending_smoke"
            else None
        ),
        "rag_health": health,
    }


@register_tool(sandbox_execution=False)
async def rag_query(
    agent_state: Any,
    query: str,
    top_k: int = 10,
    file_path: str | None = None,
    language: str | None = None,
) -> dict[str, Any]:
    retriever, error, summary = await _get_retriever_or_error()
    if error:
        return error
    results = await retriever.retrieve(
        query=query,
        top_k=top_k,
        filter_file_path=file_path,
        filter_language=language,
    )
    payload = _format_results(
        [result.to_dict() for result in results],
        "Semantic code search completed.",
    )
    diagnostics = _collect_diagnostics(retriever, results)
    payload["graph_expansion_used"] = diagnostics.get("graph_expansion_used", False)
    payload["evidence_paths"] = diagnostics.get("evidence_paths", [])
    payload["intent"] = _intent_from_text(query)
    if (summary or {}).get("rag_health_status") == "degraded":
        payload["warning"] = (
            "RAG health is degraded. Cross-check with read_file/grep and stop using RAG "
            "if direct tools are consistently better."
        )
    return payload


@register_tool(sandbox_execution=False)
async def security_search(
    agent_state: Any,
    vulnerability_type: str,
    top_k: int = 20,
) -> dict[str, Any]:
    retriever, error, summary = await _get_retriever_or_error()
    if error:
        return error
    results = await retriever.retrieve_security_related(
        vulnerability_type=vulnerability_type,
        top_k=top_k,
    )
    payload = _format_results(
        [result.to_dict() for result in results],
        f"Security-focused code search completed for {vulnerability_type}.",
    )
    diagnostics = _collect_diagnostics(retriever, results)
    payload["graph_expansion_used"] = diagnostics.get("graph_expansion_used", False)
    payload["evidence_paths"] = diagnostics.get("evidence_paths", [])
    payload["intent"] = _intent_from_text(vulnerability_type)
    if (summary or {}).get("rag_health_status") == "degraded":
        payload["warning"] = "RAG degraded: verify key findings via direct file reads."
    return payload


@register_tool(sandbox_execution=False)
async def function_context(
    agent_state: Any,
    function_name: str,
    file_path: str | None = None,
    include_callers: bool = True,
    include_callees: bool = True,
) -> dict[str, Any]:
    retriever, error, summary = await _get_retriever_or_error()
    if error:
        return error
    context = await retriever.retrieve_function_context(
        function_name=function_name,
        file_path=file_path,
        include_callers=include_callers,
        include_callees=include_callees,
    )
    payload = {
        "message": f"Function context collected for {function_name}.",
        "definition": [item.to_dict() for item in context["definition"]],
        "callers": [item.to_dict() for item in context["callers"]],
        "callees": [item.to_dict() for item in context["callees"]],
    }
    combined = context["definition"] + context["callers"] + context["callees"]
    diagnostics = _collect_diagnostics(retriever, combined)
    payload["graph_expansion_used"] = diagnostics.get("graph_expansion_used", False)
    payload["evidence_paths"] = diagnostics.get("evidence_paths", [])
    payload["intent"] = "function_context"
    if (summary or {}).get("rag_health_status") == "degraded":
        payload["warning"] = "RAG degraded: validate function links with direct code inspection."
    return payload


@register_tool(sandbox_execution=False)
async def route_to_handler_search(
    agent_state: Any,
    route_hint: str,
    top_k: int = 10,
) -> dict[str, Any]:
    retriever, error, summary = await _get_retriever_or_error()
    if error:
        return error
    results = await retriever.retrieve_route_to_handler(route_hint=route_hint, top_k=top_k)
    payload = _format_results(
        [result.to_dict() for result in results],
        f"Route-to-handler search completed for {route_hint}.",
    )
    diagnostics = _collect_diagnostics(retriever, results)
    payload["graph_expansion_used"] = diagnostics.get("graph_expansion_used", False)
    payload["evidence_paths"] = diagnostics.get("evidence_paths", [])
    payload["intent"] = "route"
    if (summary or {}).get("rag_health_status") == "degraded":
        payload["warning"] = "RAG degraded: confirm routes with direct grep/read_file."
    return payload


@register_tool(sandbox_execution=False)
async def sink_reachability_search(
    agent_state: Any,
    sink_hint: str,
    top_k: int = 10,
) -> dict[str, Any]:
    retriever, error, summary = await _get_retriever_or_error()
    if error:
        return error
    results = await retriever.retrieve_sink_reachability(sink_hint=sink_hint, top_k=top_k)
    payload = _format_results(
        [result.to_dict() for result in results],
        f"Sink reachability search completed for {sink_hint}.",
    )
    diagnostics = _collect_diagnostics(retriever, results)
    payload["graph_expansion_used"] = diagnostics.get("graph_expansion_used", False)
    payload["evidence_paths"] = diagnostics.get("evidence_paths", [])
    payload["intent"] = _intent_from_text(sink_hint)
    if (summary or {}).get("rag_health_status") == "degraded":
        payload["warning"] = "RAG degraded: re-check source-to-sink paths manually."
    return payload
