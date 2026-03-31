from __future__ import annotations

import pytest

from core.rag.enrichment import CodeSemanticEnricher
from core.rag.indexer import CodeIndexer
from core.rag.splitter import ChunkType, CodeChunk


class _FakeEmbeddingService:
    provider = "openai"
    model = "text-embedding-3-small"
    dimension = 1536
    base_url = None


class _FakeVectorStore:
    async def initialize(self, force_recreate: bool = False) -> None:
        _ = force_recreate

    async def add_documents(
        self,
        ids,
        embeddings,
        documents,
        metadatas,
        progress_callback=None,
    ) -> None:
        _ = ids
        _ = embeddings
        _ = documents
        _ = metadatas
        _ = progress_callback

    async def query(self, query_embedding, n_results=10, where=None):
        _ = query_embedding
        _ = n_results
        _ = where
        return {"ids": [], "documents": [], "metadatas": [], "distances": []}

    async def get_count(self) -> int:
        return 0

    def get_embedding_config(self):
        return {}

    def get_collection_metadata(self):
        return {}

    async def update_collection_metadata(self, updates):
        _ = updates

    async def delete_by_file_path(self, file_path: str) -> int:
        _ = file_path
        return 0

    async def get_file_hashes(self):
        return {}


def _build_chunk() -> CodeChunk:
    chunk = CodeChunk(
        id="chunk_1",
        content="def check_auth(token):\n    return validate_token(token)\n",
        file_path="/workspace/auth.py",
        language="python",
        chunk_type=ChunkType.FUNCTION,
        line_start=1,
        line_end=2,
        name="check_auth",
        signature="def check_auth(token):",
    )
    chunk.calls = ["validate_token"]
    chunk.imports = ["auth.jwt"]
    chunk.security_indicators = ["auth_related", "token"]
    return chunk


@pytest.mark.asyncio
async def test_semantic_enricher_heuristic_produces_summary_and_tags() -> None:
    enricher = CodeSemanticEnricher(
        enabled=True,
        llm_enabled=False,
        llm_model=None,
        llm_base_url=None,
        llm_api_key=None,
        max_code_chars=4000,
        batch_size=8,
    )
    chunk = _build_chunk()
    await enricher.enrich_chunks([chunk])

    assert chunk.metadata.get("audit_summary")
    tags = chunk.metadata.get("semantic_security_tags") or []
    assert isinstance(tags, list)
    assert "auth_related" in tags or "auth_logic" in tags


@pytest.mark.asyncio
async def test_indexer_build_embedding_entries_contains_multi_channels() -> None:
    enricher = CodeSemanticEnricher(
        enabled=True,
        llm_enabled=False,
        llm_model=None,
        llm_base_url=None,
        llm_api_key=None,
        max_code_chars=4000,
        batch_size=8,
    )
    indexer = CodeIndexer(
        collection_name="test",
        embedding_service=_FakeEmbeddingService(),
        vector_store=_FakeVectorStore(),
        semantic_enricher=enricher,
    )
    chunk = _build_chunk()
    await enricher.enrich_chunks([chunk])
    entries = indexer._build_embedding_entries([chunk])

    channels = {entry["channel"] for entry in entries}
    assert "code" in channels
    assert "audit_summary" in channels
    assert "security_tags" in channels
