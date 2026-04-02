import contextlib
import json
import os
from pathlib import Path
from typing import Any


SPECTER_API_BASE = "https://api.specter.dev/v1"


class Config:
    """Configuration Manager for Specter."""

    # LLM Configuration
    specter_llm = None
    llm_api_key = None
    llm_api_base = None
    openai_api_base = None
    litellm_base_url = None
    ollama_api_base = None
    specter_reasoning_effort = "high"
    specter_llm_max_retries = "5"
    specter_empty_response_no_action_limit = "3"
    specter_memory_compressor_timeout = "30"
    llm_timeout = "300"
    specter_mock_llm = "false"
    specter_llm_mode = "auto"
    specter_llm_warmup_mode = "non_stream"
    _LLM_CANONICAL_NAMES = (
        "specter_llm",
        "llm_api_key",
        "llm_api_base",
        "openai_api_base",
        "litellm_base_url",
        "ollama_api_base",
        "specter_reasoning_effort",
        "specter_llm_max_retries",
        "specter_memory_compressor_timeout",
        "llm_timeout",
        "specter_llm_mode",
    )

    # Tool & Feature Configuration
    perplexity_api_key = None
    specter_disable_browser = "false"
    rag_auto_index = "true"
    rag_build_mode = "auto"
    vector_db_path = None
    embedding_provider = "openai"
    embedding_model = "text-embedding-3-small"
    embedding_api_key = None
    embedding_base_url = None
    embedding_dimension = None
    embedding_timeout = "300"
    embedding_batch_size = "50"
    embedding_ollama_max_input_chars = None
    embedding_local_provider = None
    embedding_local_model = None
    embedding_local_api_key = None
    embedding_local_base_url = None
    rag_embed_fail_fast = "true"
    rag_embed_fail_threshold = "0.25"
    rag_build_cooldown_seconds = "300"
    rag_circuit_breaker_threshold = "3"
    rag_hybrid_fallback_enabled = "true"
    rag_parallel_retrieval_enabled = "true"
    rag_relationship_expansion_enabled = "true"
    rag_rrf_k = "60"
    rag_relation_seed_top_n = "4"
    rag_relation_max_neighbors = "16"
    rag_semantic_enrichment_enabled = "true"
    rag_semantic_llm_enabled = "false"
    rag_semantic_llm_model = None
    rag_semantic_llm_base_url = None
    rag_semantic_llm_api_key = None
    rag_semantic_max_code_chars = "4000"
    rag_semantic_batch_size = "12"
    thinking_stream_enabled = "true"
    thinking_visibility = "brief"
    thinking_throttle_ms = "300"
    thinking_max_chars = "300"

    # Runtime Configuration
    specter_image = "specter-sandbox-ubuntu:latest"
    specter_runtime_backend = "docker"
    specter_sandbox_execution_timeout = "120"
    specter_sandbox_connect_timeout = "10"
    specter_preserve_sandbox_container = "true"
    specter_docker_build_log_mode = "both"
    specter_docker_build_tail_lines = "200"

    # Telemetry
    specter_telemetry = "0"

    # Logging compatibility with previous Specter config
    specter_log_level = "INFO"
    specter_log_file_level = "DEBUG"
    specter_llm_log_level = "DEBUG"
    specter_log_dir = "runtime_data/logs"
    specter_log_file = "runtime.log"
    specter_llm_log_file = "llm.log"
    specter_log_max_bytes = "10485760"
    specter_log_backup_count = "5"
    specter_llm_logger_prefixes = "core.ai_gateway"
    specter_debug = None
    specter_log_debug = None

    # Config file override (set via --config CLI arg)
    _config_file_override: Path | None = None

    @classmethod
    def _tracked_names(cls) -> list[str]:
        return [
            k
            for k, v in vars(cls).items()
            if not k.startswith("_") and k[0].islower() and (v is None or isinstance(v, str))
        ]

    @classmethod
    def tracked_vars(cls) -> list[str]:
        return [name.upper() for name in cls._tracked_names()]

    @classmethod
    def _llm_env_vars(cls) -> set[str]:
        return {name.upper() for name in cls._LLM_CANONICAL_NAMES}

    @classmethod
    def _llm_env_changed(cls, saved_env: dict[str, Any]) -> bool:
        for var_name in cls._llm_env_vars():
            current = os.getenv(var_name)
            if current is None:
                continue
            if saved_env.get(var_name) != current:
                return True
        return False

    @classmethod
    def get(cls, name: str) -> str | None:
        env_name = name.upper()
        value = os.getenv(env_name)
        if value is not None:
            return value
        return getattr(cls, name, None)

    @classmethod
    def config_dir(cls) -> Path:
        return Path.home() / ".specter"

    @classmethod
    def config_file(cls) -> Path:
        if cls._config_file_override is not None:
            return cls._config_file_override
        return cls.config_dir() / "cli-config.json"

    @classmethod
    def load(cls) -> dict[str, Any]:
        path = cls.config_file()
        if not path.exists():
            return {}
        try:
            with path.open("r", encoding="utf-8") as f:
                data: dict[str, Any] = json.load(f)
                return data
        except (json.JSONDecodeError, OSError):
            return {}

    @classmethod
    def save(cls, config: dict[str, Any]) -> bool:
        try:
            cls.config_dir().mkdir(parents=True, exist_ok=True)
            config_path = cls.config_dir() / "cli-config.json"
            with config_path.open("w", encoding="utf-8") as f:
                json.dump(config, f, indent=2)
        except OSError:
            return False
        with contextlib.suppress(OSError):
            config_path.chmod(0o600)  # may fail on Windows
        return True

    @classmethod
    def apply_saved(cls, force: bool = False) -> dict[str, str]:
        saved = cls.load()
        env_vars = saved.get("env", {})
        if not isinstance(env_vars, dict):
            env_vars = {}
        cleared_vars = {
            var_name
            for var_name in cls.tracked_vars()
            if var_name in os.environ and os.environ.get(var_name) == ""
        }
        if cleared_vars:
            for var_name in cleared_vars:
                env_vars.pop(var_name, None)
            if cls._config_file_override is None:
                cls.save({"env": env_vars})
        if cls._llm_env_changed(env_vars):
            for var_name in cls._llm_env_vars():
                env_vars.pop(var_name, None)
            if cls._config_file_override is None:
                cls.save({"env": env_vars})
        applied = {}

        for var_name, var_value in env_vars.items():
            if var_name in cls.tracked_vars() and (force or var_name not in os.environ):
                os.environ[var_name] = var_value
                applied[var_name] = var_value

        return applied

    @classmethod
    def capture_current(cls) -> dict[str, Any]:
        env_vars = {}
        for var_name in cls.tracked_vars():
            value = os.getenv(var_name)
            if value:
                env_vars[var_name] = value
        return {"env": env_vars}

    @classmethod
    def save_current(cls) -> bool:
        existing = cls.load().get("env", {})
        merged = dict(existing)

        for var_name in cls.tracked_vars():
            value = os.getenv(var_name)
            if value is None:
                pass
            elif value == "":
                merged.pop(var_name, None)
            else:
                merged[var_name] = value

        return cls.save({"env": merged})


def apply_saved_config(force: bool = False) -> dict[str, str]:
    return Config.apply_saved(force=force)


def save_current_config() -> bool:
    return Config.save_current()


def resolve_llm_config() -> tuple[str | None, str | None, str | None]:
    """Resolve LLM model, api_key, and api_base based on SPECTER_LLM prefix.

    Returns:
        tuple: (model_name, api_key, api_base)
        - model_name: Original model name (specter/ prefix preserved for display)
        - api_key: LLM API key
        - api_base: API base URL (auto-set to SPECTER_API_BASE for specter/ models)
    """
    model = Config.get("specter_llm")
    if not model:
        return None, None, None

    api_key = Config.get("llm_api_key")

    if model.startswith("specter/"):
        api_base: str | None = SPECTER_API_BASE
    else:
        api_base = (
            Config.get("llm_api_base")
            or Config.get("openai_api_base")
            or Config.get("litellm_base_url")
            or Config.get("ollama_api_base")
        )

    return model, api_key, api_base
