from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.config import Config

from .embeddings import EmbeddingService, EmbeddingUnavailableError
from .enrichment import CodeSemanticEnricher
from .splitter import CodeChunk, CodeSplitter


logger = logging.getLogger(__name__)

INDEX_VERSION = "1.1"

TEXT_EXTENSIONS = {
    ".py",
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
    ".java",
    ".go",
    ".rs",
    ".cpp",
    ".cxx",
    ".cc",
    ".c",
    ".h",
    ".hpp",
    ".hh",
    ".cs",
    ".php",
    ".rb",
    ".kt",
    ".swift",
    ".sql",
    ".sh",
    ".bash",
    ".json",
    ".yml",
    ".yaml",
    ".xml",
    ".html",
    ".css",
    ".vue",
    ".svelte",
    ".md",
}

EXCLUDE_DIRS = {
    ".git",
    ".hg",
    ".svn",
    "node_modules",
    "vendor",
    "dist",
    "build",
    "target",
    "out",
    "bin",
    "obj",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    ".idea",
    ".vscode",
    "venv",
    ".venv",
}

EXCLUDE_FILES = {
    ".DS_Store",
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "poetry.lock",
    "Cargo.lock",
}


def _dispatch_rag_event(rag_event_callback: Any | None, event: dict[str, Any]) -> None:
    if not callable(rag_event_callback):
        return
    try:
        rag_event_callback(event)
    except Exception:  # noqa: BLE001
        logger.debug("RAG event callback failed in indexer layer.", exc_info=True)


@dataclass
class SourceMapping:
    source_path: str
    workspace_root: str
    source_identity: str | None = None


@dataclass
class IndexingProgress:
    total_files: int = 0
    processed_files: int = 0
    total_chunks: int = 0
    indexed_chunks: int = 0
    dropped_chunks: int = 0
    embedding_failure_rate: float = 0.0
    current_file: str = ""
    errors: list[str] = field(default_factory=list)
    status_message: str = ""
    reused_existing_index: bool = False

    @property
    def progress_percentage(self) -> float:
        if self.total_files <= 0:
            return 0.0
        return (self.processed_files / self.total_files) * 100.0


class VectorStore:
    async def initialize(self, force_recreate: bool = False) -> None:
        raise NotImplementedError

    async def add_documents(
        self,
        ids: list[str],
        embeddings: list[list[float]],
        documents: list[str],
        metadatas: list[dict[str, Any]],
        progress_callback: Any | None = None,
    ) -> None:
        raise NotImplementedError

    async def query(
        self,
        query_embedding: list[float],
        n_results: int = 10,
        where: dict[str, Any] | None = None,
    ) -> dict[str, list[Any]]:
        raise NotImplementedError

    async def get_count(self) -> int:
        raise NotImplementedError

    def get_embedding_config(self) -> dict[str, Any]:
        raise NotImplementedError

    def get_collection_metadata(self) -> dict[str, Any]:
        raise NotImplementedError

    async def update_collection_metadata(self, updates: dict[str, Any]) -> None:
        raise NotImplementedError

    async def delete_by_file_path(self, file_path: str) -> int:
        raise NotImplementedError

    async def get_file_hashes(self) -> dict[str, str]:
        raise NotImplementedError


