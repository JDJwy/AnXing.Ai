from __future__ import annotations

import ast
import json
import logging
import re
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Iterable

from app.config import Config
_CONFIGURED = False
_CONSOLE_HANDLER_CONFIGURED = False
_FILE_HANDLERS_CONFIGURED = False


class _PrefixFilter(logging.Filter):
    def __init__(self, prefixes: Iterable[str]) -> None:
        super().__init__()
        self._prefixes = tuple(p for p in (p.strip() for p in prefixes) if p)

    def filter(self, record: logging.LogRecord) -> bool:
        if not self._prefixes:
            return False
        name = record.name
        return any(name.startswith(prefix) for prefix in self._prefixes)


class _AnsiColorFormatter(logging.Formatter):
    _RED = "\x1b[31m"
    _RESET = "\x1b[0m"

    def __init__(self, fmt: str, datefmt: str | None = None, enable_color: bool = False) -> None:
        super().__init__(fmt=fmt, datefmt=datefmt)
        self._enable_color = enable_color

    def format(self, record: logging.LogRecord) -> str:
        msg = super().format(record)
        if not self._enable_color:
            return msg
        if record.levelno >= logging.ERROR:
            return f"{self._RED}{msg}{self._RESET}"
        return msg


def _parse_level(value: str | None, default: int) -> int:
    if not value:
        return default
    upper = value.upper()
    if upper.isdigit():
        return int(upper)
    return logging._nameToLevel.get(upper, default)


def _parse_int(value: str | None, default: int) -> int:
    if value is None:
        return default
    try:
        return int(value)
    except ValueError:
        return default


def setup_logging(
    console_level: str | None = None,
    log_dir: str | Path | None = None,
    log_file: str | None = None,
    llm_log_file: str | None = None,
    enable_file_logging: bool = True,
    reconfigure_files: bool = False,
) -> None:
    global _CONFIGURED, _CONSOLE_HANDLER_CONFIGURED, _FILE_HANDLERS_CONFIGURED

    root = logging.getLogger()
    if not _CONFIGURED:
        root.setLevel(logging.DEBUG)
        _CONFIGURED = True

    if not _CONSOLE_HANDLER_CONFIGURED:
        console_level = console_level or Config.get("specter_log_level") or "INFO"
        console_handler = logging.StreamHandler()
        parsed_console_level = _parse_level(console_level, logging.INFO)
        if parsed_console_level < logging.INFO:
            parsed_console_level = logging.INFO
        console_handler.setLevel(parsed_console_level)
        enable_color = hasattr(sys.stderr, "isatty") and sys.stderr.isatty()
        console_handler.setFormatter(
            _AnsiColorFormatter(
                "%(asctime)s | %(levelname)s | %(name)s | %(message)s",
                datefmt="%Y-%m-%d %H:%M:%S",
                enable_color=enable_color,
            )
        )
        setattr(console_handler, "_specter_console", True)
        root.addHandler(console_handler)
        _CONSOLE_HANDLER_CONFIGURED = True

        # Suppress LiteLLM's internal DEBUG logging to keep console clean.
        for name in ("LiteLLM", "litellm"):
            ll = logging.getLogger(name)
            ll.handlers.clear()
            ll.propagate = False
            ll.setLevel(logging.WARNING)

    if not enable_file_logging:
        return

    if _FILE_HANDLERS_CONFIGURED and not reconfigure_files:
        return

    if _FILE_HANDLERS_CONFIGURED and reconfigure_files:
        for handler in list(root.handlers):
            if getattr(handler, "_specter_file", False):
                root.removeHandler(handler)
                handler.close()
        _FILE_HANDLERS_CONFIGURED = False

    file_level = Config.get("specter_log_file_level") or "DEBUG"
    llm_level = Config.get("specter_llm_log_level") or "DEBUG"

    log_dir = Path(log_dir or Config.get("specter_log_dir") or "runtime_data/logs").expanduser()
    log_dir.mkdir(parents=True, exist_ok=True)

    log_file = log_file or Config.get("specter_log_file") or "runtime.log"
    llm_log_file = llm_log_file or Config.get("specter_llm_log_file") or "llm.log"

    max_bytes = _parse_int(Config.get("specter_log_max_bytes"), 10 * 1024 * 1024)
    backup_count = _parse_int(Config.get("specter_log_backup_count"), 5)

    file_handler = RotatingFileHandler(
        log_dir / log_file,
        maxBytes=max_bytes,
        backupCount=backup_count,
        encoding="utf-8",
    )
    file_handler.setLevel(_parse_level(file_level, logging.DEBUG))
    file_handler.setFormatter(
        logging.Formatter(
            "%(asctime)s | %(levelname)s | %(name)s | %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    setattr(file_handler, "_specter_file", True)

    llm_handler = RotatingFileHandler(
        log_dir / llm_log_file,
        maxBytes=max_bytes,
        backupCount=backup_count,
        encoding="utf-8",
    )
    llm_handler.setLevel(_parse_level(llm_level, logging.DEBUG))
    llm_handler.setFormatter(
        logging.Formatter(
            "%(asctime)s | %(levelname)s | %(name)s | %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    prefixes = Config.get("specter_llm_logger_prefixes") or "core.ai_gateway"
    llm_handler.addFilter(_PrefixFilter(prefixes.split(",")))
    setattr(llm_handler, "_specter_file", True)

    root.addHandler(file_handler)
    root.addHandler(llm_handler)
    _FILE_HANDLERS_CONFIGURED = True


def get_logger(name: str | None = None) -> logging.Logger:
    return logging.getLogger(name)


# LLM debug log formatting helpers (log-only; do not affect runtime behavior).
_RESULT_BLOCK_RE = re.compile(r"<result>(.*?)</result>", re.DOTALL)
_UNESCAPE_SEQ_RE = re.compile(r"(?<!\\)\\([nt])")


def _parse_result_payload(result_text: str) -> Any | None:
    text = result_text.strip()
    if not text or text.lower() in {"none", "null"}:
        return None

    for parser in (json.loads, ast.literal_eval):
        try:
            return parser(text)
        except (ValueError, SyntaxError, json.JSONDecodeError):
            continue

    return None


def _expand_multiline_strings(value: Any) -> Any:
    if isinstance(value, str):
        if "\n" in value or "\t" in value:
            normalized = value.replace("\t", "    ")
            return normalized.split("\n")
        return value
    if isinstance(value, list):
        return [_expand_multiline_strings(item) for item in value]
    if isinstance(value, dict):
        return {key: _expand_multiline_strings(val) for key, val in value.items()}
    return value


def _unescape_result_text(text: str) -> str:
    def _replace(match: re.Match[str]) -> str:
        return "\n" if match.group(1) == "n" else "\t"

    return _UNESCAPE_SEQ_RE.sub(_replace, text)


def format_tool_results_for_log(text: str) -> str:
    """Format tool result blocks for readability in LLM debug logs only.

    兼容旧的 <tool_result> 格式和新的纯文本格式。
    """
    if "<tool_result>" in text and "<result>" in text:

        def _replace_block(match: re.Match[str]) -> str:
            raw = match.group(1).strip()
            payload = _parse_result_payload(raw)
            if payload is None:
                formatted = _unescape_result_text(raw)
            else:
                expanded = _expand_multiline_strings(payload)
                try:
                    formatted = json.dumps(expanded, ensure_ascii=False, indent=2)
                except (TypeError, ValueError):
                    formatted = _unescape_result_text(raw)
            return f"<result>{formatted}</result>"

        return _RESULT_BLOCK_RE.sub(_replace_block, text)

    return text
