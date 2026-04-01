from __future__ import annotations

from collections import Counter
from typing import Any

import pytest

from core.rag.lexical import LexicalDocument, tokenize
from core.rag.retriever import CodeRetriever


class _FakeCollection:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload

    def get(self, include: list[str] | None = None) -> dict[str, Any]:
        _ = include
        return self._payload


class _FakeVectorStore:
    def __init__(self, query_payload: dict[str, list[Any]], collection_payload: dict[str, list[Any]]) -> None:
        self._query_payload = query_payload
        self._collection = _FakeCollection(collection_payload)

    async def initialize(self, force_recreate: bool = False) -> None:
        _ = force_recreate

    async def query(
        self,
        query_embedding: list[float],
        n_results: int = 10,
        where: dict[str, Any] | None = None,
    ) -> dict[str, list[Any]]:
        _ = query_embedding
        _ = n_results
        _ = where
        return self._query_payload

    async def get_count(self) -> int:
        return len(self._query_payload.get("ids", []))

    def get_embedding_config(self) -> dict[str, Any]:
        return {"provider": "openai", "model": "text-embedding-3-small"}

    def get_collection_metadata(self) -> dict[str, Any]:
        return {}


class _FakeEmbeddingService:
    provider = "openai"
    model = "text-embedding-3-small"
    api_key = None

    async def embed(self, text: str) -> list[float]:
        _ = text
        return [0.12, 0.34]


def _build_lexical_doc(
    chunk_id: str,
    content: str,
    metadata: dict[str, Any],
) -> LexicalDocument:
    tokens = Counter(tokenize(content))
    return LexicalDocument(
        chunk_id=chunk_id,
        content=content,
        metadata=metadata,
        tokens=tokens,
        length=max(1, sum(tokens.values())),
    )


@pytest.mark.asyncio
async def test_hybrid_rrf_can_change_order_vs_vector_only() -> None:
    query_payload = {
        "ids": ["alpha", "beta"],
        "documents": ["token_a only", "loginauth path"],
        "metadatas": [
            {
                "file_path": "/workspace/a.py",
                "language": "python",
                "chunk_type": "function",
                "line_start": 1,
                "line_end": 10,
                "name": "alpha",
                "definitions": ["alpha"],
                "calls": [],
                "imports": [],
                "security_indicators": [],
            },
            {
                "file_path": "/workspace/b.py",
                "language": "python",
                "chunk_type": "function",
                "line_start": 1,
                "line_end": 10,
                "name": "beta",
                "definitions": ["beta"],
                "calls": [],
                "imports": [],
                "security_indicators": [],
            },
        ],
        "distances": [0.35, 0.36],
    }
    collection_payload = {
        "ids": ["alpha", "beta"],
        "documents": ["token_a only", "loginauth loginauth flow"],
        "metadatas": query_payload["metadatas"],
    }
    vector_store = _FakeVectorStore(query_payload, collection_payload)
    lexical_documents = [
        _build_lexical_doc("alpha", "token_a only", query_payload["metadatas"][0]),
        _build_lexical_doc("beta", "loginauth loginauth flow", query_payload["metadatas"][1]),
    ]

    vector_only = CodeRetriever(
        collection_name="x",
        embedding_service=_FakeEmbeddingService(),
        vector_store=vector_store,
        backend="vector",
        lexical_documents=lexical_documents,
        hybrid_retrieval_enabled=False,
        relationship_expansion_enabled=False,
    )
    hybrid = CodeRetriever(
        collection_name="x",
        embedding_service=_FakeEmbeddingService(),
        vector_store=vector_store,
        backend="vector",
        lexical_documents=lexical_documents,
        hybrid_retrieval_enabled=True,
        relationship_expansion_enabled=False,
        rrf_k=40,
    )

    vector_results = await vector_only.retrieve(query="loginauth", top_k=2)
    hybrid_results = await hybrid.retrieve(query="loginauth", top_k=2)

    assert [item.chunk_id for item in vector_results] == ["alpha", "beta"]
    assert [item.chunk_id for item in hybrid_results] == ["beta", "alpha"]


@pytest.mark.asyncio
async def test_relationship_expansion_adds_one_hop_neighbor() -> None:
    caller = _build_lexical_doc(
        "caller",
        "controller request flow",
        {
            "file_path": "/workspace/controller.py",
            "language": "python",
            "chunk_type": "function",
            "line_start": 1,
            "line_end": 10,
            "name": "route_handler",
            "definitions": ["route_handler"],
            "calls": ["check_auth"],
            "imports": [],
            "security_indicators": [],
        },
    )
    callee = _build_lexical_doc(
        "callee",
        "def check_auth(user):\n    return user is not None",
        {
            "file_path": "/workspace/auth.py",
            "language": "python",
            "chunk_type": "function",
            "line_start": 1,
            "line_end": 8,
            "name": "check_auth",
            "definitions": ["check_auth"],
            "calls": [],
            "imports": [],
            "security_indicators": ["auth_related"],
        },
    )

    retriever = CodeRetriever(
        collection_name="lex",
        backend="lexical",
        lexical_documents=[caller, callee],
        relationship_expansion_enabled=True,
        relation_seed_top_n=2,
        relation_max_neighbors=4,
    )

    results = await retriever.retrieve(query="controller request", top_k=2)

    chunk_ids = [item.chunk_id for item in results]
    assert "caller" in chunk_ids
    assert "callee" in chunk_ids