class ChromaVectorStore(VectorStore):
    def __init__(
        self,
        collection_name: str,
        persist_directory: str | None = None,
        embedding_config: dict[str, Any] | None = None,
    ) -> None:
        self.collection_name = collection_name
        self.persist_directory = persist_directory
        self.embedding_config = embedding_config or {}
        self._client: Any | None = None
        self._collection: Any | None = None

    async def initialize(self, force_recreate: bool = False) -> None:
        import chromadb
        from chromadb.config import Settings

        if self.persist_directory:
            self._client = chromadb.PersistentClient(
                path=self.persist_directory,
                settings=Settings(anonymized_telemetry=False),
            )
        else:
            self._client = chromadb.Client(settings=Settings(anonymized_telemetry=False))

        existing = {collection.name for collection in self._client.list_collections()}
        if force_recreate and self.collection_name in existing:
            self._client.delete_collection(name=self.collection_name)
            existing.remove(self.collection_name)

        metadata = self._clean_collection_metadata(
            {
                "hnsw:space": "cosine",
                "index_version": INDEX_VERSION,
                "embedding_provider": self.embedding_config.get("provider"),
                "embedding_model": self.embedding_config.get("model"),
                "embedding_dimension": self.embedding_config.get("dimension"),
                "embedding_base_url": self.embedding_config.get("base_url"),
            }
        )
        if self.collection_name in existing:
            self._collection = self._client.get_collection(self.collection_name)
        else:
            metadata["created_at"] = time.time()
            metadata["updated_at"] = time.time()
            self._collection = self._client.create_collection(
                name=self.collection_name,
                metadata=metadata,
            )

    async def add_documents(
        self,
        ids: list[str],
        embeddings: list[list[float]],
        documents: list[str],
        metadatas: list[dict[str, Any]],
        progress_callback: Any | None = None,
    ) -> None:
        if self._collection is None or not ids:
            return
        cleaned = self._clean_metadatas(metadatas)
        batch_size = 500
        for offset in range(0, len(ids), batch_size):
            await asyncio.to_thread(
                self._collection.upsert,
                ids=ids[offset : offset + batch_size],
                embeddings=embeddings[offset : offset + batch_size],
                documents=documents[offset : offset + batch_size],
                metadatas=cleaned[offset : offset + batch_size],
            )
            if progress_callback:
                progress_callback(min(offset + batch_size, len(ids)), len(ids))

    async def query(
        self,
        query_embedding: list[float],
        n_results: int = 10,
        where: dict[str, Any] | None = None,
    ) -> dict[str, list[Any]]:
        if self._collection is None:
            return {"ids": [], "documents": [], "metadatas": [], "distances": []}
        result = await asyncio.to_thread(
            self._collection.query,
            query_embeddings=[query_embedding],
            n_results=n_results,
            where=where,
            include=["documents", "metadatas", "distances"],
        )
        return {
            "ids": result["ids"][0] if result["ids"] else [],
            "documents": result["documents"][0] if result["documents"] else [],
            "metadatas": result["metadatas"][0] if result["metadatas"] else [],
            "distances": result["distances"][0] if result["distances"] else [],
        }

    async def get_count(self) -> int:
        if self._collection is None:
            return 0
        return int(await asyncio.to_thread(self._collection.count))

    def get_embedding_config(self) -> dict[str, Any]:
        if self._collection is None:
            return {}
        metadata = self._collection.metadata or {}
        return {
            "provider": metadata.get("embedding_provider"),
            "model": metadata.get("embedding_model"),
            "dimension": metadata.get("embedding_dimension"),
            "base_url": metadata.get("embedding_base_url"),
        }

    def get_collection_metadata(self) -> dict[str, Any]:
        if self._collection is None:
            return {}
        return dict(self._collection.metadata or {})

    async def update_collection_metadata(self, updates: dict[str, Any]) -> None:
        if self._collection is None:
            return
        metadata = self._mutable_collection_metadata(self._collection.metadata or {})
        metadata.update(updates)
        metadata["updated_at"] = time.time()
        await asyncio.to_thread(self._collection.modify, metadata=metadata)

    async def delete_by_file_path(self, file_path: str) -> int:
        if self._collection is None:
            return 0
        result = await asyncio.to_thread(
            self._collection.get,
            where={"file_path": file_path},
            include=["metadatas"],
        )
        ids = result.get("ids", []) or []
        if not ids:
            return 0
        await asyncio.to_thread(self._collection.delete, ids=ids)
        return len(ids)

    async def get_file_hashes(self) -> dict[str, str]:
        if self._collection is None:
            return {}
        result = await asyncio.to_thread(self._collection.get, include=["metadatas"])
        metadatas = result.get("metadatas", []) or []
        file_hashes: dict[str, str] = {}
        for metadata in metadatas:
            if not isinstance(metadata, dict):
                continue
            file_path = metadata.get("file_path")
            file_hash = metadata.get("file_hash")
            if isinstance(file_path, str) and isinstance(file_hash, str):
                file_hashes[file_path] = file_hash
        return file_hashes

    @staticmethod
    def _clean_metadatas(metadatas: list[dict[str, Any]]) -> list[dict[str, Any]]:
        cleaned: list[dict[str, Any]] = []
        for metadata in metadatas:
            current: dict[str, Any] = {}
            for key, value in metadata.items():
                if isinstance(value, (str, int, float, bool)):
                    current[key] = value
                elif isinstance(value, list):
                    current[key] = json.dumps(value)
                elif value is not None:
                    current[key] = str(value)
            cleaned.append(current)
        return cleaned

    @staticmethod
    def _clean_collection_metadata(metadata: dict[str, Any]) -> dict[str, Any]:
        return {key: value for key, value in metadata.items() if value is not None}

    @staticmethod
    def _mutable_collection_metadata(metadata: dict[str, Any]) -> dict[str, Any]:
        immutable_prefixes = ("hnsw:", "chroma:")
        return {
            key: value
            for key, value in metadata.items()
            if value is not None and not key.startswith(immutable_prefixes)
        }


