from __future__ import annotations
import contextlib
import hashlib
import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from threading import RLock
from typing import Any

from app.config import Config

from .embeddings import EmbeddingService
from .indexer import INDEX_VERSION, CodeIndexer, IndexingProgress, SourceMapping
from .retriever import CodeRetriever

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None


logger = logging.getLogger(__name__)


@dataclass
class RagScanContext:
    scan_id: str
    project_key: str
    collection_name: str
    retriever: CodeRetriever
    summary: dict[str, Any]
    persist_directory: str | None


_SCAN_CONTEXTS: dict[str, RagScanContext] = {}
_LOCK = RLock()
_PROJECT_LOCKS: dict[str, RLock] = {}


def has_scan_rag(scan_id: str) -> bool:
    with _LOCK:
        return scan_id in _SCAN_CONTEXTS


def get_rag_summary(scan_id: str) -> dict[str, Any] | None:
    with _LOCK:
        context = _SCAN_CONTEXTS.get(scan_id)
    return context.summary if context else None


def get_retriever_for_scan(scan_id: str) -> CodeRetriever | None:
    with _LOCK:
        context = _SCAN_CONTEXTS.get(scan_id)
    return context.retriever if context else None


async def build_scan_rag(
    scan_id: str,
    local_sources: list[dict[str, str]],
    build_mode: str = "auto",
    force_rebuild: bool | None = None,
    progress_callback: Any | None = None,
    embedding_progress_callback: Any | None = None,
    storage_progress_callback: Any | None = None,
) -> dict[str, Any]:
    normalized_build_mode = _normalize_build_mode(build_mode, force_rebuild)
    if normalized_build_mode == "off":
        summary = {
            "enabled": False,
            "reason": "build_mode_off",
            "message": "AST RAG auto indexing is disabled by RAG_BUILD_MODE=off.",
        }
        with _LOCK:
            _SCAN_CONTEXTS.pop(scan_id, None)
        return summary

    if not local_sources:
        summary = {
            "enabled": False,
            "reason": "no_local_sources",
            "message": "No white-box source trees were provided for AST RAG indexing.",
        }
        with _LOCK:
            _SCAN_CONTEXTS.pop(scan_id, None)
        return summary

    mappings = [
        SourceMapping(
            source_path=source["source_path"],
            workspace_root=_workspace_root_for_source(source),
        )
        for source in local_sources
        if source.get("source_path")
    ]
    mappings = [mapping for mapping in mappings if Path(mapping.source_path).exists()]
    if not mappings:
        summary = {
            "enabled": False,
            "reason": "missing_paths",
            "message": "All configured white-box source paths were missing.",
        }
        with _LOCK:
            _SCAN_CONTEXTS.pop(scan_id, None)
        return summary

    provider = _resolve_embedding_provider()
    model = _resolve_embedding_model(provider)
    primary_base_url = _resolve_embedding_base_url()
    dimension = _optional_int(Config.get("embedding_dimension"))
    project_key = _project_key(
        mappings=mappings,
        provider=provider,
        model=model,
        base_url=primary_base_url,
        dimension=dimension,
    )
    collection_name = _collection_name(project_key)
    persist_directory = _persist_directory(project_key)
    logger.info(
        "RAG embedding 配置: provider=%s model=%s base_url=%s build_mode=%s project_key=%s",
        provider,
        model,
        primary_base_url or "(provider default)",
        normalized_build_mode,
        project_key,
    )
    embedding_service = EmbeddingService(
        provider=provider,
        model=model,
        api_key=_resolve_embedding_api_key(),
        base_url=primary_base_url,
        dimension=dimension,
    )

    with _project_build_lock(project_key=project_key, persist_directory=persist_directory):
        indexer = CodeIndexer(
            collection_name=collection_name,
            embedding_service=embedding_service,
            persist_directory=persist_directory,
        )
        zero_rebuild_threshold = _resolve_auto_zero_rebuild_threshold()
        auto_zero_rebuild_triggered = False
        trigger_zero_ratio: float | None = None

        progress = await indexer.index_source_mappings(
            mappings=mappings,
            build_mode=normalized_build_mode,
            force_rebuild=(normalized_build_mode == "force"),
            progress_callback=progress_callback,
            embedding_progress_callback=embedding_progress_callback,
            storage_progress_callback=storage_progress_callback,
        )
        retriever = CodeRetriever(
            collection_name=collection_name,
            embedding_service=embedding_service,
            vector_store=indexer.vector_store,
            persist_directory=persist_directory,
            api_key=_resolve_embedding_api_key(),
        )
        rag_health = await retriever.evaluate_rag_health()
        if normalized_build_mode == "auto" and _should_force_rebuild_on_zero_ratio(
            rag_health, zero_rebuild_threshold
        ):
            auto_zero_rebuild_triggered = True
            trigger_zero_ratio = float(rag_health.get("zero_ratio", 0.0) or 0.0)
            logger.warning(
                "RAG auto mode: zero_ratio %.4f > threshold %.4f, triggering force rebuild.",
                trigger_zero_ratio,
                zero_rebuild_threshold,
            )
            progress = await indexer.index_source_mappings(
                mappings=mappings,
                build_mode="force",
                force_rebuild=True,
                progress_callback=progress_callback,
                embedding_progress_callback=embedding_progress_callback,
                storage_progress_callback=storage_progress_callback,
            )
            rag_health = await retriever.evaluate_rag_health()
        summary = _build_summary(
            scan_id=scan_id,
            project_key=project_key,
            collection_name=collection_name,
            build_mode=normalized_build_mode,
            progress=progress,
            mappings=mappings,
            embedding_service=embedding_service,
            rag_health=rag_health,
        )
        summary["auto_zero_rebuild_triggered"] = auto_zero_rebuild_triggered
        summary["auto_zero_rebuild_threshold"] = zero_rebuild_threshold
        summary["auto_zero_rebuild_reason"] = (
            f"zero_ratio={trigger_zero_ratio:.6f}"
            if auto_zero_rebuild_triggered
            else None
        )

    with _LOCK:
        _SCAN_CONTEXTS[scan_id] = RagScanContext(
            scan_id=scan_id,
            project_key=project_key,
            collection_name=collection_name,
            retriever=retriever,
            summary=summary,
            persist_directory=persist_directory,
        )
    return summary