@pytest.mark.asyncio
async def test_graph_expansion_supports_two_hop_chain() -> None:
    caller = _build_lexical_doc(
        "caller",
        "def route_handler(req):\n    return validate(req)",
        {
            "file_path": "/workspace/controller.py",
            "language": "python",
            "chunk_type": "function",
            "line_start": 1,
            "line_end": 12,
            "name": "route_handler",
            "definitions": ["route_handler"],
            "graph_calls": ["validate"],
            "graph_source_hints": ["http_input"],
            "graph_sink_hints": [],
            "security_indicators": [],
        },
    )
    middle = _build_lexical_doc(
        "middle",
        "def validate(data):\n    return save_db(data)",
        {
            "file_path": "/workspace/service.py",
            "language": "python",
            "chunk_type": "function",
            "line_start": 1,
            "line_end": 14,
            "name": "validate",
            "definitions": ["validate"],
            "graph_calls": ["save_db"],
            "graph_source_hints": [],
            "graph_sink_hints": [],
            "security_indicators": [],
        },
    )
    sink = _build_lexical_doc(
        "sink",
        "def save_db(payload):\n    cursor.execute(payload)",
        {
            "file_path": "/workspace/repo.py",
            "language": "python",
            "chunk_type": "function",
            "line_start": 1,
            "line_end": 10,
            "name": "save_db",
            "definitions": ["save_db"],
            "graph_calls": [],
            "graph_source_hints": [],
            "graph_sink_hints": ["sql_sink"],
            "security_indicators": ["sql_execute"],
        },
    )

    retriever = CodeRetriever(
        collection_name="lex-2hop",
        backend="lexical",
        lexical_documents=[caller, middle, sink],
        relationship_expansion_enabled=True,
        relation_seed_top_n=1,
        relation_max_neighbors=6,
        relation_hops=2,
    )

    results = await retriever.retrieve(query="route_handler validate sql", top_k=3)
    chunk_ids = [item.chunk_id for item in results]
    assert "caller" in chunk_ids
    assert "middle" in chunk_ids
    assert "sink" in chunk_ids


@pytest.mark.asyncio
async def test_graph_rescore_is_stable_for_same_input() -> None:
    caller = _build_lexical_doc(
        "caller",
        "def handler():\n    return check_auth()",
        {
            "file_path": "/workspace/c.py",
            "language": "python",
            "chunk_type": "function",
            "line_start": 1,
            "line_end": 9,
            "name": "handler",
            "definitions": ["handler"],
            "calls": ["check_auth"],
            "graph_calls": ["check_auth"],
            "security_indicators": [],
        },
    )
    callee = _build_lexical_doc(
        "callee",
        "def check_auth(user):\n    return user",
        {
            "file_path": "/workspace/a.py",
            "language": "python",
            "chunk_type": "function",
            "line_start": 1,
            "line_end": 6,
            "name": "check_auth",
            "definitions": ["check_auth"],
            "calls": [],
            "graph_calls": [],
            "security_indicators": ["auth_related"],
            "graph_sink_hints": ["auth_sink"],
        },
    )

    retriever = CodeRetriever(
        collection_name="lex-stable",
        backend="lexical",
        lexical_documents=[caller, callee],
        relationship_expansion_enabled=True,
        relation_seed_top_n=2,
        relation_max_neighbors=4,
        relation_hops=2,
    )

    first = await retriever.retrieve(query="auth permission", top_k=2)
    second = await retriever.retrieve(query="auth permission", top_k=2)

    assert [item.chunk_id for item in first] == [item.chunk_id for item in second]
    assert [round(item.score, 6) for item in first] == [round(item.score, 6) for item in second]


@pytest.mark.asyncio
async def test_retrieve_exposes_evidence_paths() -> None:
    caller = _build_lexical_doc(
        "caller",
        "def upload(req):\n    return store(req.files)",
        {
            "file_path": "/workspace/upload.py",
            "language": "python",
            "chunk_type": "function",
            "line_start": 1,
            "line_end": 12,
            "name": "upload",
            "definitions": ["upload"],
            "graph_calls": ["store"],
            "graph_source_hints": ["http_input"],
            "security_indicators": [],
        },
    )
    callee = _build_lexical_doc(
        "callee",
        "def store(file_obj):\n    open(file_obj.filename)",
        {
            "file_path": "/workspace/storage.py",
            "language": "python",
            "chunk_type": "function",
            "line_start": 1,
            "line_end": 8,
            "name": "store",
            "definitions": ["store"],
            "graph_sink_hints": ["file_sink"],
            "security_indicators": ["file_open"],
        },
    )

    retriever = CodeRetriever(
        collection_name="lex-evidence",
        backend="lexical",
        lexical_documents=[caller, callee],
        relationship_expansion_enabled=True,
        relation_seed_top_n=1,
        relation_max_neighbors=4,
        relation_hops=2,
    )

    results = await retriever.retrieve(query="file upload sink", top_k=2)
    diagnostics = retriever.summarize_results(results)
    assert diagnostics["graph_expansion_used"] is True
    assert diagnostics["evidence_paths"]