class CodeIndexer:
    def __init__(
        self,
        collection_name: str,
        embedding_service: EmbeddingService | None = None,
        vector_store: VectorStore | None = None,
        splitter: CodeSplitter | None = None,
        semantic_enricher: CodeSemanticEnricher | None = None,
        persist_directory: str | None = None,
    ) -> None:
        self.collection_name = collection_name
        self.embedding_service = embedding_service or EmbeddingService()
        self.splitter = splitter or CodeSplitter()
        self.embedding_config = {
            "provider": self.embedding_service.provider,
            "model": self.embedding_service.model,
            "dimension": self.embedding_service.dimension,
            "base_url": self.embedding_service.base_url,
        }
        if vector_store is not None:
            self.vector_store = vector_store
        else:
            self.vector_store = ChromaVectorStore(
                collection_name=collection_name,
                persist_directory=persist_directory,
                embedding_config=self.embedding_config,
            )
        self.semantic_enricher = semantic_enricher or CodeSemanticEnricher.from_config()
        self.semantic_config = {
            "enabled": self.semantic_enricher.enabled,
            "llm_enabled": self.semantic_enricher.llm_enabled,
            "llm_model": self.semantic_enricher.llm_model,
            "max_code_chars": self.semantic_enricher.max_code_chars,
        }
        self.max_file_chars = 750000
        self._initialized = False
        self._needs_rebuild = False
        self._rebuild_reason = ""

    async def initialize(self, force_rebuild: bool = False) -> tuple[bool, str]:
        if self._initialized and not force_rebuild:
            return self._needs_rebuild, self._rebuild_reason

        await self.vector_store.initialize(force_recreate=False)
        self._needs_rebuild, self._rebuild_reason = await self._check_rebuild_needed()
        if force_rebuild:
            self._needs_rebuild = True
            self._rebuild_reason = "forced_rebuild"
        self._initialized = True
        return self._needs_rebuild, self._rebuild_reason

    async def _check_rebuild_needed(self) -> tuple[bool, str]:
        metadata = self.vector_store.get_collection_metadata()
        if not metadata:
            return False, ""
        indexed_count = await self.vector_store.get_count()
        if indexed_count > 0 and not metadata.get("index_version"):
            return True, "missing_index_version"

        stored_version = str(metadata.get("index_version") or "")
        if stored_version != INDEX_VERSION:
            return True, f"index_version_mismatch:{stored_version}->{INDEX_VERSION}"

        stored_config = self.vector_store.get_embedding_config()
        expected_config = {
            "provider": self.embedding_config.get("provider"),
            "model": self.embedding_config.get("model"),
            "dimension": self.embedding_config.get("dimension"),
            "base_url": self.embedding_config.get("base_url"),
        }
        for key in ("provider", "model"):
            stored_value = stored_config.get(key)
            expected_value = expected_config.get(key)
            if stored_value != expected_value:
                return True, f"embedding_{key}_mismatch:{stored_value}->{expected_value}"
        stored_base_url = stored_config.get("base_url")
        expected_base_url = expected_config.get("base_url")
        if isinstance(stored_base_url, str):
            stored_base_url = stored_base_url.strip()
        if isinstance(expected_base_url, str):
            expected_base_url = expected_base_url.strip()
        if (stored_base_url or "") != (expected_base_url or ""):
            return True, f"embedding_base_url_mismatch:{stored_base_url}->{expected_base_url}"
        stored_dimension = stored_config.get("dimension")
        expected_dimension = expected_config.get("dimension")
        if expected_dimension is not None and stored_dimension != expected_dimension:
            return True, f"embedding_dimension_mismatch:{stored_dimension}->{expected_dimension}"

        stored_splitter = metadata.get("splitter_name")
        current_splitter = self.splitter.__class__.__name__
        if indexed_count > 0 and not stored_splitter:
            return True, "missing_splitter_name"
        if stored_splitter and stored_splitter != current_splitter:
            return True, f"splitter_mismatch:{stored_splitter}->{current_splitter}"

        stored_max_chars = metadata.get("max_file_chars")
        if indexed_count > 0 and stored_max_chars is None:
            return True, "missing_max_file_chars"
        if stored_max_chars is not None:
            try:
                if int(stored_max_chars) != self.max_file_chars:
                    return True, f"max_file_chars_mismatch:{stored_max_chars}->{self.max_file_chars}"
            except (TypeError, ValueError):
                return True, f"invalid_max_file_chars:{stored_max_chars}"

        stored_semantic_enabled = metadata.get("rag_semantic_enrichment_enabled")
        if indexed_count > 0 and stored_semantic_enabled is None:
            return True, "missing_semantic_enrichment_flag"
        expected_semantic_enabled = bool(self.semantic_config.get("enabled"))
        if stored_semantic_enabled is not None:
            stored_enabled = str(stored_semantic_enabled).strip().lower() in {"1", "true", "yes", "on"}
            if stored_enabled != expected_semantic_enabled:
                return True, f"semantic_enrichment_mismatch:{stored_enabled}->{expected_semantic_enabled}"

        stored_llm_model = str(metadata.get("rag_semantic_llm_model") or "").strip()
        expected_llm_model = str(self.semantic_config.get("llm_model") or "").strip()
        if stored_llm_model != expected_llm_model:
            return True, f"semantic_llm_model_mismatch:{stored_llm_model}->{expected_llm_model}"

        stored_max_semantic_chars = metadata.get("rag_semantic_max_code_chars")
        expected_max_semantic_chars = int(self.semantic_config.get("max_code_chars") or 0)
        if stored_max_semantic_chars is not None:
            try:
                if int(stored_max_semantic_chars) != expected_max_semantic_chars:
                    return True, (
                        "semantic_max_code_chars_mismatch:"
                        f"{stored_max_semantic_chars}->{expected_max_semantic_chars}"
                    )
            except (TypeError, ValueError):
                return True, f"invalid_semantic_max_code_chars:{stored_max_semantic_chars}"

        return False, ""

    async def index_source_mappings(
        self,
        mappings: list[SourceMapping],
        build_mode: str = "auto",
        force_rebuild: bool = False,
        progress_callback: Any | None = None,
        embedding_progress_callback: Any | None = None,
        storage_progress_callback: Any | None = None,
        rag_event_callback: Any | None = None,
        cancel_check: Any | None = None,
    ) -> IndexingProgress:
        normalized_mode = (build_mode or "auto").strip().lower()
        if normalized_mode not in {"auto", "force"}:
            normalized_mode = "auto"
        if normalized_mode == "force":
            force_rebuild = True

        needs_rebuild, rebuild_reason = await self.initialize(force_rebuild=force_rebuild)
        if normalized_mode == "force":
            logger.info("RAG index mode=force, full rebuild.")
            await self.vector_store.initialize(force_recreate=True)
            return await self._full_index(
                mappings=mappings,
                progress_callback=progress_callback,
                embedding_progress_callback=embedding_progress_callback,
                storage_progress_callback=storage_progress_callback,
                rag_event_callback=rag_event_callback,
                cancel_check=cancel_check,
            )
        if needs_rebuild and self._is_structural_rebuild_reason(rebuild_reason):
            logger.info("RAG index mode=auto, full rebuild due to: %s", rebuild_reason)
            await self.vector_store.initialize(force_recreate=True)
            return await self._full_index(
                mappings=mappings,
                progress_callback=progress_callback,
                embedding_progress_callback=embedding_progress_callback,
                storage_progress_callback=storage_progress_callback,
                rag_event_callback=rag_event_callback,
                cancel_check=cancel_check,
            )
        if needs_rebuild:
            logger.info(
                "RAG index mode=auto, rebuild skipped for non-structural reason: %s",
                rebuild_reason,
            )
        logger.info("RAG index mode=auto, incremental update.")
        return await self._incremental_index(
            mappings=mappings,
            progress_callback=progress_callback,
            embedding_progress_callback=embedding_progress_callback,
            storage_progress_callback=storage_progress_callback,
            rag_event_callback=rag_event_callback,
            cancel_check=cancel_check,
        )

    @staticmethod
    def _is_structural_rebuild_reason(rebuild_reason: str) -> bool:
        if not rebuild_reason:
            return False
        return (
            rebuild_reason.startswith("index_version_mismatch")
            or rebuild_reason.startswith("embedding_")
            or rebuild_reason.startswith("splitter_mismatch")
            or rebuild_reason.startswith("semantic_")
            or rebuild_reason.startswith("missing_semantic_")
            or rebuild_reason.startswith("invalid_semantic_")
        )

    async def _full_index(
        self,
        mappings: list[SourceMapping],
        progress_callback: Any | None = None,
        embedding_progress_callback: Any | None = None,
        storage_progress_callback: Any | None = None,
        rag_event_callback: Any | None = None,
        cancel_check: Any | None = None,
    ) -> IndexingProgress:
        progress = IndexingProgress()
        file_entries = self._collect_mapped_files(mappings)
        progress.total_files = len(file_entries)

        chunks: list[CodeChunk] = []
        file_hashes: dict[str, str] = {}

        for source_path, display_path in file_entries:
            if cancel_check and cancel_check():
                raise asyncio.CancelledError("RAG indexing cancelled")
            progress.current_file = display_path
            try:
                content = await asyncio.to_thread(self._read_file_sync, source_path)
                if not content.strip():
                    file_hashes[display_path] = hashlib.md5(content.encode("utf-8")).hexdigest()
                    progress.processed_files += 1
                    if progress_callback:
                        progress_callback(progress)
                    continue
                file_hash = hashlib.md5(content.encode("utf-8")).hexdigest()
                file_hashes[display_path] = file_hash
                if len(content) > self.max_file_chars:
                    content = content[: self.max_file_chars]
                file_chunks = await self.splitter.split_file_async(content, display_path)
                for chunk in file_chunks:
                    chunk.metadata["file_hash"] = file_hash
                chunks.extend(file_chunks)
                progress.processed_files += 1
                progress.total_chunks = len(chunks)
                if progress_callback:
                    progress_callback(progress)
            except Exception as exc:  # noqa: BLE001
                progress.errors.append(f"{display_path}: {exc}")
                progress.processed_files += 1

        if chunks:
            progress.status_message = f"Generating embeddings for {len(chunks)} code chunks"
            indexed_count, dropped_count, failure_rate = await self._index_chunks(
                chunks,
                embedding_progress_callback=embedding_progress_callback,
                storage_progress_callback=storage_progress_callback,
                rag_event_callback=rag_event_callback,
                cancel_check=cancel_check,
            )
            progress.indexed_chunks = indexed_count
            progress.dropped_chunks = dropped_count
            progress.embedding_failure_rate = failure_rate

        project_hash = hashlib.md5(
            json.dumps(sorted(file_hashes.items())).encode("utf-8")
        ).hexdigest()
        await self.vector_store.update_collection_metadata(
            {
                "project_hash": project_hash,
                "file_count": len(file_hashes),
                "splitter_name": self.splitter.__class__.__name__,
                "max_file_chars": self.max_file_chars,
                "rag_semantic_enrichment_enabled": bool(self.semantic_config.get("enabled")),
                "rag_semantic_llm_enabled": bool(self.semantic_config.get("llm_enabled")),
                "rag_semantic_llm_model": str(self.semantic_config.get("llm_model") or ""),
                "rag_semantic_max_code_chars": int(self.semantic_config.get("max_code_chars") or 0),
            }
        )
        if not chunks:
            progress.indexed_chunks = 0
        return progress

    async def _incremental_index(
        self,
        mappings: list[SourceMapping],
        progress_callback: Any | None = None,
        embedding_progress_callback: Any | None = None,
        storage_progress_callback: Any | None = None,
        rag_event_callback: Any | None = None,
        cancel_check: Any | None = None,
    ) -> IndexingProgress:
        progress = IndexingProgress()
        file_entries = self._collect_mapped_files(mappings)
        progress.total_files = len(file_entries)

        indexed_file_hashes = await self.vector_store.get_file_hashes()
        current_file_hashes: dict[str, str] = {}
        changed_entries: list[tuple[str, str, str, str, bool]] = []

        for source_path, display_path in file_entries:
            if cancel_check and cancel_check():
                raise asyncio.CancelledError("RAG indexing cancelled")
            progress.current_file = display_path
            try:
                content = await asyncio.to_thread(self._read_file_sync, source_path)
                file_hash = hashlib.md5(content.encode("utf-8")).hexdigest()
                current_file_hashes[display_path] = file_hash
                previous_hash = indexed_file_hashes.get(display_path)
                if previous_hash != file_hash:
                    changed_entries.append(
                        (source_path, display_path, content, file_hash, display_path in indexed_file_hashes)
                    )
            except Exception as exc:  # noqa: BLE001
                progress.errors.append(f"{display_path}: {exc}")
            finally:
                progress.processed_files += 1
                if progress_callback:
                    progress_callback(progress)

        removed_paths = sorted(set(indexed_file_hashes) - set(current_file_hashes))
        updated_paths = sorted({entry[1] for entry in changed_entries if entry[4]})
        for file_path in removed_paths + updated_paths:
            try:
                await self.vector_store.delete_by_file_path(file_path)
            except Exception as exc:  # noqa: BLE001
                progress.errors.append(f"delete {file_path}: {exc}")

        changed_chunks: list[CodeChunk] = []
        for _, display_path, content, file_hash, _ in changed_entries:
            if cancel_check and cancel_check():
                raise asyncio.CancelledError("RAG indexing cancelled")
            if not content.strip():
                continue
            chunk_content = content[: self.max_file_chars] if len(content) > self.max_file_chars else content
            try:
                file_chunks = await self.splitter.split_file_async(chunk_content, display_path)
                for chunk in file_chunks:
                    chunk.metadata["file_hash"] = file_hash
                changed_chunks.extend(file_chunks)
            except Exception as exc:  # noqa: BLE001
                progress.errors.append(f"{display_path}: {exc}")

        if changed_chunks:
            progress.status_message = f"Generating embeddings for {len(changed_chunks)} changed code chunks"
            indexed_count, dropped_count, failure_rate = await self._index_chunks(
                changed_chunks,
                embedding_progress_callback=embedding_progress_callback,
                storage_progress_callback=storage_progress_callback,
                rag_event_callback=rag_event_callback,
                cancel_check=cancel_check,
            )
            progress.indexed_chunks = indexed_count
            progress.dropped_chunks = dropped_count
            progress.embedding_failure_rate = failure_rate
        else:
            progress.status_message = "No code chunk updates required; reused existing RAG index."
            progress.reused_existing_index = True

        project_hash = hashlib.md5(
            json.dumps(sorted(current_file_hashes.items())).encode("utf-8")
        ).hexdigest()
        await self.vector_store.update_collection_metadata(
            {
                "project_hash": project_hash,
                "file_count": len(current_file_hashes),
                "splitter_name": self.splitter.__class__.__name__,
                "max_file_chars": self.max_file_chars,
                "rag_semantic_enrichment_enabled": bool(self.semantic_config.get("enabled")),
                "rag_semantic_llm_enabled": bool(self.semantic_config.get("llm_enabled")),
                "rag_semantic_llm_model": str(self.semantic_config.get("llm_model") or ""),
                "rag_semantic_max_code_chars": int(self.semantic_config.get("max_code_chars") or 0),
            }
        )
        if not changed_chunks:
            progress.indexed_chunks = 0
        return progress

    async def _index_chunks(
        self,
        chunks: list[CodeChunk],
        embedding_progress_callback: Any | None = None,
        storage_progress_callback: Any | None = None,
        rag_event_callback: Any | None = None,
        cancel_check: Any | None = None,
    ) -> tuple[int, int, float]:
        unique_chunks: list[CodeChunk] = []
        seen_ids: set[str] = set()
        for chunk in chunks:
            if chunk.id in seen_ids:
                continue
            seen_ids.add(chunk.id)
            unique_chunks.append(chunk)

        if not unique_chunks:
            return 0, 0, 0.0

        unique_chunks = await self.semantic_enricher.enrich_chunks(unique_chunks)
        entries = self._build_embedding_entries(unique_chunks)
        if not entries:
            return 0, len(unique_chunks), 1.0
        texts = [entry["text"] for entry in entries]
        configured_batch_size = Config.get("embedding_batch_size")
        if configured_batch_size:
            try:
                batch_size = max(1, int(configured_batch_size))
            except ValueError:
                batch_size = 10 if self.embedding_service.provider.lower() == "ollama" else 50
        else:
            batch_size = 10 if self.embedding_service.provider.lower() == "ollama" else 50
        try:
            batch_result = await self.embedding_service.embed_batch(
                texts,
                batch_size=batch_size,
                progress_callback=embedding_progress_callback,
                cancel_check=cancel_check,
                rag_event_callback=rag_event_callback,
            )
        except EmbeddingUnavailableError as exc:
            logger.error(
                (
                    "RAG embedding 聚合摘要: total_batches=%s failed_batches=%s "
                    "failure_rate=%.4f first_error_code=%s reason=%s action=abort"
                ),
                exc.total_batches,
                exc.failed_batches,
                exc.failure_rate,
                exc.first_error_code or "n/a",
                exc.reason,
            )
            _dispatch_rag_event(
                rag_event_callback,
                {
                    "event": "embedding_batch_summary",
                    "action": "abort",
                    "total_batches": exc.total_batches,
                    "failed_batches": exc.failed_batches,
                    "failure_rate": exc.failure_rate,
                    "failed_chunks": exc.failed_chunks,
                    "total_chunks": exc.total_chunks,
                    "reason": exc.reason,
                    "first_error_code": exc.first_error_code,
                },
            )
            raise

        if batch_result.failed_chunks:
            logger.warning(
                (
                    "RAG embedding 聚合摘要: total_batches=%s failed_batches=%s "
                    "failure_rate=%.4f first_error_code=%s reason=%s action=continue "
                    "failed_chunks=%s total_chunks=%s"
                ),
                batch_result.total_batches,
                batch_result.failed_batches,
                batch_result.failure_rate,
                batch_result.first_error_code or "n/a",
                batch_result.failure_reason or "embedding_unavailable",
                batch_result.failed_chunks,
                batch_result.total_chunks,
            )
            _dispatch_rag_event(
                rag_event_callback,
                {
                    "event": "embedding_batch_summary",
                    "action": "continue",
                    "total_batches": batch_result.total_batches,
                    "failed_batches": batch_result.failed_batches,
                    "failure_rate": batch_result.failure_rate,
                    "failed_chunks": batch_result.failed_chunks,
                    "total_chunks": batch_result.total_chunks,
                    "reason": batch_result.failure_reason or "embedding_unavailable",
                    "first_error_code": batch_result.first_error_code,
                },
            )

        success_embedding_map = {
            index: embedding
            for index, embedding in zip(batch_result.success_indices, batch_result.embeddings)
        }
        code_success_chunk_ids: set[str] = set()
        code_total = 0
        for index, entry in enumerate(entries):
            if entry["channel"] != "code":
                continue
            code_total += 1
            if index in success_embedding_map:
                code_success_chunk_ids.add(str(entry["source_chunk_id"]))
        failed_code = code_total - len(code_success_chunk_ids)
        code_failure_rate = failed_code / max(1, code_total)
        if not code_success_chunk_ids:
            return 0, len(unique_chunks), code_failure_rate

        ids_to_store: list[str] = []
        embeddings_to_store: list[list[float]] = []
        documents_to_store: list[str] = []
        metadatas_to_store: list[dict[str, Any]] = []
        for index, entry in enumerate(entries):
            source_chunk_id = str(entry["source_chunk_id"])
            embedding = success_embedding_map.get(index)
            if embedding is None or source_chunk_id not in code_success_chunk_ids:
                continue
            ids_to_store.append(str(entry["id"]))
            embeddings_to_store.append(embedding)
            documents_to_store.append(str(entry["document"]))
            metadatas_to_store.append(dict(entry["metadata"]))
        await self.vector_store.add_documents(
            ids=ids_to_store,
            embeddings=embeddings_to_store,
            documents=documents_to_store,
            metadatas=metadatas_to_store,
            progress_callback=storage_progress_callback,
        )
        return len(code_success_chunk_ids), len(unique_chunks) - len(code_success_chunk_ids), code_failure_rate

    @staticmethod
    def _build_channel_text(chunk: CodeChunk, channel: str) -> str:
        if channel == "code":
            return chunk.to_embedding_text()
        summary = str(chunk.metadata.get("audit_summary") or "").strip()
        tags_value = chunk.metadata.get("semantic_security_tags") or []
        tags = []
        if isinstance(tags_value, list):
            tags = [str(item).strip() for item in tags_value if str(item).strip()]
        tags_text = ", ".join(tags)
        if channel == "audit_summary":
            return (
                f"Channel: audit_summary\n"
                f"File: {chunk.file_path}\n"
                f"Language: {chunk.language}\n"
                f"Type: {chunk.chunk_type.value}\n"
                f"Name: {chunk.name or ''}\n"
                f"Signature: {chunk.signature or ''}\n"
                f"Summary: {summary}\n"
                f"SecurityTags: {tags_text}"
            )
        if channel == "security_tags":
            return (
                f"Channel: security_tags\n"
                f"File: {chunk.file_path}\n"
                f"Language: {chunk.language}\n"
                f"Type: {chunk.chunk_type.value}\n"
                f"Name: {chunk.name or ''}\n"
                f"SecurityTags: {tags_text}\n"
                f"Summary: {summary}"
            )
        return ""

    @staticmethod
    def _normalize_graph_values(values: list[str] | tuple[str, ...] | None, *, limit: int = 48) -> list[str]:
        if not values:
            return []
        normalized: list[str] = []
        seen: set[str] = set()
        for item in values:
            text = str(item).strip()
            if not text:
                continue
            key = text.lower()
            if key in seen:
                continue
            seen.add(key)
            normalized.append(text[:200])
            if len(normalized) >= limit:
                break
        return normalized

    def _build_graph_metadata(self, chunk: CodeChunk) -> dict[str, Any]:
        defines = self._normalize_graph_values(chunk.defines or chunk.definitions, limit=32)
        calls = self._normalize_graph_values(chunk.calls, limit=48)
        imports = self._normalize_graph_values(chunk.imports, limit=40)
        route_hints = self._normalize_graph_values(chunk.route_hints, limit=20)
        sink_hints = self._normalize_graph_values(chunk.sink_hints, limit=20)
        source_hints = self._normalize_graph_values(chunk.source_hints, limit=20)
        graph_node_id = str(chunk.graph_node_id or "").strip() or chunk.id
        return {
            "graph_relations_version": "1",
            "graph_node_id": graph_node_id,
            "graph_defines": defines,
            "graph_calls": calls,
            "graph_imports": imports,
            "graph_route_hints": route_hints,
            "graph_sink_hints": sink_hints,
            "graph_source_hints": source_hints,
        }

    def _build_embedding_entries(self, chunks: list[CodeChunk]) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        for chunk in chunks:
            channels = ["code"]
            if str(chunk.metadata.get("audit_summary") or "").strip():
                channels.append("audit_summary")
            tags_value = chunk.metadata.get("semantic_security_tags") or []
            has_tags = isinstance(tags_value, list) and any(str(item).strip() for item in tags_value)
            if has_tags:
                channels.append("security_tags")
            for channel in channels:
                text = self._build_channel_text(chunk, channel).strip()
                if not text:
                    continue
                metadata = chunk.to_dict()
                metadata.update(self._build_graph_metadata(chunk))
                metadata["retrieval_channel"] = channel
                metadata["source_chunk_id"] = chunk.id
                entry_id = chunk.id if channel == "code" else f"{chunk.id}::{channel}"
                entries.append(
                    {
                        "id": entry_id,
                        "text": text,
                        "document": chunk.content,
                        "metadata": metadata,
                        "channel": channel,
                        "source_chunk_id": chunk.id,
                    }
                )
        return entries

    def _collect_mapped_files(self, mappings: list[SourceMapping]) -> list[tuple[str, str]]:
        files: list[tuple[str, str]] = []
        for mapping in mappings:
            source_root = Path(mapping.source_path).resolve()
            if not source_root.exists():
                continue
            for root, dirs, filenames in os.walk(source_root):
                dirs[:] = [directory for directory in dirs if directory not in EXCLUDE_DIRS]
                root_path = Path(root)
                for filename in filenames:
                    if filename in EXCLUDE_FILES:
                        continue
                    file_path = root_path / filename
                    if file_path.suffix.lower() not in TEXT_EXTENSIONS:
                        continue
                    relative = file_path.relative_to(source_root).as_posix()
                    display_path = f"{mapping.workspace_root.rstrip('/')}/{relative}"
                    files.append((str(file_path), display_path))
        files.sort(key=lambda item: item[1])
        return files

    @staticmethod
    def _read_file_sync(file_path: str) -> str:
        with open(file_path, encoding="utf-8", errors="ignore") as handle:
            return handle.read()
