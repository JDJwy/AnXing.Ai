from __future__ import annotations

from typing import Any

from core.ops_signal.scan_journal import get_global_tracer
from core.rag import get_rag_summary, get_retriever_for_scan


RAG_RELATED_SKILLS = frozenset({"code_rag", "mapping/code_rag", "techniques/code_rag"})
RAG_AVAILABLE_STATUSES = frozenset({"healthy", "degraded", "pending_smoke"})


def is_rag_related_skill(skill_name: str) -> bool:
    normalized = str(skill_name or "").strip().lower()
    return normalized in RAG_RELATED_SKILLS


def filter_rag_related_skills(skill_names: list[str], *, rag_available: bool) -> tuple[list[str], list[str]]:
    if rag_available:
        return list(skill_names), []
    filtered: list[str] = []
    removed: list[str] = []
    for skill_name in skill_names:
        if is_rag_related_skill(skill_name):
            removed.append(skill_name)
            continue
        filtered.append(skill_name)
    return filtered, removed


def resolve_scan_rag_capability() -> dict[str, Any]:
    tracer = get_global_tracer()
    scan_config = tracer.scan_config if tracer and isinstance(tracer.scan_config, dict) else {}
    scan_id = str(scan_config.get("scan_id", "")).strip() or None
    summary = scan_config.get("rag_summary") if isinstance(scan_config.get("rag_summary"), dict) else None
    if summary is None and scan_id:
        summary = get_rag_summary(scan_id) or None

    rag_status = str((summary or {}).get("rag_health_status", "")).strip().lower()
    if not rag_status:
        rag_status = "unavailable"
    disabled_reason = str((summary or {}).get("rag_disabled_reason", "")).strip() or None
    retriever_ready = bool(get_retriever_for_scan(scan_id)) if scan_id else False
    enabled_flag = (summary or {}).get("enabled")
    rag_available = rag_status in RAG_AVAILABLE_STATUSES or retriever_ready
    if rag_status == "disabled" or enabled_flag is False:
        rag_available = False

    return {
        "scan_id": scan_id,
        "rag_available": rag_available,
        "rag_health_status": rag_status,
        "rag_disabled_reason": disabled_reason,
        "rag_retriever_ready": retriever_ready,
    }
