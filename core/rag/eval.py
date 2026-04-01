from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.config import Config

from .embeddings import EmbeddingService
from .indexer import ChromaVectorStore
from .retriever import CodeRetriever


@dataclass
class EvalCase:
    query: str
    expected_paths: set[str]
    case_type: str


@dataclass
class EvalMetrics:
    hit1: float
    hit3: float
    hit5: float
    mrr: float
    chain_recall: float
    security_fp_rate: float
    p95_latency_ms: float
    total_cases: int
    chain_cases: int
    security_cases: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "hit1": round(self.hit1, 4),
            "hit3": round(self.hit3, 4),
            "hit5": round(self.hit5, 4),
            "mrr": round(self.mrr, 4),
            "chain_recall": round(self.chain_recall, 4),
            "security_fp_rate": round(self.security_fp_rate, 4),
            "p95_latency_ms": round(self.p95_latency_ms, 2),
            "total_cases": self.total_cases,
            "chain_cases": self.chain_cases,
            "security_cases": self.security_cases,
        }


def _metadata_list(metadata: dict[str, Any], key: str) -> list[str]:
    value = metadata.get(key)
    if isinstance(value, list):
        return [str(item) for item in value if str(item).strip()]
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, list):
            return [str(item) for item in parsed if str(item).strip()]
        return [text]
    return []


def _build_eval_cases(
    metadatas: list[dict[str, Any]],
    *,
    max_cases: int,
    max_chain_cases: int,
) -> list[EvalCase]:
    cases: list[EvalCase] = []
    seen_paths: set[str] = set()
    for metadata in metadatas:
        path = str(metadata.get("file_path") or "")
        if not path or path in seen_paths:
            continue
        seen_paths.add(path)
        name = str(metadata.get("name") or "").strip()
        if name:
            cases.append(EvalCase(query=f"function definition {name}", expected_paths={path}, case_type="function"))
        basename = Path(path).stem
        if basename:
            cases.append(EvalCase(query=f"code in file {basename}", expected_paths={path}, case_type="file"))
        if len(cases) >= max_cases:
            break

    security_cases = _build_security_cases(metadatas)
    chain_cases = _build_chain_cases(metadatas, max_cases=max_chain_cases)
    merged = cases + security_cases + chain_cases
    return merged[: max_cases + len(security_cases) + len(chain_cases)]