def _build_summary(
    scan_id: str,
    project_key: str,
    collection_name: str,
    build_mode: str,
    progress: IndexingProgress,
    mappings: list[SourceMapping],
    embedding_service: EmbeddingService,
    rag_health: dict[str, Any],
) -> dict[str, Any]:
    rag_status = rag_health.get("status", "disabled")
    rag_enabled = rag_status != "disabled"
    if rag_status == "healthy":
        message = (
            "AST RAG is healthy. Force RAG-first workflow with rag_query/security_search/"
            "function_context before terminal grep."
        )
    elif rag_status == "degraded":
        message = (
            "AST RAG is degraded. Start with RAG, then cross-check with read_file/grep; "
            "if retrieval quality is consistently worse than direct tool lookups, stop using RAG tools."
        )
    else:
        message = (
            "AST RAG is disabled due to poor vector quality or smoke-test failures. "
            "Use terminal/read_file/grep workflow instead."
        )

    return {
        "enabled": rag_enabled,
        "scan_id": scan_id,
        "project_key": project_key,
        "rag_build_mode": build_mode,
        "collection_name": collection_name,
        "message": message,
        "indexed_files": progress.processed_files,
        "indexed_chunks": progress.indexed_chunks,
        "errors": progress.errors,
        "workspace_roots": [mapping.workspace_root for mapping in mappings],
        "embedding_provider": embedding_service.provider,
        "embedding_model": embedding_service.model,
        "embedding_mode": embedding_service.mode,
        "embedding_initial_provider": embedding_service.original_provider,
        "embedding_initial_model": embedding_service.original_model,
        "embedding_initial_base_url": embedding_service.original_base_url,
        "embedding_fallback_reason": None,
        "embedding_remote_failure_reason": None,
        "embedding_local_failure_reason": None,
        "rag_health_status": rag_status,
        "rag_health": rag_health,
        "rag_policy": rag_health.get("recommendation"),
        "rag_force_usage": rag_status == "healthy",
    }


def _workspace_root_for_source(source: dict[str, str]) -> str:
    subdir = (source.get("workspace_subdir") or Path(source["source_path"]).name).strip("/")
    return f"/workspace/{subdir}"


def _collection_name(project_key: str) -> str:
    safe = re.sub(r"[^a-zA-Z0-9_]+", "_", project_key).strip("_").lower()
    return f"specter_project_{safe or 'default'}"


def _persist_directory(project_key: str) -> str:
    safe = re.sub(r"[^a-zA-Z0-9_]+", "_", project_key).strip("_").lower() or "default"
    configured = Config.get("vector_db_path")
    if configured:
        base = Path(configured) / safe
    else:
        base = Path("runtime_data") / "rag_cache" / safe
    base.mkdir(parents=True, exist_ok=True)
    return str(base)


