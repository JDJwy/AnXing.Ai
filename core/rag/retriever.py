from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
from dataclasses import dataclass, field
from typing import Any

from .embeddings import EmbeddingService
from .indexer import ChromaVectorStore, VectorStore


logger = logging.getLogger(__name__)


@dataclass
class RetrievalResult:
    chunk_id: str
    content: str
    file_path: str
    language: str
    chunk_type: str
    line_start: int
    line_end: int
    score: float
    name: str | None = None
    parent_name: str | None = None
    signature: str | None = None
    security_indicators: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "chunk_id": self.chunk_id,
            "file_path": self.file_path,
            "language": self.language,
            "chunk_type": self.chunk_type,
            "line_start": self.line_start,
            "line_end": self.line_end,
            "score": self.score,
            "name": self.name,
            "parent_name": self.parent_name,
            "signature": self.signature,
            "security_indicators": self.security_indicators,
            "content": self.content,
        }


class CodeRetriever:
    def __init__(
        self,
        collection_name: str,
        embedding_service: EmbeddingService | None = None,
        vector_store: VectorStore | None = None,
        persist_directory: str | None = None,
        api_key: str | None = None,
    ) -> None:
        self.collection_name = collection_name
        self._provided_embedding_service = embedding_service
        self.embedding_service = embedding_service
        self._api_key = api_key
        if vector_store is not None:
            self.vector_store = vector_store
        else:
            self.vector_store = ChromaVectorStore(
                collection_name=collection_name,
                persist_directory=persist_directory,
            )
        self._initialized = False

    async def initialize(self) -> None:
        if self._initialized:
            return
        await self.vector_store.initialize()
        stored = self.vector_store.get_embedding_config()
        if stored.get("provider") and stored.get("model"):
            current_provider = getattr(self.embedding_service, "provider", None)
            current_model = getattr(self.embedding_service, "model", None)
            if (
                current_provider != stored.get("provider")
                or current_model != stored.get("model")
            ):
                api_key = self._api_key
                if api_key is None and self._provided_embedding_service is not None:
                    api_key = getattr(self._provided_embedding_service, "api_key", None)
                self.embedding_service = EmbeddingService(
                    provider=stored.get("provider"),
                    model=stored.get("model"),
                    api_key=api_key,
                    base_url=stored.get("base_url"),
                )
        if self.embedding_service is None:
            self.embedding_service = EmbeddingService()
        self._initialized = True

    async def evaluate_rag_health(self, sample_size: int = 200) -> dict[str, Any]:
        """
        Evaluate retrieval quality with vector statistics and smoke tests.

        Returns:
            dict with status in {healthy,degraded,disabled} and metrics.
        """
        await self.initialize()
        chunk_count = await self.vector_store.get_count()
        if chunk_count <= 0:
            return {
                "status": "disabled",
                "chunk_count": 0,
                "zero_ratio": 1.0,
                "unique_ratio": 0.0,
                "avg_norm": 0.0,
                "smoke_pass_rate": 0.0,
                "smoke_hit1_rate": 0.0,
                "smoke_hit3_rate": 0.0,
                "smoke_hit5_rate": 0.0,
                "smoke_total": 0,
                "smoke_passed": 0,
                "smoke_top_k": 5,
                "reason": "empty_index",
                "recommendation": "disable_rag_tools",
            }

        sample = await self._peek_collection(min(sample_size, chunk_count))
        embeddings = sample.get("embeddings", [])
        metadatas = sample.get("metadatas", [])

        zero_ratio, unique_ratio, avg_norm = self._vector_quality_metrics(embeddings)
        try:
            smoke = await self._run_smoke_tests(metadatas, top_k=5, max_cases=30)
        except Exception as exc:  # noqa: BLE001
            logger.warning("RAG 健康检查 smoke 测试异常，按失败处理: %s", exc)
            smoke = {
                "pass_rate": 0.0,
                "hit1_rate": 0.0,
                "hit3_rate": 0.0,
                "hit5_rate": 0.0,
                "total": 0,
                "passed": 0,
                "hit1_passed": 0,
                "hit3_passed": 0,
                "hit5_passed": 0,
                "top_k": 5,
                "details": [],
                "error": str(exc),
            }
        smoke_hit3_rate = smoke.get("hit3_rate", smoke.get("pass_rate", 0.0))

        status = self._classify_rag_health(
            zero_ratio=zero_ratio,
            smoke_hit3_rate=smoke_hit3_rate,
            chunk_count=chunk_count,
        )
        recommendation = {
            "healthy": "force_rag",
            "degraded": "prefer_non_rag_after_cross_check",
            "disabled": "disable_rag_tools",
        }[status]
        return {
            "status": status,
            "chunk_count": chunk_count,
            "zero_ratio": zero_ratio,
            "unique_ratio": unique_ratio,
            "avg_norm": avg_norm,
            # Backward compatible field: use Hit@3 as smoke pass rate.
            "smoke_pass_rate": smoke_hit3_rate,
            "smoke_hit1_rate": smoke.get("hit1_rate", 0.0),
            "smoke_hit3_rate": smoke_hit3_rate,
            "smoke_hit5_rate": smoke.get("hit5_rate", 0.0),
            "smoke_top_k": smoke.get("top_k", 5),
            "smoke_total": smoke["total"],
            "smoke_passed": smoke["passed"],
            "smoke_hit1_passed": smoke.get("hit1_passed", 0),
            "smoke_hit3_passed": smoke.get("hit3_passed", smoke.get("passed", 0)),
            "smoke_hit5_passed": smoke.get("hit5_passed", 0),
            "smoke_details": smoke["details"],
            "smoke_error": smoke.get("error"),
            "recommendation": recommendation,
        }

    async def _peek_collection(self, limit: int) -> dict[str, Any]:
        if limit <= 0:
            return {"embeddings": [], "metadatas": []}
        collection = getattr(self.vector_store, "_collection", None)
        if collection is None:
            return {"embeddings": [], "metadatas": []}
        try:
            return await asyncio.to_thread(collection.peek, limit=limit)
        except Exception as exc:  # noqa: BLE001
            logger.warning("RAG 健康检查读取样本失败: %s", exc)
            return {"embeddings": [], "metadatas": []}

    @staticmethod
    def _vector_quality_metrics(embeddings: Any) -> tuple[float, float, float]:
        if embeddings is None:
            return 1.0, 0.0, 0.0
        try:
            total = len(embeddings)
        except TypeError:
            return 1.0, 0.0, 0.0
        if total == 0:
            return 1.0, 0.0, 0.0
        norms: list[float] = []
        zero_count = 0
        fingerprints: set[str] = set()
        for vector in embeddings:
            norm = math.sqrt(sum(value * value for value in vector))
            norms.append(norm)
            if norm < 1e-8:
                zero_count += 1
            # Round to reduce tiny floating noise when estimating uniqueness.
            rounded = ",".join(f"{value:.6f}" for value in vector[:64])
            fingerprints.add(rounded)
        zero_ratio = zero_count / total
        unique_ratio = len(fingerprints) / total
        avg_norm = sum(norms) / total
        return zero_ratio, unique_ratio, avg_norm

    async def _run_smoke_tests(
        self,
        metadatas: list[dict[str, Any]],
        top_k: int = 5,
        max_cases: int = 30,
    ) -> dict[str, Any]:
        cases = self._build_smoke_cases(metadatas, max_cases=max_cases)
        if not cases:
            return {
                "pass_rate": 0.0,
                "hit1_rate": 0.0,
                "hit3_rate": 0.0,
                "hit5_rate": 0.0,
                "total": 0,
                "passed": 0,
                "hit1_passed": 0,
                "hit3_passed": 0,
                "hit5_passed": 0,
                "top_k": top_k,
                "details": [],
            }

        details: list[dict[str, Any]] = []
        hit1_passed = 0
        hit3_passed = 0
        hit5_passed = 0
        for case in cases:
            query = case["query"]
            expected_path = case["expected_path"]
            smoke_error = None
            try:
                results = await self.retrieve(query=query, top_k=top_k)
                top_paths = [result.file_path for result in results]
                top_scores = [result.score for result in results]
                matched_rank = self._first_match_rank(expected_path, top_paths)
            except Exception as exc:  # noqa: BLE001
                # Health check should be robust: retrieval errors count as misses instead of aborting build.
                logger.warning("RAG smoke 查询失败，按 miss 处理: query=%s error=%s", query, exc)
                results = []
                top_paths = []
                top_scores = []
                matched_rank = None
                smoke_error = str(exc)
            hit1 = matched_rank == 1
            hit3 = matched_rank is not None and matched_rank <= min(3, top_k)
            hit5 = matched_rank is not None and matched_rank <= min(5, top_k)
            if hit1:
                hit1_passed += 1
            if hit3:
                hit3_passed += 1
            if hit5:
                hit5_passed += 1
            details.append(
                {
                    "query": query,
                    "expected_path": expected_path,
                    "top_path": top_paths[0] if top_paths else "",
                    "top_paths": top_paths,
                    "top_scores": top_scores,
                    "matched_rank": matched_rank,
                    "hit_at_1": hit1,
                    "hit_at_3": hit3,
                    "hit_at_5": hit5,
                    "error": smoke_error,
                }
            )

        total = len(cases)
        hit1_rate = hit1_passed / total if total else 0.0
        hit3_rate = hit3_passed / total if total else 0.0
        hit5_rate = hit5_passed / total if total else 0.0
        return {
            # Backward compatibility: smoke pass rate now equals Hit@3.
            "pass_rate": hit3_rate,
            "hit1_rate": hit1_rate,
            "hit3_rate": hit3_rate,
            "hit5_rate": hit5_rate,
            "total": total,
            "passed": hit3_passed,
            "hit1_passed": hit1_passed,
            "hit3_passed": hit3_passed,
            "hit5_passed": hit5_passed,
            "top_k": top_k,
            "details": details,
        }

    @staticmethod
    def _build_smoke_cases(
        metadatas: list[dict[str, Any]],
        max_cases: int = 30,
    ) -> list[dict[str, str]]:
        buckets: dict[tuple[str, str], list[dict[str, str]]] = {}
        seen_paths: set[str] = set()
        for metadata in metadatas:
            path = str(metadata.get("file_path") or "")
            if not path or path in seen_paths:
                continue
            seen_paths.add(path)

            name = str(metadata.get("name") or "").strip()
            if name:
                query = f"function definition {name}"
            else:
                basename = os.path.splitext(os.path.basename(path))[0]
                if not basename:
                    continue
                query = f"code in file {basename}"

            language = str(metadata.get("language") or "unknown").strip().lower() or "unknown"
            extension = os.path.splitext(path)[1].lower() or "<none>"
            bucket_key = (language, extension)
            if bucket_key not in buckets:
                buckets[bucket_key] = []
            buckets[bucket_key].append({"query": query, "expected_path": path})

        if not buckets:
            return []

        # Stratified round-robin sampling across language/filetype buckets.
        ordered_keys = sorted(buckets.keys())
        cases: list[dict[str, str]] = []
        offset = 0
        while len(cases) < max_cases:
            progressed = False
            for key in ordered_keys:
                bucket = buckets[key]
                if offset >= len(bucket):
                    continue
                cases.append(bucket[offset])
                progressed = True
                if len(cases) >= max_cases:
                    break
            if not progressed:
                break
            offset += 1
        return cases

    @staticmethod
    def _classify_rag_health(
        zero_ratio: float,
        smoke_hit3_rate: float,
        chunk_count: int,
    ) -> str:
        if chunk_count == 0 or zero_ratio >= 0.8 or smoke_hit3_rate < 0.2:
            return "disabled"
        if zero_ratio < 0.05 and smoke_hit3_rate >= 0.4:
            return "healthy"
        return "degraded"

    @staticmethod
    def _first_match_rank(expected_path: str, candidate_paths: list[str]) -> int | None:
        for rank, candidate in enumerate(candidate_paths, start=1):
            if CodeRetriever._path_matches_expected(expected_path, candidate):
                return rank
        return None

    @staticmethod
    def _path_matches_expected(expected_path: str, candidate_path: str) -> bool:
        if not candidate_path:
            return False
        if candidate_path == expected_path:
            return True
        return os.path.basename(expected_path) in candidate_path

    async def retrieve(
        self,
        query: str,
        top_k: int = 10,
        filter_file_path: str | None = None,
        filter_language: str | None = None,
        filter_chunk_type: str | None = None,
        min_score: float = 0.0,
    ) -> list[RetrievalResult]:
        await self.initialize()
        if self.embedding_service is None:
            return []
        query_embedding = await self.embedding_service.embed(query)
        where: dict[str, Any] = {}
        if filter_file_path:
            where["file_path"] = filter_file_path
        if filter_language:
            where["language"] = filter_language
        if filter_chunk_type:
            where["chunk_type"] = filter_chunk_type
        raw = await self.vector_store.query(
            query_embedding=query_embedding,
            n_results=max(top_k * 2, top_k),
            where=where or None,
        )

        results: list[RetrievalResult] = []
        for chunk_id, document, metadata, distance in zip(
            raw["ids"],
            raw["documents"],
            raw["metadatas"],
            raw["distances"],
        ):
            score = 1.0 - float(distance)
            if score < min_score:
                continue
            security_indicators = metadata.get("security_indicators", [])
            if isinstance(security_indicators, str):
                try:
                    security_indicators = json.loads(security_indicators)
                except json.JSONDecodeError:
                    security_indicators = []
            results.append(
                RetrievalResult(
                    chunk_id=chunk_id,
                    content=document,
                    file_path=metadata.get("file_path", ""),
                    language=metadata.get("language", "text"),
                    chunk_type=metadata.get("chunk_type", "unknown"),
                    line_start=int(metadata.get("line_start", 0) or 0),
                    line_end=int(metadata.get("line_end", 0) or 0),
                    score=score,
                    name=metadata.get("name"),
                    parent_name=metadata.get("parent_name"),
                    signature=metadata.get("signature"),
                    security_indicators=list(security_indicators) if isinstance(security_indicators, list) else [],
                    metadata=metadata,
                )
            )

        results.sort(
            key=lambda item: (item.score, len(item.security_indicators)),
            reverse=True,
        )
        return results[:top_k]

    async def retrieve_security_related(
        self,
        vulnerability_type: str | None = None,
        top_k: int = 20,
    ) -> list[RetrievalResult]:
        queries = {
            "sql_injection": "database query execute sql user input string concat orm raw query",
            "xss": "html template render user input dom sink innerHTML output escaping",
            "command_injection": "system shell exec command subprocess popen user input",
            "path_traversal": "file path open read write user input traversal",
            "ssrf": "http client url fetch request user controlled target",
            "deserialization": "pickle yaml deserialize object binary formatter object input",
            "auth_bypass": "authentication authorization jwt session password token middleware",
            "hardcoded_secret": "password secret token api key credential private key",
            "buffer_overflow": "unsafe memory copy strcpy sprintf gets buffer stack heap",
            "format_string": "printf format string uncontrolled specifier snprintf sprintf",
            "integer_overflow": "integer overflow size calculation allocation arithmetic wraparound",
            "use_after_free": "free delete dangling pointer memory lifetime heap object reuse",
        }
        query = queries.get(vulnerability_type or "", "security sensitive sink dangerous code user input")
        results = await self.retrieve(query=query, top_k=top_k * 2)
        prioritized: list[RetrievalResult] = []
        matched: list[RetrievalResult] = []
        needle = (vulnerability_type or "").replace("_", "")
        for result in results:
            indicators = " ".join(result.security_indicators).replace("_", "")
            text = f"{result.content}\n{result.signature or ''}".lower().replace("_", "")
            if needle and (needle in indicators or needle in text):
                matched.append(result)
            elif result.security_indicators:
                prioritized.append(result)
        merged = matched + prioritized + [r for r in results if r not in matched and r not in prioritized]
        return merged[:top_k]

    async def retrieve_function_context(
        self,
        function_name: str,
        file_path: str | None = None,
        include_callers: bool = True,
        include_callees: bool = True,
        top_k: int = 10,
    ) -> dict[str, list[RetrievalResult]]:
        context = {"definition": [], "callers": [], "callees": []}
        definitions = await self.retrieve(
            query=f"function definition {function_name}",
            top_k=5,
            filter_file_path=file_path,
        )
        for result in definitions:
            if result.name == function_name or re.search(
                rf"\b{re.escape(function_name)}\b", result.content
            ):
                context["definition"].append(result)

        if include_callers:
            callers = await self.retrieve(
                query=f"calls {function_name} invoke {function_name}",
                top_k=top_k,
            )
            for result in callers:
                if re.search(rf"\b{re.escape(function_name)}\s*\(", result.content):
                    if result not in context["definition"]:
                        context["callers"].append(result)

        if include_callees and context["definition"]:
            seen_chunk_ids: set[str] = set()
            for definition in context["definition"]:
                calls = re.findall(r"\b([A-Za-z_]\w*(?:::\w+)*)\s*\(", definition.content)
                for call_name in list(dict.fromkeys(calls))[:8]:
                    if call_name == function_name:
                        continue
                    callees = await self.retrieve(
                        query=f"function definition {call_name}",
                        top_k=2,
                    )
                    for callee in callees:
                        if callee.chunk_id not in seen_chunk_ids:
                            seen_chunk_ids.add(callee.chunk_id)
                            context["callees"].append(callee)

        return context

    async def retrieve_route_to_handler(
        self,
        route_hint: str,
        top_k: int = 10,
    ) -> list[RetrievalResult]:
        query = (
            f"route endpoint handler controller {route_hint} "
            "http get post put delete router path operation"
        )
        return await self.retrieve(query=query, top_k=top_k)

    async def retrieve_sink_reachability(
        self,
        sink_hint: str,
        top_k: int = 10,
    ) -> list[RetrievalResult]:
        query = (
            f"user input reaches sink {sink_hint} source validation sanitizer "
            "dangerous function data flow"
        )
        return await self.retrieve(query=query, top_k=top_k)

    async def get_count(self) -> int:
        await self.initialize()
        return await self.vector_store.get_count()

    def get_collection_embedding_config(self) -> dict[str, Any]:
        return self.vector_store.get_embedding_config()

    async def infer_collection_embedding_config(self) -> dict[str, Any]:
        await self.initialize()
        config = self.vector_store.get_embedding_config()
        if config:
            return config
        count = await self.vector_store.get_count()
        if count <= 0 or not hasattr(self.vector_store, "_collection"):
            return {}
        collection = getattr(self.vector_store, "_collection", None)
        if collection is None:
            return {}
        try:
            sample = await asyncio.to_thread(collection.peek, limit=1)
        except Exception:  # noqa: BLE001
            return {}
        embeddings = sample.get("embeddings")
        if embeddings is None:
            return {}
        try:
            if len(embeddings) == 0:
                return {}
        except TypeError:
            return {}
        dimension = len(embeddings[0])
        guessed = {
            1536: {"provider": "openai", "model": "text-embedding-3-small"},
            3072: {"provider": "openai", "model": "text-embedding-3-large"},
            1024: {"provider": "huggingface", "model": "BAAI/bge-m3"},
            768: {"provider": "ollama", "model": "nomic-embed-text"},
            512: {"provider": "jina", "model": "jina-embeddings-v2-small-en"},
            384: {"provider": "huggingface", "model": "sentence-transformers/all-MiniLM-L6-v2"},
        }.get(dimension, {})
        if guessed:
            guessed["dimension"] = dimension
        return guessed
