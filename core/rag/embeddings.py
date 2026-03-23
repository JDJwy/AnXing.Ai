from __future__ import annotations

import asyncio
import hashlib
import logging
from urllib.parse import urlparse
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

import httpx

from app.config import Config


logger = logging.getLogger(__name__)


def _positive_int(value: str | None, default: int) -> int:
    if value is None or value == "":
        return default
    try:
        parsed = int(value)
    except ValueError:
        return default
    return parsed if parsed > 0 else default


class EmbeddingDimensionMismatchError(ValueError):
    """Raised when an embedding provider returns vectors with unexpected size."""


@dataclass
class EmbeddingResult:
    embedding: list[float]
    tokens_used: int
    model: str


class EmbeddingProvider(ABC):
    @abstractmethod
    async def embed_text(self, text: str) -> EmbeddingResult:
        raise NotImplementedError

    @abstractmethod
    async def embed_texts(self, texts: list[str]) -> list[EmbeddingResult]:
        raise NotImplementedError

    @property
    @abstractmethod
    def dimension(self) -> int:
        raise NotImplementedError


class OpenAIEmbedding(EmbeddingProvider):
    MODELS = {
        "text-embedding-3-small": 1536,
        "text-embedding-3-large": 3072,
        "text-embedding-ada-002": 1536,
    }

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str = "text-embedding-3-small",
    ) -> None:
        self.api_key = api_key or Config.get("llm_api_key")
        self.base_url = base_url or "https://api.openai.com/v1"
        self.model = model
        self._dimension = self.MODELS.get(model, 1536)

    @property
    def dimension(self) -> int:
        return self._dimension

    async def embed_text(self, text: str) -> EmbeddingResult:
        return (await self.embed_texts([text]))[0]

    async def embed_texts(self, texts: list[str]) -> list[EmbeddingResult]:
        if not texts:
            return []
        payload = {"model": self.model, "input": [text[:8191] for text in texts]}
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        url = f"{self.base_url.rstrip('/')}/embeddings"
        async with httpx.AsyncClient(timeout=60, trust_env=False) as client:
            response = await client.post(url, headers=headers, json=payload)
            response.raise_for_status()
            data = response.json()
        usage = data.get("usage", {}) or {}
        total_tokens = usage.get("total_tokens", 0)
        return [
            EmbeddingResult(
                embedding=item["embedding"],
                tokens_used=total_tokens // max(1, len(texts)),
                model=self.model,
            )
            for item in data.get("data", [])
        ]


class AzureOpenAIEmbedding(EmbeddingProvider):
    MODELS = OpenAIEmbedding.MODELS
    API_VERSION = "2024-10-21"

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str = "text-embedding-3-small",
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url or "https://your-resource.openai.azure.com"
        self.model = model
        self._dimension = self.MODELS.get(model, 1536)

    @property
    def dimension(self) -> int:
        return self._dimension

    async def embed_text(self, text: str) -> EmbeddingResult:
        return (await self.embed_texts([text]))[0]

    async def embed_texts(self, texts: list[str]) -> list[EmbeddingResult]:
        if not texts:
            return []
        url = (
            f"{self.base_url.rstrip('/')}/openai/deployments/{self.model}/embeddings"
            f"?api-version={self.API_VERSION}"
        )
        async with httpx.AsyncClient(timeout=60, trust_env=False) as client:
            response = await client.post(
                url,
                headers={"api-key": self.api_key or "", "Content-Type": "application/json"},
                json={"input": [text[:8191] for text in texts]},
            )
            response.raise_for_status()
            data = response.json()
        usage = data.get("usage", {}) or {}
        total_tokens = usage.get("total_tokens", 0)
        return [
            EmbeddingResult(
                embedding=item["embedding"],
                tokens_used=total_tokens // max(1, len(texts)),
                model=self.model,
            )
            for item in data.get("data", [])
        ]