def _load_cases_from_file(cases_file: str) -> list[EvalCase]:
    raw = json.loads(Path(cases_file).read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError("cases_file 必须是数组 JSON。")
    cases: list[EvalCase] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        query = str(item.get("query") or "").strip()
        if not query:
            continue
        expected_raw = item.get("expected_paths")
        expected_paths: set[str] = set()
        if isinstance(expected_raw, list):
            expected_paths = {str(path).strip() for path in expected_raw if str(path).strip()}
        elif isinstance(expected_raw, str) and expected_raw.strip():
            expected_paths = {expected_raw.strip()}
        if not expected_paths:
            continue
        case_type = str(item.get("case_type") or "custom").strip() or "custom"
        cases.append(EvalCase(query=query, expected_paths=expected_paths, case_type=case_type))
    if not cases:
        raise ValueError("cases_file 中没有可用样本。")
    return cases


def _build_security_cases(metadatas: list[dict[str, Any]]) -> list[EvalCase]:
    tag_map = {
        "sql_injection": {"sql_execute", "sql_concat"},
        "command_injection": {"command_exec", "os_system", "exec", "runtime_exec"},
        "ssrf": {"http_request", "http_client", "network_io"},
        "deserialization": {"pickle", "yaml_load", "deserialization"},
        "auth_bypass": {"auth_related", "auth_logic"},
    }
    index: dict[str, set[str]] = {key: set() for key in tag_map}
    for metadata in metadatas:
        path = str(metadata.get("file_path") or "")
        if not path:
            continue
        indicators = {item.lower() for item in _metadata_list(metadata, "security_indicators")}
        semantic_tags = {item.lower() for item in _metadata_list(metadata, "semantic_security_tags")}
        merged = indicators | semantic_tags
        for vuln, tags in tag_map.items():
            if merged & tags:
                index[vuln].add(path)
    cases: list[EvalCase] = []
    for vuln, paths in index.items():
        if paths:
            cases.append(
                EvalCase(
                    query=f"find possible {vuln.replace('_', ' ')}",
                    expected_paths=paths,
                    case_type=f"security:{vuln}",
                )
            )
    return cases


def _build_chain_cases(metadatas: list[dict[str, Any]], *, max_cases: int) -> list[EvalCase]:
    definition_index: dict[str, list[dict[str, Any]]] = {}
    for metadata in metadatas:
        for symbol in _metadata_list(metadata, "definitions") + _metadata_list(metadata, "name"):
            key = symbol.strip().lower()
            if key:
                definition_index.setdefault(key, []).append(metadata)
    sink_tags = {"sql_execute", "sql_concat", "command_exec", "os_system", "file_open", "runtime_exec"}
    chain_cases: list[EvalCase] = []
    for metadata in metadatas:
        source_path = str(metadata.get("file_path") or "")
        if not source_path:
            continue
        calls = [item.strip().lower() for item in _metadata_list(metadata, "calls") if item.strip()]
        if not calls:
            continue
        for call in calls[:8]:
            callees = definition_index.get(call, [])
            for callee in callees:
                callee_path = str(callee.get("file_path") or "")
                if not callee_path:
                    continue
                indicators = {item.lower() for item in _metadata_list(callee, "security_indicators")}
                semantic_tags = {item.lower() for item in _metadata_list(callee, "semantic_security_tags")}
                if not ((indicators | semantic_tags) & sink_tags):
                    continue
                chain_cases.append(
                    EvalCase(
                        query=f"user input reaches sink {call}",
                        expected_paths={source_path, callee_path},
                        case_type="chain",
                    )
                )
                if len(chain_cases) >= max_cases:
                    return chain_cases
    return chain_cases


def _rank_hit(expected_paths: set[str], ranked_paths: list[str], at: int) -> bool:
    top = ranked_paths[:at]
    return any(path in expected_paths for path in top)


def _mrr_score(expected_paths: set[str], ranked_paths: list[str]) -> float:
    for rank, path in enumerate(ranked_paths, start=1):
        if path in expected_paths:
            return 1.0 / rank
    return 0.0


async def _evaluate(retriever: CodeRetriever, cases: list[EvalCase], *, top_k: int) -> EvalMetrics:
    hit1_values: list[int] = []
    hit3_values: list[int] = []
    hit5_values: list[int] = []
    mrr_values: list[float] = []
    chain_values: list[int] = []
    security_fp_values: list[float] = []
    latencies_ms: list[float] = []

    for case in cases:
        start = time.perf_counter()
        results = await retriever.retrieve(query=case.query, top_k=top_k)
        latencies_ms.append((time.perf_counter() - start) * 1000.0)
        ranked_paths = [item.file_path for item in results]
        hit1_values.append(1 if _rank_hit(case.expected_paths, ranked_paths, 1) else 0)
        hit3_values.append(1 if _rank_hit(case.expected_paths, ranked_paths, 3) else 0)
        hit5_values.append(1 if _rank_hit(case.expected_paths, ranked_paths, 5) else 0)
        mrr_values.append(_mrr_score(case.expected_paths, ranked_paths))

        if case.case_type == "chain":
            expected = case.expected_paths
            top = set(ranked_paths[:top_k])
            chain_values.append(1 if expected.issubset(top) else 0)

        if case.case_type.startswith("security:"):
            if not ranked_paths:
                security_fp_values.append(1.0)
            else:
                true_positive = sum(1 for path in ranked_paths if path in case.expected_paths)
                precision = true_positive / max(1, len(ranked_paths))
                security_fp_values.append(1.0 - precision)

    sorted_latencies = sorted(latencies_ms)
    if sorted_latencies:
        index = min(len(sorted_latencies) - 1, int(len(sorted_latencies) * 0.95))
        p95_latency_ms = sorted_latencies[index]
    else:
        p95_latency_ms = 0.0

    return EvalMetrics(
        hit1=statistics.mean(hit1_values) if hit1_values else 0.0,
        hit3=statistics.mean(hit3_values) if hit3_values else 0.0,
        hit5=statistics.mean(hit5_values) if hit5_values else 0.0,
        mrr=statistics.mean(mrr_values) if mrr_values else 0.0,
        chain_recall=statistics.mean(chain_values) if chain_values else 0.0,
        security_fp_rate=statistics.mean(security_fp_values) if security_fp_values else 0.0,
        p95_latency_ms=p95_latency_ms,
        total_cases=len(cases),
        chain_cases=len(chain_values),
        security_cases=len(security_fp_values),
    )


def _resolve_api_key() -> str | None:
    return Config.get("embedding_api_key") or Config.get("llm_api_key")


def _resolve_base_url() -> str | None:
    return Config.get("embedding_base_url") or Config.get("llm_api_base") or Config.get("openai_api_base")


def _format_improvement(before: float, after: float) -> str:
    if before == 0:
        return "n/a" if after == 0 else "+inf"
    diff = (after - before) / before * 100.0
    return f"{diff:+.2f}%"


async def run_eval(args: argparse.Namespace) -> dict[str, Any]:
    vector_store = ChromaVectorStore(
        collection_name=args.collection_name,
        persist_directory=args.persist_directory,
    )
    await vector_store.initialize()
    collection = getattr(vector_store, "_collection", None)
    if collection is None:
        raise RuntimeError("RAG collection 未初始化，无法评测。")
    raw = await asyncio.to_thread(collection.get, include=["metadatas"])
    metadatas_raw = raw.get("metadatas", []) or []
    metadatas: list[dict[str, Any]] = [item for item in metadatas_raw if isinstance(item, dict)]
    if not metadatas:
        raise RuntimeError("索引中没有元数据，无法构建评测集。")

    if args.cases_file:
        cases = _load_cases_from_file(args.cases_file)
    else:
        cases = _build_eval_cases(
            metadatas,
            max_cases=args.max_cases,
            max_chain_cases=args.max_chain_cases,
        )
    if not cases:
        raise RuntimeError("未能构造评测样本，请先完成索引构建。")

    provider = (Config.get("embedding_provider") or "openai").lower()
    model = Config.get("embedding_model") or "text-embedding-3-small"
    embedding_service = EmbeddingService(
        provider=provider,
        model=model,
        api_key=_resolve_api_key(),
        base_url=_resolve_base_url(),
    )

    baseline = CodeRetriever(
        collection_name=args.collection_name,
        embedding_service=embedding_service,
        vector_store=vector_store,
        backend="vector",
        hybrid_retrieval_enabled=False,
        relationship_expansion_enabled=False,
        rrf_k=args.rrf_k,
        relation_seed_top_n=args.relation_seed_top_n,
        relation_max_neighbors=args.relation_max_neighbors,
    )
    improved = CodeRetriever(
        collection_name=args.collection_name,
        embedding_service=embedding_service,
        vector_store=vector_store,
        backend="vector",
        hybrid_retrieval_enabled=True,
        relationship_expansion_enabled=True,
        rrf_k=args.rrf_k,
        relation_seed_top_n=args.relation_seed_top_n,
        relation_max_neighbors=args.relation_max_neighbors,
    )

    baseline_metrics = await _evaluate(baseline, cases, top_k=args.top_k)
    improved_metrics = await _evaluate(improved, cases, top_k=args.top_k)

    report = {
        "collection_name": args.collection_name,
        "persist_directory": args.persist_directory,
        "case_count": len(cases),
        "baseline": baseline_metrics.to_dict(),
        "improved": improved_metrics.to_dict(),
        "delta": {
            "hit3": _format_improvement(baseline_metrics.hit3, improved_metrics.hit3),
            "chain_recall": _format_improvement(baseline_metrics.chain_recall, improved_metrics.chain_recall),
            "security_fp_rate": _format_improvement(
                baseline_metrics.security_fp_rate,
                improved_metrics.security_fp_rate,
            ),
            "p95_latency_ms": _format_improvement(
                baseline_metrics.p95_latency_ms,
                improved_metrics.p95_latency_ms,
            ),
        },
        "config": {
            "top_k": args.top_k,
            "rrf_k": args.rrf_k,
            "relation_seed_top_n": args.relation_seed_top_n,
            "relation_max_neighbors": args.relation_max_neighbors,
            "cases_file": args.cases_file,
        },
        "threshold_check": {
            "hit3_gte_20pct": (improved_metrics.hit3 - baseline_metrics.hit3) >= 0.2,
            "chain_recall_gte_25pct": (improved_metrics.chain_recall - baseline_metrics.chain_recall) >= 0.25,
            "security_fp_drop_gte_15pct": (
                baseline_metrics.security_fp_rate - improved_metrics.security_fp_rate
            ) >= 0.15,
            "p95_latency_growth_lte_30pct": (
                baseline_metrics.p95_latency_ms == 0.0
                or (
                    (improved_metrics.p95_latency_ms - baseline_metrics.p95_latency_ms)
                    / baseline_metrics.p95_latency_ms
                )
                <= 0.30
            ),
        },
    }
    return report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="RAG 检索能力轻量评测")
    parser.add_argument("--collection-name", required=True, help="Chroma collection 名称")
    parser.add_argument(
        "--persist-directory",
        required=True,
        help="RAG 持久化目录，例如 runtime_data/rag_cache/<project_key>",
    )
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--max-cases", type=int, default=120)
    parser.add_argument("--max-chain-cases", type=int, default=40)
    parser.add_argument("--rrf-k", type=int, default=60)
    parser.add_argument("--relation-seed-top-n", type=int, default=4)
    parser.add_argument("--relation-max-neighbors", type=int, default=16)
    parser.add_argument("--cases-file", default=None, help="固定评测集 JSON 文件路径")
    parser.add_argument("--output-json", default=None, help="输出 JSON 文件路径")
    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    report = asyncio.run(run_eval(args))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.output_json:
        output_path = Path(args.output_json)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"评测结果已写入: {output_path}")


if __name__ == "__main__":
    main()
