from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
from typing import Any

import httpx

from app.config import Config

from .splitter import ChunkType, CodeChunk


logger = logging.getLogger(__name__)


class CodeSemanticEnricher:
    def __init__(
        self,
        *,
        enabled: bool,
        llm_enabled: bool,
        llm_model: str | None,
        llm_base_url: str | None,
        llm_api_key: str | None,
        max_code_chars: int,
        batch_size: int,
    ) -> None:
        self.enabled = enabled
        self.llm_enabled = llm_enabled
        self.llm_model = llm_model or "gpt-4o-mini"
        self.llm_base_url = (llm_base_url or "https://api.openai.com/v1").rstrip("/")
        self.llm_api_key = llm_api_key
        self.max_code_chars = max(800, max_code_chars)
        self.batch_size = max(1, batch_size)

    @classmethod
    def from_config(cls) -> "CodeSemanticEnricher":
        return cls(
            enabled=_resolve_bool(Config.get("rag_semantic_enrichment_enabled"), True),
            llm_enabled=_resolve_bool(Config.get("rag_semantic_llm_enabled"), False),
            llm_model=Config.get("rag_semantic_llm_model") or Config.get("specter_llm"),
            llm_base_url=Config.get("rag_semantic_llm_base_url")
            or Config.get("llm_api_base")
            or Config.get("openai_api_base"),
            llm_api_key=Config.get("rag_semantic_llm_api_key") or Config.get("llm_api_key"),
            max_code_chars=_resolve_int(Config.get("rag_semantic_max_code_chars"), 4000, minimum=800),
            batch_size=_resolve_int(Config.get("rag_semantic_batch_size"), 12, minimum=1),
        )

    async def enrich_chunks(self, chunks: list[CodeChunk]) -> list[CodeChunk]:
        if not self.enabled or not chunks:
            return chunks
        eligible: list[CodeChunk] = [chunk for chunk in chunks if self._is_eligible(chunk)]
        if not eligible:
            return chunks
        if self.llm_enabled and self.llm_api_key:
            await self._enrich_with_llm(eligible)
        else:
            for chunk in eligible:
                summary, tags = self._heuristic_enrichment(chunk)
                self._apply(chunk, summary, tags, source="heuristic")
        return chunks

    @staticmethod
    def _is_eligible(chunk: CodeChunk) -> bool:
        return chunk.chunk_type in {
            ChunkType.FUNCTION,
            ChunkType.METHOD,
            ChunkType.CLASS,
            ChunkType.INTERFACE,
            ChunkType.STRUCT,
        }

    async def _enrich_with_llm(self, chunks: list[CodeChunk]) -> None:
        semaphore = asyncio.Semaphore(self.batch_size)

        async def worker(chunk: CodeChunk) -> None:
            async with semaphore:
                try:
                    summary, tags = await self._llm_enrich_chunk(chunk)
                    self._apply(chunk, summary, tags, source="llm")
                except Exception as exc:  # noqa: BLE001
                    logger.warning("RAG 语义增强降级到启发式: file=%s error=%s", chunk.file_path, exc)
                    summary, tags = self._heuristic_enrichment(chunk)
                    self._apply(chunk, summary, tags, source="heuristic_fallback")

        await asyncio.gather(*(worker(chunk) for chunk in chunks))

    async def _llm_enrich_chunk(self, chunk: CodeChunk) -> tuple[str, list[str]]:
        payload = {
            "model": self.llm_model,
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You enrich code chunks for security RAG indexing. "
                        "Return strict JSON with keys: "
                        "audit_summary (string, max 300 chars) and "
                        "security_tags (array of short snake_case tags, max 12)."
                    ),
                },
                {
                    "role": "user",
                    "content": self._build_llm_prompt(chunk),
                },
            ],
        }
        headers = {
            "Authorization": f"Bearer {self.llm_api_key}",
            "Content-Type": "application/json",
        }
        timeout_value = _resolve_int(Config.get("llm_timeout"), 300, minimum=10)
        timeout = httpx.Timeout(timeout_value)
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(
                f"{self.llm_base_url}/chat/completions",
                json=payload,
                headers=headers,
            )
            response.raise_for_status()
            data = response.json()
        content = (
            (((data.get("choices") or [{}])[0].get("message") or {}).get("content"))
            if isinstance(data, dict)
            else None
        )
        parsed = self._parse_json_response(content)
        summary = str(parsed.get("audit_summary") or "").strip()
        tags = self._normalize_tags(parsed.get("security_tags"))
        if not summary:
            heuristic_summary, heuristic_tags = self._heuristic_enrichment(chunk)
            summary = heuristic_summary
            if not tags:
                tags = heuristic_tags
        return summary[:300], tags[:12]

    def _build_llm_prompt(self, chunk: CodeChunk) -> str:
        code = chunk.content[: self.max_code_chars]
        return (
            f"file_path={chunk.file_path}\n"
            f"language={chunk.language}\n"
            f"chunk_type={chunk.chunk_type.value}\n"
            f"name={chunk.name or ''}\n"
            f"signature={chunk.signature or ''}\n"
            f"calls={','.join(chunk.calls[:12])}\n"
            f"imports={','.join(chunk.imports[:12])}\n"
            f"security_indicators={','.join(chunk.security_indicators[:12])}\n"
            "code:\n"
            f"{code}"
        )

    @staticmethod
    def _parse_json_response(content: Any) -> dict[str, Any]:
        if isinstance(content, dict):
            return content
        text = str(content or "").strip()
        if not text:
            return {}
        with contextlib.suppress(json.JSONDecodeError):
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                return parsed
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if not match:
            return {}
        with contextlib.suppress(json.JSONDecodeError):
            parsed = json.loads(match.group(0))
            if isinstance(parsed, dict):
                return parsed
        return {}

    @staticmethod
    def _normalize_tags(value: Any) -> list[str]:
        tags: list[str] = []
        candidates: list[str] = []
        if isinstance(value, list):
            candidates = [str(item) for item in value]
        elif isinstance(value, str):
            candidates = re.split(r"[,\s]+", value)
        seen: set[str] = set()
        for item in candidates:
            cleaned = re.sub(r"[^a-z0-9_]", "_", item.strip().lower())
            cleaned = re.sub(r"_+", "_", cleaned).strip("_")
            if not cleaned or cleaned in seen:
                continue
            seen.add(cleaned)
            tags.append(cleaned)
        return tags

    def _heuristic_enrichment(self, chunk: CodeChunk) -> tuple[str, list[str]]:
        tags: list[str] = []
        tags.extend(self._normalize_tags(chunk.security_indicators))
        joined_calls = " ".join(chunk.calls).lower()
        joined_imports = " ".join(chunk.imports).lower()
        if any(item in joined_calls for item in ("execute", "query", "raw")):
            tags.append("sql_risk")
        if any(item in joined_calls for item in ("exec", "system", "popen", "process")):
            tags.append("command_exec")
        if any(item in joined_calls for item in ("fetch", "request", "http")):
            tags.append("network_io")
        if any(item in joined_calls for item in ("load", "deserialize", "pickle", "yaml")):
            tags.append("deserialization")
        if any(item in joined_imports for item in ("auth", "jwt", "oauth", "session")):
            tags.append("auth_logic")
        if any(item in (chunk.signature or "").lower() for item in ("password", "token", "secret")):
            tags.append("credential_handling")
        tags = self._normalize_tags(tags)[:12]
        summary = self._build_heuristic_summary(chunk, tags)
        return summary, tags

    @staticmethod
    def _build_heuristic_summary(chunk: CodeChunk, tags: list[str]) -> str:
        subject = chunk.name or chunk.signature or chunk.chunk_type.value
        calls = ", ".join(chunk.calls[:6]) if chunk.calls else "none"
        imports = ", ".join(chunk.imports[:6]) if chunk.imports else "none"
        tag_text = ", ".join(tags[:6]) if tags else "none"
        return (
            f"{chunk.chunk_type.value} {subject} in {chunk.file_path} "
            f"calls [{calls}] and imports [{imports}]. Security tags: [{tag_text}]."
        )[:300]

    @staticmethod
    def _apply(chunk: CodeChunk, summary: str, tags: list[str], *, source: str) -> None:
        safe_summary = summary.strip()[:300]
        normalized_tags = [tag for tag in CodeSemanticEnricher._normalize_tags(tags) if tag][:12]
        if not safe_summary:
            safe_summary = f"{chunk.chunk_type.value} in {chunk.file_path}."
        chunk.metadata["audit_summary"] = safe_summary
        chunk.metadata["semantic_security_tags"] = normalized_tags
        chunk.metadata["security_tags_text"] = ", ".join(normalized_tags)
        chunk.metadata["semantic_enriched_by"] = source


def _resolve_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    return default


def _resolve_int(value: str | None, default: int, *, minimum: int = 1) -> int:
    if value is None or value == "":
        return default
    try:
        parsed = int(value)
    except ValueError:
        return default
    return max(minimum, parsed)