class OllamaEmbedding(EmbeddingProvider):
    MODELS = {
        "nomic-embed-text": 768,
        "mxbai-embed-large": 1024,
        "all-minilm": 384,
        "snowflake-arctic-embed": 1024,
        "bge-m3": 1024,
        "qwen3-embedding": 1024,
    }
    MAX_INPUT_CHARS = {
        "nomic-embed-text": 4000,
        "mxbai-embed-large": 6000,
        "all-minilm": 4000,
        "snowflake-arctic-embed": 6000,
        "bge-m3": 4000,
        "qwen3-embedding": 7000,
    }

    def __init__(
        self,
        base_url: str | None = None,
        model: str = "nomic-embed-text",
        dimension: int | None = None,
    ) -> None:
        self.base_url = base_url or Config.get("ollama_api_base") or "http://localhost:11434"
        self.model = model
        self._dimension = dimension or self.MODELS.get(model, 768)
        self.timeout = _positive_int(Config.get("embedding_timeout"), 300)
        default_limit = self.MAX_INPUT_CHARS.get(model, 4000)
        self.max_input_chars = _positive_int(
            Config.get("embedding_ollama_max_input_chars"),
            default_limit,
        )

    @property
    def dimension(self) -> int:
        return self._dimension

    async def embed_text(self, text: str) -> EmbeddingResult:
        return (await self.embed_texts([text]))[0]

    async def embed_texts(self, texts: list[str]) -> list[EmbeddingResult]:
        if not texts:
            return []
        limit = self.max_input_chars
        truncated_texts = [self._truncate_text(text, limit) for text in texts]
        truncated_count = sum(1 for left, right in zip(texts, truncated_texts) if left != right)
        if truncated_count:
            logger.info(
                "Ollama embedding 输入已截断: 模型=%s 截断数量=%s 最大字符数=%s",
                self.model,
                truncated_count,
                limit,
            )
        url = f"{self.base_url.rstrip('/')}/api/embed"
        async with httpx.AsyncClient(timeout=self.timeout, trust_env=False) as client:
            response = await client.post(url, json={"model": self.model, "input": truncated_texts})
            response.raise_for_status()
            data = response.json()
        embeddings = data.get("embeddings", [])
        return [
            EmbeddingResult(
                embedding=embedding,
                tokens_used=max(1, len(truncated_texts[index]) // 4),
                model=self.model,
            )
            for index, embedding in enumerate(embeddings)
        ]

    @staticmethod
    def _truncate_text(text: str, limit: int) -> str:
        if len(text) <= limit:
            return text
        head = limit // 2
        tail = max(0, limit - head - 48)
        return text[:head] + "\n/* ... truncated for ollama embedding ... */\n" + text[-tail:]


class CohereEmbedding(EmbeddingProvider):
    MODELS = {
        "embed-v4.0": 1536,
        "embed-english-v3.0": 1024,
        "embed-multilingual-v3.0": 1024,
    }

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str = "embed-v4.0",
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url or "https://api.cohere.com/v2"
        self.model = model
        self._dimension = self.MODELS.get(model, 1024)

    @property
    def dimension(self) -> int:
        return self._dimension

    async def embed_text(self, text: str) -> EmbeddingResult:
        return (await self.embed_texts([text]))[0]

    async def embed_texts(self, texts: list[str]) -> list[EmbeddingResult]:
        if not texts:
            return []
        url = f"{self.base_url.rstrip('/')}/embed"
        payload: dict[str, Any] = {"model": self.model, "input_type": "search_document"}
        payload["embedding_types"] = ["float"]
        payload["texts"] = texts
        async with httpx.AsyncClient(timeout=60, trust_env=False) as client:
            response = await client.post(
                url,
                headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
                json=payload,
            )
            response.raise_for_status()
            data = response.json()
        embeddings = data.get("embeddings", {}).get("float", [])
        return [
            EmbeddingResult(
                embedding=embedding,
                tokens_used=max(1, len(texts[index]) // 4),
                model=self.model,
            )
            for index, embedding in enumerate(embeddings)
        ]


class HuggingFaceEmbedding(EmbeddingProvider):
    MODELS = {
        "BAAI/bge-m3": 1024,
        "sentence-transformers/all-MiniLM-L6-v2": 384,
        "intfloat/multilingual-e5-large": 1024,
    }

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str = "BAAI/bge-m3",
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url or "https://api-inference.huggingface.co/models"
        self.model = model
        self._dimension = self.MODELS.get(model, 1024)

    @property
    def dimension(self) -> int:
        return self._dimension

    async def embed_text(self, text: str) -> EmbeddingResult:
        return (await self.embed_texts([text]))[0]

    async def embed_texts(self, texts: list[str]) -> list[EmbeddingResult]:
        if not texts:
            return []
        url = f"{self.base_url.rstrip('/')}/{self.model}"
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        async with httpx.AsyncClient(timeout=120, trust_env=False) as client:
            response = await client.post(url, headers=headers, json={"inputs": texts})
            response.raise_for_status()
            data = response.json()
        embeddings = data if isinstance(data, list) else []
        return [
            EmbeddingResult(
                embedding=embedding,
                tokens_used=max(1, len(texts[index]) // 4),
                model=self.model,
            )
            for index, embedding in enumerate(embeddings)
        ]


class JinaEmbedding(EmbeddingProvider):
    MODELS = {
        "jina-embeddings-v3": 1024,
        "jina-embeddings-v2-small-en": 512,
    }

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str = "jina-embeddings-v3",
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url or "https://api.jina.ai/v1"
        self.model = model
        self._dimension = self.MODELS.get(model, 1024)

    @property
    def dimension(self) -> int:
        return self._dimension

    async def embed_text(self, text: str) -> EmbeddingResult:
        return (await self.embed_texts([text]))[0]

    async def embed_texts(self, texts: list[str]) -> list[EmbeddingResult]:
        if not texts:
            return []
        async with httpx.AsyncClient(timeout=60, trust_env=False) as client:
            response = await client.post(
                f"{self.base_url.rstrip('/')}/embeddings",
                headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
                json={"model": self.model, "input": texts},
            )
            response.raise_for_status()
            data = response.json()
        return [
            EmbeddingResult(
                embedding=item["embedding"],
                tokens_used=max(1, len(texts[index]) // 4),
                model=self.model,
            )
            for index, item in enumerate(data.get("data", []))
        ]


class QwenEmbedding(EmbeddingProvider):
    MODELS = {
        "text-embedding-v4": 1024,
        "text-embedding-v3": 1024,
    }

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str = "text-embedding-v4",
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url or "https://dashscope.aliyuncs.com/compatible-mode/v1"
        self.model = model
        self._dimension = self.MODELS.get(model, 1024)

    @property
    def dimension(self) -> int:
        return self._dimension

    async def embed_text(self, text: str) -> EmbeddingResult:
        return (await self.embed_texts([text]))[0]

    async def embed_texts(self, texts: list[str]) -> list[EmbeddingResult]:
        if not texts:
            return []
        payload = {
            "model": self.model,
            "input": [text[:8191] for text in texts],
            "encoding_format": "float",
        }
        async with httpx.AsyncClient(timeout=60, trust_env=False) as client:
            response = await client.post(
                f"{self.base_url.rstrip('/')}/embeddings",
                headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
                json=payload,
            )
            response.raise_for_status()
            data = response.json()
        usage = data.get("usage", {}) or {}
        total_tokens = usage.get("total_tokens") or usage.get("prompt_tokens") or 0
        return [
            EmbeddingResult(
                embedding=item["embedding"],
                tokens_used=total_tokens // max(1, len(texts)),
                model=self.model,
            )
            for item in data.get("data", [])
        ]


class EmbeddingService:
    def __init__(
        self,
        provider: str | None = None,
        model: str | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
        dimension: int | None = None,
        cache_enabled: bool = True,
    ) -> None:
        self.cache_enabled = cache_enabled
        self._cache: dict[str, list[float]] = {}
        self.provider = provider or Config.get("embedding_provider") or "openai"
        self.model = model or Config.get("embedding_model") or "text-embedding-3-small"
        self.original_provider = self.provider
        self.original_model = self.model
        self.original_base_url = base_url
        self.api_key = api_key
        self.base_url = base_url
        self.custom_dimension = dimension
        # Kept for compatibility with summary/log fields.
        self.fallback_reason: str | None = None
        self.remote_failure_reason: str | None = None
        self.local_failure_reason: str | None = None
        self.mode = self._infer_mode(self.provider, self.base_url)
        self._provider = self._create_provider(
            self.provider,
            self.model,
            api_key=api_key,
            base_url=base_url,
            dimension=dimension,
        )
        self.fixed_dimension = self.custom_dimension or self._provider.dimension
        self.custom_dimension = self.fixed_dimension
        logger.info(
            "Embedding 主配置已生效: provider=%s model=%s base_url=%s mode=%s",
            self.provider,
            self.model,
            self.base_url or "(provider default)",
            self.mode,
        )

    def _create_provider(
        self,
        provider: str,
        model: str,
        api_key: str | None,
        base_url: str | None,
        dimension: int | None,
    ) -> EmbeddingProvider:
        normalized = provider.lower()
        if normalized == "ollama":
            return OllamaEmbedding(base_url=base_url, model=model, dimension=dimension)
        if normalized == "azure":
            return AzureOpenAIEmbedding(api_key=api_key, base_url=base_url, model=model)
        if normalized == "cohere":
            return CohereEmbedding(api_key=api_key, base_url=base_url, model=model)
        if normalized == "huggingface":
            return HuggingFaceEmbedding(api_key=api_key, base_url=base_url, model=model)
        if normalized == "jina":
            return JinaEmbedding(api_key=api_key, base_url=base_url, model=model)
        if normalized == "qwen":
            return QwenEmbedding(api_key=api_key, base_url=base_url, model=model)
        return OpenAIEmbedding(api_key=api_key, base_url=base_url, model=model)

    def _infer_mode(self, provider: str, base_url: str | None) -> str:
        normalized = provider.lower()
        if normalized == "ollama":
            return "local_api"
        if base_url and self._is_local_base_url(base_url):
            return "local_api"
        return "remote_api"

    @staticmethod
    def _is_local_base_url(base_url: str) -> bool:
        try:
            host = (urlparse(base_url).hostname or "").lower()
        except ValueError:
            return False
        return host in {"localhost", "127.0.0.1", "::1"} or host.startswith("192.168.") or host.startswith("10.")

    @property
    def dimension(self) -> int:
        return self._provider.dimension

    def _cache_key(self, text: str) -> str:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]

    async def embed(self, text: str) -> list[float]:
        if not text.strip():
            return [0.0] * self.dimension
        cache_key = self._cache_key(text)
        if self.cache_enabled and cache_key in self._cache:
            return self._cache[cache_key]
        result = await self._provider.embed_text(text)
        self._validate_result_dimensions([result])
        if self.cache_enabled:
            self._cache[cache_key] = result.embedding
        return result.embedding

    async def embed_batch(
        self,
        texts: list[str],
        batch_size: int = 100,
        progress_callback: Any | None = None,
        cancel_check: Any | None = None,
    ) -> list[list[float]]:
        if not texts:
            return []

        embeddings: list[list[float] | None] = []
        uncached_indices: list[int] = []
        uncached_texts: list[str] = []

        for index, text in enumerate(texts):
            if not text.strip():
                embeddings.append([0.0] * self.dimension)
                continue
            cache_key = self._cache_key(text)
            if self.cache_enabled and cache_key in self._cache:
                embeddings.append(self._cache[cache_key])
                continue
            embeddings.append(None)
            uncached_indices.append(index)
            uncached_texts.append(text)

        for offset in range(0, len(uncached_texts), batch_size):
            if cancel_check and cancel_check():
                raise asyncio.CancelledError("Embedding build cancelled")

            batch = uncached_texts[offset : offset + batch_size]
            batch_indices = uncached_indices[offset : offset + batch_size]
            try:
                results = await self._provider.embed_texts(batch)
                self._validate_result_dimensions(results)
                for index, result in zip(batch_indices, results):
                    embeddings[index] = result.embedding
                    if self.cache_enabled:
                        self._cache[self._cache_key(texts[index])] = result.embedding
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.error("Embedding 批处理失败，当前批次降级为零向量: %s", exc)
                for index in batch_indices:
                    if embeddings[index] is None:
                        embeddings[index] = [0.0] * self.dimension

            if progress_callback:
                processed = min(offset + batch_size, len(uncached_texts))
                progress_callback(processed, len(uncached_texts))

            if self.provider.lower() != "ollama":
                await asyncio.sleep(0.05)

        return [
            embedding if embedding is not None else [0.0] * self.dimension
            for embedding in embeddings
        ]

    def clear_cache(self) -> None:
        self._cache.clear()

    def _validate_result_dimensions(self, results: list[EmbeddingResult]) -> None:
        for result in results:
            actual = len(result.embedding)
            if actual != self.fixed_dimension:
                raise EmbeddingDimensionMismatchError(
                    f"Embedding dimension mismatch for {self.provider}/{self.model}: "
                    f"expected={self.fixed_dimension} actual={actual}"
                )