def _project_key(
    mappings: list[SourceMapping],
    provider: str,
    model: str,
    base_url: str | None,
    dimension: int | None,
) -> str:
    sources = [
        {
            "source_path": str(Path(mapping.source_path).expanduser().resolve()),
            "workspace_root": mapping.workspace_root,
        }
        for mapping in mappings
    ]
    sources.sort(key=lambda item: (item["source_path"], item["workspace_root"]))
    payload = {
        "index_version": INDEX_VERSION,
        "sources": sources,
        "embedding": {
            "provider": provider,
            "model": model,
            "base_url": (base_url or "").strip(),
            "dimension": dimension,
        },
    }
    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:24]


def _normalize_build_mode(build_mode: str, force_rebuild: bool | None) -> str:
    if force_rebuild is True:
        return "force"
    normalized = (build_mode or "auto").strip().lower()
    if normalized not in {"auto", "force", "off"}:
        logger.warning("RAG build mode invalid: %s (fallback to auto)", build_mode)
        return "auto"
    return normalized


def _get_project_lock(project_key: str) -> RLock:
    with _LOCK:
        lock = _PROJECT_LOCKS.get(project_key)
        if lock is None:
            lock = RLock()
            _PROJECT_LOCKS[project_key] = lock
        return lock


def _project_lock_file(persist_directory: str, project_key: str) -> Path:
    safe = re.sub(r"[^a-zA-Z0-9_]+", "_", project_key).strip("_").lower() or "default"
    return Path(persist_directory) / f".rag_build_{safe}.lock"


@contextlib.contextmanager
def _project_build_lock(project_key: str, persist_directory: str):
    lock = _get_project_lock(project_key)
    lock.acquire()
    lock_handle = None
    try:
        lock_path = _project_lock_file(persist_directory, project_key)
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        lock_handle = lock_path.open("a+", encoding="utf-8")
        if fcntl is not None:
            fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        if lock_handle is not None:
            try:
                if fcntl is not None:
                    fcntl.flock(lock_handle.fileno(), fcntl.LOCK_UN)
            finally:
                lock_handle.close()
        lock.release()


def _resolve_embedding_api_key() -> str | None:
    return Config.get("embedding_api_key") or Config.get("llm_api_key")


def _resolve_embedding_base_url() -> str | None:
    configured = Config.get("embedding_base_url")
    if configured:
        return configured
    return None


def _resolve_embedding_provider() -> str:
    return (Config.get("embedding_provider") or "openai").lower()


def _resolve_embedding_model(provider: str) -> str:
    configured = Config.get("embedding_model")
    if configured:
        return configured
    if provider == "azure":
        return "text-embedding-3-small"
    if provider == "ollama":
        return "nomic-embed-text"
    if provider == "cohere":
        return "embed-v4.0"
    if provider == "huggingface":
        return "BAAI/bge-m3"
    if provider == "jina":
        return "jina-embeddings-v3"
    if provider == "qwen":
        return "text-embedding-v4"
    return "text-embedding-3-small"


def _optional_int(value: str | None) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except ValueError:
        logger.warning("EMBEDDING_DIMENSION 配置无效: %s", value)
        return None


def _resolve_auto_zero_rebuild_threshold() -> float:
    value = Config.get("rag_auto_zero_rebuild_threshold")
    if value is None or value == "":
        return 0.3
    try:
        parsed = float(value)
    except ValueError:
        logger.warning("RAG_AUTO_ZERO_REBUILD_THRESHOLD 配置无效: %s", value)
        return 0.3
    return max(0.0, min(parsed, 1.0))


def _should_force_rebuild_on_zero_ratio(rag_health: dict[str, Any], threshold: float) -> bool:
    try:
        chunk_count = int(rag_health.get("chunk_count", 0) or 0)
    except (TypeError, ValueError):
        chunk_count = 0
    try:
        zero_ratio = float(rag_health.get("zero_ratio", 0.0) or 0.0)
    except (TypeError, ValueError):
        return False
    return chunk_count > 0 and zero_ratio > threshold


def _clear_scan_context(scan_id: str) -> None:
    with _LOCK:
        _SCAN_CONTEXTS.pop(scan_id, None)


def reset_all_scan_rag() -> None:
    with _LOCK:
        _SCAN_CONTEXTS.clear()


async def ensure_scan_rag(
    scan_id: str,
    local_sources: list[dict[str, str]],
    progress_callback: Any | None = None,
    embedding_progress_callback: Any | None = None,
    storage_progress_callback: Any | None = None,
) -> dict[str, Any]:
    if has_scan_rag(scan_id):
        summary = get_rag_summary(scan_id)
        return summary or {"enabled": False, "reason": "missing_summary"}
    return await build_scan_rag(
        scan_id=scan_id,
        local_sources=local_sources,
        progress_callback=progress_callback,
        embedding_progress_callback=embedding_progress_callback,
        storage_progress_callback=storage_progress_callback,
    )
