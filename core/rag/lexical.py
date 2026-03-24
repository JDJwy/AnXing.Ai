from __future__ import annotations

import asyncio
import logging
import math
import os
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .indexer import EXCLUDE_DIRS, EXCLUDE_FILES, TEXT_EXTENSIONS, SourceMapping
from .splitter import CodeChunk, CodeSplitter


logger = logging.getLogger(__name__)


TOKEN_PATTERN = re.compile(r"[A-Za-z_][A-Za-z0-9_]{1,63}")


@dataclass
class LexicalDocument:
    chunk_id: str
    content: str
    metadata: dict[str, Any]
    tokens: Counter[str]
    length: int


def tokenize(text: str) -> list[str]:
    return [match.group(0).lower() for match in TOKEN_PATTERN.finditer(text)]


def _collect_mapped_files(mappings: list[SourceMapping]) -> list[tuple[str, str]]:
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


async def build_lexical_documents(
    mappings: list[SourceMapping],
    *,
    splitter: CodeSplitter | None = None,
    max_file_chars: int = 750000,
) -> list[LexicalDocument]:
    splitter = splitter or CodeSplitter()
    documents: list[LexicalDocument] = []
    file_entries = _collect_mapped_files(mappings)
    for source_path, display_path in file_entries:
        try:
            content = await asyncio.to_thread(_read_file_sync, source_path)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Lexical fallback: read file failed %s: %s", display_path, exc)
            continue
        if not content.strip():
            continue
        chunk_content = content[:max_file_chars] if len(content) > max_file_chars else content
        try:
            chunks = await splitter.split_file_async(chunk_content, display_path)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Lexical fallback: split file failed %s: %s", display_path, exc)
            continue
        for chunk in chunks:
            tokens = _chunk_tokens(chunk)
            documents.append(
                LexicalDocument(
                    chunk_id=chunk.id,
                    content=chunk.content,
                    metadata=chunk.to_dict(),
                    tokens=tokens,
                    length=max(1, sum(tokens.values())),
                )
            )
    return documents


def _chunk_tokens(chunk: CodeChunk) -> Counter[str]:
    searchable = [
        chunk.content,
        chunk.name or "",
        chunk.signature or "",
        chunk.file_path,
        " ".join(chunk.security_indicators),
    ]
    return Counter(tokenize("\n".join(searchable)))


def _read_file_sync(file_path: str) -> str:
    with open(file_path, encoding="utf-8", errors="ignore") as handle:
        return handle.read()


class LexicalSearcher:
    def __init__(self, documents: list[LexicalDocument]) -> None:
        self.documents = documents
        self.doc_count = len(documents)
        self.avg_len = (
            sum(document.length for document in documents) / self.doc_count
            if self.doc_count > 0
            else 1.0
        )
        self._df: Counter[str] = Counter()
        for document in documents:
            self._df.update(document.tokens.keys())

    def search(
        self,
        query: str,
        *,
        top_k: int,
        filter_file_path: str | None = None,
        filter_language: str | None = None,
        filter_chunk_type: str | None = None,
    ) -> list[dict[str, Any]]:
        query_terms = tokenize(query)
        if not query_terms:
            return []
        scores: list[tuple[float, LexicalDocument]] = []
        for document in self.documents:
            metadata = document.metadata
            if filter_file_path and metadata.get("file_path") != filter_file_path:
                continue
            if filter_language and metadata.get("language") != filter_language:
                continue
            if filter_chunk_type and metadata.get("chunk_type") != filter_chunk_type:
                continue
            score = self._bm25_score(query_terms, document)
            if score <= 0.0:
                continue
            scores.append((score, document))
        scores.sort(key=lambda item: item[0], reverse=True)
        max_score = scores[0][0] if scores else 1.0
        results: list[dict[str, Any]] = []
        for raw_score, document in scores[:top_k]:
            normalized = raw_score / max(1e-9, max_score)
            results.append(
                {
                    "chunk_id": document.chunk_id,
                    "content": document.content,
                    "metadata": document.metadata,
                    "score": normalized,
                }
            )
        return results

    def _bm25_score(self, query_terms: list[str], document: LexicalDocument) -> float:
        k1 = 1.5
        b = 0.75
        score = 0.0
        for term in query_terms:
            tf = document.tokens.get(term, 0)
            if tf <= 0:
                continue
            df = self._df.get(term, 0)
            idf = math.log(1 + (self.doc_count - df + 0.5) / (df + 0.5))
            denom = tf + k1 * (1 - b + b * (document.length / max(1e-9, self.avg_len)))
            score += idf * ((tf * (k1 + 1)) / max(1e-9, denom))
        return score
