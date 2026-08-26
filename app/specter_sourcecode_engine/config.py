from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from app.specter_sourcecode_engine.constants import CANONICAL_ENGINE_TYPE

DEFAULT_RABBITMQ_URL = "amqp://specter:specter@127.0.0.1:15673/engine_bus"
DEFAULT_TASK_EXCHANGE = "engine.task.exchange"
DEFAULT_EVENT_EXCHANGE = "engine.event.exchange"
DEFAULT_WORKDIR = ".specter_cp_bridge/source"
DEFAULT_POLL_INTERVAL_SEC = 1.0
DEFAULT_MAX_CONCURRENT_SCANS = 1


@dataclass(frozen=True)
class SpecterControlPlaneBridgeConfig:
    """控制面对接桥接层配置。"""

    rabbitmq_url: str
    task_exchange: str
    task_queue: str
    task_routing_key: str
    task_cancel_queue: str
    task_cancel_routing_key: str
    task_control_queue: str
    task_control_routing_key: str
    task_artifact_refresh_reply_queue: str
    task_artifact_refresh_reply_routing_key: str
    event_exchange: str
    workdir: Path
    poll_interval_sec: float
    config_path: Path | None = None
    engine_type: str = CANONICAL_ENGINE_TYPE
    max_concurrent_scans: int = DEFAULT_MAX_CONCURRENT_SCANS


def load_engine_config(
    *,
    config_path: str | Path | None = None,
    engine_type: str = CANONICAL_ENGINE_TYPE,
    default_config_path: str | Path | None = None,
) -> SpecterControlPlaneBridgeConfig:
    """从环境变量和 YAML 配置读取 bridge 配置。"""
    resolved_config_path = _resolve_engine_config_path(
        config_path=config_path,
        default_config_path=default_config_path,
    )
    file_config = _load_config_file(config_path=resolved_config_path)
    workdir = Path(
        _read_config_value(
            file_config,
            env_name="SPECTER_CP_WORKDIR",
            fallback=DEFAULT_WORKDIR,
            dotted_key="workdir",
        )
    ).expanduser().resolve()
    return SpecterControlPlaneBridgeConfig(
        rabbitmq_url=str(
            _read_config_value(
                file_config,
                env_name="SPECTER_CP_RABBITMQ_URL",
                fallback=DEFAULT_RABBITMQ_URL,
                dotted_key="rabbitmq.url",
            )
        ),
        engine_type=engine_type,
        task_exchange=str(
            _read_config_value(
                file_config,
                env_name="SPECTER_CP_TASK_EXCHANGE",
                fallback=DEFAULT_TASK_EXCHANGE,
                dotted_key="task.exchange",
            )
        ),
        task_queue=str(
            _read_config_value(
                file_config,
                env_name="SPECTER_CP_TASK_QUEUE",
                fallback=f"engine.task.{engine_type}",
                dotted_key="task.queue",
            )
        ),
        task_routing_key=str(
            _read_config_value(
                file_config,
                env_name="SPECTER_CP_TASK_ROUTING_KEY",
                fallback=f"task.scan.{engine_type}",
                dotted_key="task.routing_key",
            )
        ),
        task_cancel_queue=str(
            _read_config_value(
                file_config,
                env_name="SPECTER_CP_TASK_CANCEL_QUEUE",
                fallback=f"engine.task.cancel.{engine_type}",
                dotted_key="task.cancel_queue",
            )
        ),
        task_cancel_routing_key=str(
            _read_config_value(
                file_config,
                env_name="SPECTER_CP_TASK_CANCEL_ROUTING_KEY",
                fallback=f"task.cancel.{engine_type}",
                dotted_key="task.cancel_routing_key",
            )
        ),
        task_control_queue=str(
            _read_config_value(
                file_config,
                env_name="SPECTER_CP_TASK_CONTROL_QUEUE",
                fallback=f"engine.task.control.{engine_type}",
                dotted_key="task.control_queue",
            )
        ),
        task_control_routing_key=str(
            _read_config_value(
                file_config,
                env_name="SPECTER_CP_TASK_CONTROL_ROUTING_KEY",
                fallback=f"task.control.{engine_type}",
                dotted_key="task.control_routing_key",
            )
        ),
        task_artifact_refresh_reply_queue=str(
            _read_config_value(
                file_config,
                env_name="SPECTER_CP_TASK_ARTIFACT_REFRESH_REPLY_QUEUE",
                fallback=f"engine.task.artifact_refresh.{engine_type}",
                dotted_key="task.artifact_refresh_reply_queue",
            )
        ),
        task_artifact_refresh_reply_routing_key=str(
            _read_config_value(
                file_config,
                env_name="SPECTER_CP_TASK_ARTIFACT_REFRESH_REPLY_ROUTING_KEY",
                fallback=f"artifact.upload_url.refresh.reply.{engine_type}",
                dotted_key="task.artifact_refresh_reply_routing_key",
            )
        ),
        event_exchange=str(
            _read_config_value(
                file_config,
                env_name="SPECTER_CP_EVENT_EXCHANGE",
                fallback=DEFAULT_EVENT_EXCHANGE,
                dotted_key="event.exchange",
            )
        ),
        workdir=workdir,
        poll_interval_sec=float(
            _read_config_value(
                file_config,
                env_name="SPECTER_CP_POLL_INTERVAL_SEC",
                fallback=DEFAULT_POLL_INTERVAL_SEC,
                dotted_key="poll_interval_sec",
            )
        ),
        max_concurrent_scans=_read_positive_int(
            _read_config_value(
                file_config,
                env_name="SPECTER_CP_MAX_CONCURRENT_SCANS",
                fallback=DEFAULT_MAX_CONCURRENT_SCANS,
                dotted_key="runtime.max_concurrent_scans",
            ),
            field_name="runtime.max_concurrent_scans",
        ),
        config_path=resolved_config_path,
    )


