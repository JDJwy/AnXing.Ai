from __future__ import annotations

import pytest

from core.capability_hub.knowledge.retrieval import retrieval_actions
from core.rag.retriever import RetrievalResult


class _FakeRetriever:
    async def retrieve(self, query: str, top_k: int, filter_file_path=None, filter_language=None):  # noqa: ANN001
        _ = (query, top_k, filter_file_path, filter_language)
        return [
            RetrievalResult(
                chunk_id="chunk-1",
                content="cursor.execute(sql)",
                file_path="/workspace/repo.py",
                language="python",
                chunk_type="function",
                line_start=10,
                line_end=20,
                score=0.82,
                name="save_db",
                security_indicators=["sql_execute"],
                evidence_paths=["seed:/workspace/api.py:1-9 -> source_to_sink:save_db"],
                metadata={"graph_hops": 1},
            )
        ]

    async def retrieve_security_related(self, vulnerability_type: str, top_k: int):  # noqa: ANN001
        return await self.retrieve(vulnerability_type, top_k)

    def summarize_results(self, results):  # noqa: ANN001
        _ = results
        return {
            "graph_expansion_used": True,
            "evidence_paths": ["seed:/workspace/api.py:1-9 -> source_to_sink:save_db"],
        }


@pytest.mark.asyncio
async def test_rag_query_payload_contains_graph_fields(monkeypatch) -> None:
    async def _fake_get_retriever_or_error():  # noqa: ANN202
        return _FakeRetriever(), None, {}

    monkeypatch.setattr(retrieval_actions, "_get_retriever_or_error", _fake_get_retriever_or_error)
    payload = await retrieval_actions.rag_query(None, query="find sql injection path", top_k=5)
    assert payload["graph_expansion_used"] is True
    assert payload["evidence_paths"]
    assert payload["intent"] == "sqli"


@pytest.mark.asyncio
async def test_security_search_payload_contains_graph_fields(monkeypatch) -> None:
    async def _fake_get_retriever_or_error():  # noqa: ANN202
        return _FakeRetriever(), None, {}

    monkeypatch.setattr(retrieval_actions, "_get_retriever_or_error", _fake_get_retriever_or_error)
    payload = await retrieval_actions.security_search(None, vulnerability_type="auth_bypass", top_k=5)
    assert payload["graph_expansion_used"] is True
    assert payload["evidence_paths"]
    assert payload["intent"] == "auth"
