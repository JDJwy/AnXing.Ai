from __future__ import annotations
import contextlib
import hashlib
import json
import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path
from threading import RLock
from typing import Any

from app.config import Config

from .embeddings import EmbeddingService, EmbeddingUnavailableError
from .indexer import INDEX_VERSION, CodeIndexer, IndexingProgress, SourceMapping
from .lexical import build_lexical_documents
from .retriever import CodeRetriever
from .state_store import get_state, record_failure, reset_failure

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
    smoke_evaluated: bool = False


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
    rag_event_callback: Any | None = None,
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
            source_identity=_normalized_source_identity(source),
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
    source_identities = _collect_source_identities(mappings)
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
        "RAG embedding 配置: provider=%s model=%s base_url=%s build_mode=%s source_identities=%s project_key=%s collection_name=%s",
        provider,
        model,
        primary_base_url or "(provider default)",
        normalized_build_mode,
        "|".join(source_identities) if source_identities else "(none)",
        project_key,
        collection_name,
    )
    embedding_service = EmbeddingService(
        provider=provider,
        model=model,
        api_key=_resolve_embedding_api_key(),
        base_url=primary_base_url,
        dimension=dimension,
    )
    hybrid_retrieval_enabled = _resolve_rag_parallel_retrieval_enabled()
    relationship_expansion_enabled = _resolve_rag_relationship_expansion_enabled()
    rrf_k = _resolve_rag_rrf_k()
    relation_seed_top_n = _resolve_rag_relation_seed_top_n()
    relation_max_neighbors = _resolve_rag_relation_max_neighbors()

    if normalized_build_mode != "force":
        cooldown_summary = _build_cooldown_summary_if_active(
            scan_id=scan_id,
            project_key=project_key,
            collection_name=collection_name,
            mappings=mappings,
            embedding_service=embedding_service,
        )
        if cooldown_summary is not None:
            _apply_retrieval_strategy_summary(
                cooldown_summary,
                rag_backend=cooldown_summary.get("rag_backend", "vector"),
                hybrid_retrieval_enabled=hybrid_retrieval_enabled,
                relationship_expansion_enabled=relationship_expansion_enabled,
                rrf_k=rrf_k,
                relation_seed_top_n=relation_seed_top_n,
                relation_max_neighbors=relation_max_neighbors,
            )
            with _LOCK:
                _SCAN_CONTEXTS.pop(scan_id, None)
            return cooldown_summary

    with _project_build_lock(project_key=project_key, persist_directory=persist_directory):
        try:
            indexer = CodeIndexer(
                collection_name=collection_name,
                embedding_service=embedding_service,
                persist_directory=persist_directory,
            )
            progress = await indexer.index_source_mappings(
                mappings=mappings,
                build_mode=normalized_build_mode,
                force_rebuild=(normalized_build_mode == "force"),
                progress_callback=progress_callback,
                embedding_progress_callback=embedding_progress_callback,
                storage_progress_callback=storage_progress_callback,
                rag_event_callback=rag_event_callback,
            )
            retriever = CodeRetriever(
                collection_name=collection_name,
                embedding_service=embedding_service,
                vector_store=indexer.vector_store,
                persist_directory=persist_directory,
                api_key=_resolve_embedding_api_key(),
                hybrid_retrieval_enabled=hybrid_retrieval_enabled,
                relationship_expansion_enabled=relationship_expansion_enabled,
                rrf_k=rrf_k,
                relation_seed_top_n=relation_seed_top_n,
                relation_max_neighbors=relation_max_neighbors,
            )
            rag_health = await retriever.evaluate_rag_health(include_smoke=False)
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
            _apply_retrieval_strategy_summary(
                summary,
                rag_backend=summary.get("rag_backend", "vector"),
                hybrid_retrieval_enabled=hybrid_retrieval_enabled,
                relationship_expansion_enabled=relationship_expansion_enabled,
                rrf_k=rrf_k,
                relation_seed_top_n=relation_seed_top_n,
                relation_max_neighbors=relation_max_neighbors,
            )
            logger.info(
                "RAG 构建完成: project_key=%s collection_name=%s reuse_hit=%s source_identities=%s indexed_files=%s indexed_chunks=%s",
                project_key,
                collection_name,
                summary.get("reuse_hit"),
                "|".join(source_identities) if source_identities else "(none)",
                summary.get("indexed_files"),
                summary.get("indexed_chunks"),
            )
            reset_failure(project_key)
        except EmbeddingUnavailableError as exc:
            state = record_failure(
                project_key,
                reason=exc.reason,
                threshold=_resolve_rag_circuit_breaker_threshold(),
                cooldown_seconds=_resolve_rag_build_cooldown_seconds(),
            )
            logger.warning(
                (
                    "RAG build disabled due to embedding failure: project_key=%s reason=%s "
                    "failure_rate=%.4f failed=%s total=%s failed_batches=%s total_batches=%s "
                    "first_error_code=%s"
                ),
                project_key,
                exc.reason,
                exc.failure_rate,
                exc.failed_chunks,
                exc.total_chunks,
                exc.failed_batches,
                exc.total_batches,
                exc.first_error_code or "n/a",
            )
            if _resolve_rag_hybrid_fallback_enabled():
                lexical_documents = await build_lexical_documents(mappings)
                retriever = CodeRetriever(
                    collection_name=collection_name,
                    embedding_service=None,
                    vector_store=None,
                    persist_directory=persist_directory,
                    api_key=None,
                    backend="lexical",
                    lexical_documents=lexical_documents,
                    hybrid_retrieval_enabled=False,
                    relationship_expansion_enabled=relationship_expansion_enabled,
                    rrf_k=rrf_k,
                    relation_seed_top_n=relation_seed_top_n,
                    relation_max_neighbors=relation_max_neighbors,
                )
                rag_health = await retriever.evaluate_rag_health(include_smoke=False)
                summary = _build_summary(
                    scan_id=scan_id,
                    project_key=project_key,
                    collection_name=collection_name,
                    build_mode=normalized_build_mode,
                    progress=IndexingProgress(
                        total_files=0,
                        processed_files=0,
                        total_chunks=len(lexical_documents),
                        indexed_chunks=len(lexical_documents),
                        dropped_chunks=0,
                        embedding_failure_rate=exc.failure_rate,
                    ),
                    mappings=mappings,
                    embedding_service=embedding_service,
                    rag_health=rag_health,
                )
                _apply_retrieval_strategy_summary(
                    summary,
                    rag_backend="lexical",
                    hybrid_retrieval_enabled=False,
                    relationship_expansion_enabled=relationship_expansion_enabled,
                    rrf_k=rrf_k,
                    relation_seed_top_n=relation_seed_top_n,
                    relation_max_neighbors=relation_max_neighbors,
                )
                summary["rag_backend"] = "lexical"
                summary["rag_disabled_reason"] = None
                summary["embedding_failure_rate"] = exc.failure_rate
                summary["embedding_failed_chunks"] = exc.failed_chunks
                summary["embedding_total_chunks"] = exc.total_chunks
                summary["embedding_first_error_code"] = exc.first_error_code
                summary["embedding_failure_reason"] = exc.reason
                summary["rag_circuit_failures"] = state.consecutive_failures
                summary["rag_circuit_cooldown_until"] = state.cooldown_until or None
                summary["rag_build_outcome"] = "lexical_fallback"
                summary["message"] = (
                    "Embedding provider unavailable. Switched to lexical fallback (BM25-like); "
                    "cross-check critical findings with read_file/grep."
                )
                logger.warning(
                    (
                        "RAG embedding fallback activated: project_key=%s action=fallback "
                        "reason=%s first_error_code=%s failure_rate=%.4f"
                    ),
                    project_key,
                    exc.reason,
                    exc.first_error_code or "n/a",
                    exc.failure_rate,
                )
                with _LOCK:
                    _SCAN_CONTEXTS[scan_id] = RagScanContext(
                        scan_id=scan_id,
                        project_key=project_key,
                        collection_name=collection_name,
                        retriever=retriever,
                        summary=summary,
                        persist_directory=persist_directory,
                        smoke_evaluated=False,
                    )
                return summary
            summary = _build_disabled_summary(
                scan_id=scan_id,
                project_key=project_key,
                collection_name=collection_name,
                mappings=mappings,
                embedding_service=embedding_service,
                build_mode=normalized_build_mode,
                reason=exc.reason,
                message=(
                    "AST RAG is disabled because embedding provider is unavailable. "
                    "Use terminal/read_file/grep workflow."
                ),
                rag_disabled_reason=exc.reason,
                extra={
                    "embedding_failure_rate": exc.failure_rate,
                    "embedding_failed_chunks": exc.failed_chunks,
                    "embedding_total_chunks": exc.total_chunks,
                    "embedding_first_error_code": exc.first_error_code,
                    "embedding_failure_reason": exc.reason,
                    "rag_circuit_failures": state.consecutive_failures,
                    "rag_circuit_cooldown_until": state.cooldown_until or None,
                },
            )
            _apply_retrieval_strategy_summary(
                summary,
                rag_backend=summary.get("rag_backend", "vector"),
                hybrid_retrieval_enabled=hybrid_retrieval_enabled,
                relationship_expansion_enabled=relationship_expansion_enabled,
                rrf_k=rrf_k,
                relation_seed_top_n=relation_seed_top_n,
                relation_max_neighbors=relation_max_neighbors,
            )
            with _LOCK:
                _SCAN_CONTEXTS.pop(scan_id, None)
            return summary
        except Exception:
            record_failure(
                project_key,
                reason="build_exception",
                threshold=_resolve_rag_circuit_breaker_threshold(),
                cooldown_seconds=_resolve_rag_build_cooldown_seconds(),
            )
            raise

    with _LOCK:
        _SCAN_CONTEXTS[scan_id] = RagScanContext(
            scan_id=scan_id,
            project_key=project_key,
            collection_name=collection_name,
            retriever=retriever,
            summary=summary,
            persist_directory=persist_directory,
            smoke_evaluated=(summary.get("rag_health_status") != "pending_smoke"),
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
    rag_backend = rag_health.get("backend", "vector")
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
    elif rag_status == "pending_smoke":
        message = (
            "AST RAG vector quality looks acceptable. Smoke validation will run on first retrieval call."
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
        "source_identities": _collect_source_identities(mappings),
        "message": message,
        "indexed_files": progress.processed_files,
        "indexed_chunks": progress.indexed_chunks,
        "dropped_chunks": progress.dropped_chunks,
        "embedding_failure_rate": progress.embedding_failure_rate,
        "embedding_failed_chunks": progress.dropped_chunks,
        "embedding_total_chunks": progress.total_chunks,
        "errors": progress.errors,
        "workspace_roots": [mapping.workspace_root for mapping in mappings],
        "embedding_provider": embedding_service.provider,
        "embedding_model": embedding_service.model,
        "embedding_mode": embedding_service.mode,
        "embedding_initial_provider": embedding_service.original_provider,
        "embedding_initial_model": embedding_service.original_model,
        "embedding_initial_base_url": embedding_service.original_base_url,
        "embedding_fallback_reason": embedding_service.fallback_reason,
        "embedding_remote_failure_reason": embedding_service.remote_failure_reason,
        "embedding_local_failure_reason": embedding_service.local_failure_reason,
        "rag_health_status": rag_status,
        "rag_health": rag_health,
        "rag_policy": rag_health.get("recommendation"),
        "rag_force_usage": rag_status == "healthy",
        "rag_disabled_reason": rag_health.get("reason") if rag_status == "disabled" else None,
        "rag_backend": rag_backend,
        "rag_smoke_pending": rag_status == "pending_smoke",
        "rag_build_outcome": _derive_rag_build_outcome(rag_backend=rag_backend, rag_status=rag_status),
        "reuse_hit": progress.reused_existing_index,
        "rag_semantic_enrichment_enabled": _resolve_rag_semantic_enrichment_enabled(),
        "rag_semantic_llm_enabled": _resolve_rag_semantic_llm_enabled(),
        "rag_semantic_llm_model": _resolve_rag_semantic_llm_model(),
    }


def _apply_retrieval_strategy_summary(
    summary: dict[str, Any],
    *,
    rag_backend: str,
    hybrid_retrieval_enabled: bool,
    relationship_expansion_enabled: bool,
    rrf_k: int,
    relation_seed_top_n: int,
    relation_max_neighbors: int,
) -> None:
    backend = (rag_backend or "vector").strip().lower()
    parallel_enabled = backend == "vector" and hybrid_retrieval_enabled
    if backend == "lexical":
        strategy = "lexical_bm25"
    elif parallel_enabled:
        strategy = "hybrid_rrf"
    else:
        strategy = "vector_only"
    summary["rag_retrieval_strategy"] = strategy
    summary["rag_parallel_retrieval_enabled"] = parallel_enabled
    summary["rag_relationship_expansion_enabled"] = relationship_expansion_enabled
    summary["rag_rrf_k"] = rrf_k if parallel_enabled else None
    summary["rag_relation_seed_top_n"] = relation_seed_top_n if relationship_expansion_enabled else None
    summary["rag_relation_max_neighbors"] = (
        relation_max_neighbors if relationship_expansion_enabled else None
    )


def _build_disabled_summary(
    scan_id: str,
    project_key: str,
    collection_name: str,
    mappings: list[SourceMapping],
    embedding_service: EmbeddingService,
    build_mode: str,
    reason: str,
    message: str,
    rag_disabled_reason: str,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    rag_backend = "vector"
    summary = {
        "enabled": False,
        "scan_id": scan_id,
        "project_key": project_key,
        "collection_name": collection_name,
        "source_identities": _collect_source_identities(mappings),
        "rag_build_mode": build_mode,
        "message": message,
        "reason": reason,
        "indexed_files": 0,
        "indexed_chunks": 0,
        "dropped_chunks": 0,
        "embedding_failure_rate": None,
        "embedding_failed_chunks": 0,
        "embedding_total_chunks": 0,
        "errors": [],
        "workspace_roots": [mapping.workspace_root for mapping in mappings],
        "embedding_provider": embedding_service.provider,
        "embedding_model": embedding_service.model,
        "embedding_mode": embedding_service.mode,
        "embedding_initial_provider": embedding_service.original_provider,
        "embedding_initial_model": embedding_service.original_model,
        "embedding_initial_base_url": embedding_service.original_base_url,
        "embedding_fallback_reason": embedding_service.fallback_reason,
        "embedding_remote_failure_reason": embedding_service.remote_failure_reason,
        "embedding_local_failure_reason": embedding_service.local_failure_reason,
        "rag_health_status": "disabled",
        "rag_health": {
            "status": "disabled",
            "backend": "vector",
            "reason": rag_disabled_reason,
            "chunk_count": 0,
            "zero_ratio": 1.0,
            "unique_ratio": 0.0,
            "avg_norm": 0.0,
            "recommendation": "disable_rag_tools",
        },
        "rag_policy": "disable_rag_tools",
        "rag_force_usage": False,
        "rag_disabled_reason": rag_disabled_reason,
        "rag_backend": rag_backend,
        "rag_smoke_pending": False,
        "rag_build_outcome": _derive_rag_build_outcome(
            rag_backend=rag_backend,
            rag_status="disabled",
        ),
        "reuse_hit": False,
        "rag_semantic_enrichment_enabled": _resolve_rag_semantic_enrichment_enabled(),
        "rag_semantic_llm_enabled": _resolve_rag_semantic_llm_enabled(),
        "rag_semantic_llm_model": _resolve_rag_semantic_llm_model(),
    }
    if extra:
        summary.update(extra)
    return summary


def _build_cooldown_summary_if_active(
    *,
    scan_id: str,
    project_key: str,
    collection_name: str,
    mappings: list[SourceMapping],
    embedding_service: EmbeddingService,
) -> dict[str, Any] | None:
    state = get_state(project_key)
    now = time.time()
    if state.cooldown_until <= now:
        return None
    remaining = int(max(0, state.cooldown_until - now))
    return _build_disabled_summary(
        scan_id=scan_id,
        project_key=project_key,
        collection_name=collection_name,
        mappings=mappings,
        embedding_service=embedding_service,
        build_mode="auto",
        reason="circuit_open",
        message=(
            "AST RAG build is temporarily skipped due to recent consecutive failures. "
            f"Cooldown remaining: {remaining}s."
        ),
        rag_disabled_reason="build_cooldown_active",
        extra={
            "rag_circuit_failures": state.consecutive_failures,
            "rag_circuit_cooldown_until": state.cooldown_until,
            "rag_circuit_last_reason": state.last_reason,
        },
    )


def _workspace_root_for_source(source: dict[str, str]) -> str:
    subdir = (source.get("workspace_subdir") or Path(source["source_path"]).name).strip("/")
    return f"/workspace/{subdir}"


def _normalized_source_identity(source: dict[str, str]) -> str | None:
    candidate = str(source.get("source_identity", "")).strip()
    if candidate:
        return candidate
    return None


def _collect_source_identities(mappings: list[SourceMapping]) -> list[str]:
    identities = {
        str(mapping.source_identity).strip()
        for mapping in mappings
        if str(mapping.source_identity or "").strip()
    }
    return sorted(identities)


def _derive_rag_build_outcome(rag_backend: str, rag_status: str) -> str:
    if rag_backend == "lexical":
        return "lexical_fallback"
    if rag_status == "disabled":
        return "vector_disabled"
    if rag_status == "pending_smoke":
        return "vector_pending_smoke"
    return "vector_ready"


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
    sources: list[dict[str, str]] = []
    for mapping in mappings:
        source_identity = str(mapping.source_identity or "").strip()
        if source_identity:
            sources.append(
                {
                    "source_identity": source_identity,
                    "workspace_root": mapping.workspace_root,
                }
            )
            continue
        sources.append(
            {
                "source_path": str(Path(mapping.source_path).expanduser().resolve()),
                "workspace_root": mapping.workspace_root,
            }
        )
    sources.sort(
        key=lambda item: (
            item.get("source_identity", ""),
            item.get("source_path", ""),
            item["workspace_root"],
        )
    )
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


def _resolve_rag_circuit_breaker_threshold() -> int:
    value = Config.get("rag_circuit_breaker_threshold")
    if value is None or value == "":
        return 3
    try:
        parsed = int(value)
    except ValueError:
        logger.warning("RAG_CIRCUIT_BREAKER_THRESHOLD 配置无效: %s", value)
        return 3
    return max(1, parsed)


def _resolve_rag_build_cooldown_seconds() -> int:
    value = Config.get("rag_build_cooldown_seconds")
    if value is None or value == "":
        return 300
    try:
        parsed = int(value)
    except ValueError:
        logger.warning("RAG_BUILD_COOLDOWN_SECONDS 配置无效: %s", value)
        return 300
    return max(0, parsed)


def _resolve_rag_hybrid_fallback_enabled() -> bool:
    value = Config.get("rag_hybrid_fallback_enabled")
    if value is None:
        return True
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    return True


def _resolve_rag_parallel_retrieval_enabled() -> bool:
    value = Config.get("rag_parallel_retrieval_enabled")
    if value is None:
        return True
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    return True


def _resolve_rag_relationship_expansion_enabled() -> bool:
    value = Config.get("rag_relationship_expansion_enabled")
    if value is None:
        return True
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    return True


def _resolve_rag_rrf_k() -> int:
    value = Config.get("rag_rrf_k")
    if value is None or value == "":
        return 60
    try:
        parsed = int(value)
    except ValueError:
        logger.warning("RAG_RRF_K 配置无效: %s", value)
        return 60
    return max(1, parsed)


def _resolve_rag_relation_seed_top_n() -> int:
    value = Config.get("rag_relation_seed_top_n")
    if value is None or value == "":
        return 4
    try:
        parsed = int(value)
    except ValueError:
        logger.warning("RAG_RELATION_SEED_TOP_N 配置无效: %s", value)
        return 4
    return max(1, parsed)


def _resolve_rag_relation_max_neighbors() -> int:
    value = Config.get("rag_relation_max_neighbors")
    if value is None or value == "":
        return 16
    try:
        parsed = int(value)
    except ValueError:
        logger.warning("RAG_RELATION_MAX_NEIGHBORS 配置无效: %s", value)
        return 16
    return max(1, parsed)


def _resolve_rag_semantic_enrichment_enabled() -> bool:
    value = Config.get("rag_semantic_enrichment_enabled")
    if value is None:
        return True
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    return True


def _resolve_rag_semantic_llm_enabled() -> bool:
    value = Config.get("rag_semantic_llm_enabled")
    if value is None:
        return False
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    return False


def _resolve_rag_semantic_llm_model() -> str | None:
    configured = Config.get("rag_semantic_llm_model")
    if configured:
        return configured
    fallback = Config.get("specter_llm")
    if fallback:
        return fallback
    return None


def _clear_scan_context(scan_id: str) -> None:
    with _LOCK:
        _SCAN_CONTEXTS.pop(scan_id, None)


def reset_all_scan_rag() -> None:
    with _LOCK:
        _SCAN_CONTEXTS.clear()


async def ensure_scan_rag_health(scan_id: str) -> dict[str, Any] | None:
    with _LOCK:
        context = _SCAN_CONTEXTS.get(scan_id)
    if context is None:
        return None
    if context.smoke_evaluated:
        return context.summary

    try:
        rag_health = await context.retriever.evaluate_rag_health(include_smoke=True)
    except Exception as exc:  # noqa: BLE001
        logger.warning("RAG smoke evaluation failed: scan_id=%s error=%s", scan_id, exc)
        rag_health = {
            "status": "disabled",
            "backend": context.summary.get("rag_backend", "vector"),
            "chunk_count": 0,
            "zero_ratio": 1.0,
            "unique_ratio": 0.0,
            "avg_norm": 0.0,
            "recommendation": "disable_rag_tools",
            "reason": "smoke_evaluation_error",
            "smoke_error": str(exc),
        }
    updated = dict(context.summary)
    updated["rag_health"] = rag_health
    updated["rag_health_status"] = rag_health.get("status", "disabled")
    updated["rag_policy"] = rag_health.get("recommendation")
    updated["rag_force_usage"] = updated["rag_health_status"] == "healthy"
    updated["rag_smoke_pending"] = updated["rag_health_status"] == "pending_smoke"
    updated["rag_backend"] = rag_health.get("backend", updated.get("rag_backend", "vector"))
    updated["rag_disabled_reason"] = (
        rag_health.get("reason") if updated["rag_health_status"] == "disabled" else None
    )
    updated["rag_build_outcome"] = _derive_rag_build_outcome(
        rag_backend=updated["rag_backend"],
        rag_status=updated["rag_health_status"],
    )
    if updated["rag_health_status"] == "healthy":
        updated["message"] = (
            "AST RAG is healthy. Force RAG-first workflow with rag_query/security_search/"
            "function_context before terminal grep."
        )
    elif updated["rag_health_status"] == "degraded":
        updated["message"] = (
            "AST RAG is degraded. Start with RAG, then cross-check with read_file/grep; "
            "if retrieval quality is consistently worse than direct tool lookups, stop using RAG tools."
        )
    elif updated["rag_health_status"] == "disabled":
        updated["message"] = (
            "AST RAG is disabled due to poor vector quality or smoke-test failures. "
            "Use terminal/read_file/grep workflow instead."
        )

    with _LOCK:
        latest = _SCAN_CONTEXTS.get(scan_id)
        if latest is None:
            return None
        latest.summary = updated
        latest.smoke_evaluated = updated["rag_health_status"] != "pending_smoke"
    return updated


async def ensure_scan_rag(
    scan_id: str,
    local_sources: list[dict[str, str]],
    progress_callback: Any | None = None,
    embedding_progress_callback: Any | None = None,
    storage_progress_callback: Any | None = None,
    rag_event_callback: Any | None = None,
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
        rag_event_callback=rag_event_callback,
    )