def _resolve_engine_config_path(
    *,
    config_path: str | Path | None,
    default_config_path: str | Path | None,
) -> Path | None:
    """解析 bridge YAML 配置文件路径。"""
    explicit_path = config_path or os.getenv("SPECTER_CP_CONFIG_PATH")
    if explicit_path:
        resolved_path = Path(explicit_path).expanduser().resolve()
        if not resolved_path.exists():
            raise FileNotFoundError(f"找不到 bridge 配置文件: {resolved_path}")
        return resolved_path

    if default_config_path:
        resolved_default_path = Path(default_config_path).expanduser().resolve()
        if resolved_default_path.exists():
            return resolved_default_path

    for candidate in _default_config_candidates():
        if candidate.exists():
            return candidate.resolve()
    return None


def _default_config_candidates() -> list[Path]:
    """返回默认的 bridge 配置候选路径。"""
    current_dir = Path.cwd()
    package_dir = _package_dir()
    return [
        package_dir / "config.yaml",
        package_dir / "config.yml",
        current_dir / ".specter_cp_bridge" / "config.yaml",
        current_dir / ".specter_cp_bridge" / "config.yml",
    ]


def _package_dir() -> Path:
    """返回 bridge 包目录。"""
    return Path(__file__).resolve().parent


def _load_config_file(*, config_path: Path | None) -> dict[str, Any]:
    """读取 YAML 配置文件。"""
    if config_path is None:
        return {}

    with config_path.open("r", encoding="utf-8") as file:
        raw_payload = yaml.safe_load(file) or {}

    if not isinstance(raw_payload, dict):
        raise ValueError(f"bridge 配置文件根节点必须是对象: {config_path}")
    return raw_payload


def _read_config_value(
    config_data: dict[str, Any],
    *,
    env_name: str,
    fallback: str | float,
    dotted_key: str,
) -> Any:
    """优先读取环境变量，其次读取 YAML，最后回退默认值。"""
    env_value = os.getenv(env_name)
    if env_value is not None:
        return env_value

    yaml_value = _read_nested_value(config_data, dotted_key=dotted_key)
    if yaml_value is not None:
        return yaml_value

    return fallback


def _read_nested_value(config_data: dict[str, Any], *, dotted_key: str) -> Any:
    """按点路径从 YAML 中读取配置值。"""
    current: Any = config_data
    for segment in dotted_key.split("."):
        if not isinstance(current, dict) or segment not in current:
            return None
        current = current[segment]
    return current


def _read_positive_int(value: Any, *, field_name: str) -> int:
    """读取正整数配置，避免无效并发度使消费者永久停摆。"""
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} 必须为正整数。") from exc
    if parsed <= 0:
        raise ValueError(f"{field_name} 必须为正整数。")
    return parsed
