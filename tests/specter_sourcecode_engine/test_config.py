from __future__ import annotations

from textwrap import dedent

import yaml

import app.specter_sourcecode_engine.config as config_module
from app.specter_sourcecode_engine.config import (
    CANONICAL_ENGINE_TYPE,
    DEFAULT_TASK_CONTROL_QUEUE,
    DEFAULT_TASK_CONTROL_ROUTING_KEY,
    DEFAULT_TASK_ARTIFACT_REFRESH_REPLY_QUEUE,
    DEFAULT_TASK_ARTIFACT_REFRESH_REPLY_ROUTING_KEY,
    DEFAULT_EVENT_EXCHANGE,
    DEFAULT_POLL_INTERVAL_SEC,
    DEFAULT_RABBITMQ_URL,
    DEFAULT_TASK_EXCHANGE,
    DEFAULT_WORKDIR,
    load_engine_config,
)


def test_load_engine_config_reads_package_yaml(monkeypatch, tmp_path) -> None:
    package_dir = tmp_path / "app" / "specter_sourcecode_engine"
    package_dir.mkdir(parents=True, exist_ok=True)
    (package_dir / "config.yaml").write_text(
        dedent(
            """
            rabbitmq:
              url: amqp://specter:specter@127.0.0.1:15673/engine_bus
            task:
              exchange: engine.task.exchange
              queue: engine.task.specter_sourcecode_agent_engine
              routing_key: task.scan.specter_sourcecode_agent_engine
              cancel_queue: engine.task.cancel.specter_sourcecode_agent_engine
              cancel_routing_key: task.cancel.specter_sourcecode_agent_engine
              control_queue: engine.task.control.specter_sourcecode_agent_engine
              control_routing_key: task.control.specter_sourcecode_agent_engine
              artifact_refresh_reply_queue: engine.task.artifact_refresh.specter_sourcecode_agent_engine
              artifact_refresh_reply_routing_key: artifact.upload_url.refresh.reply.specter_sourcecode_agent_engine
            event:
              exchange: engine.event.exchange
            workdir: ./runtime
            poll_interval_sec: 2.5
            """
        ).strip()
        + "\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(config_module, "_package_dir", lambda: package_dir)
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SPECTER_CP_CONFIG_PATH", raising=False)
    monkeypatch.delenv("SPECTER_CP_RABBITMQ_URL", raising=False)
    monkeypatch.delenv("SPECTER_CP_TASK_QUEUE", raising=False)

    config = load_engine_config()

    assert config.rabbitmq_url == "amqp://specter:specter@127.0.0.1:15673/engine_bus"
    assert config.task_queue == "engine.task.specter_sourcecode_agent_engine"
    assert config.task_cancel_queue == "engine.task.cancel.specter_sourcecode_agent_engine"
    assert config.task_cancel_routing_key == "task.cancel.specter_sourcecode_agent_engine"
    assert config.task_control_queue == "engine.task.control.specter_sourcecode_agent_engine"
    assert config.task_control_routing_key == "task.control.specter_sourcecode_agent_engine"
    assert config.task_artifact_refresh_reply_queue == "engine.task.artifact_refresh.specter_sourcecode_agent_engine"
    assert (
        config.task_artifact_refresh_reply_routing_key
        == "artifact.upload_url.refresh.reply.specter_sourcecode_agent_engine"
    )
    assert config.event_exchange == "engine.event.exchange"
    assert config.workdir == (tmp_path / "runtime").resolve()
    assert config.poll_interval_sec == 2.5
    assert config.config_path == (package_dir / "config.yaml").resolve()


def test_load_engine_config_prefers_environment(monkeypatch, tmp_path) -> None:
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        dedent(
            """
            rabbitmq:
              url: amqp://yaml
            task:
              queue: engine.task.yaml
              routing_key: task.scan.yaml
            """
        ).strip()
        + "\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("SPECTER_CP_CONFIG_PATH", str(config_path))
    monkeypatch.setenv("SPECTER_CP_RABBITMQ_URL", "amqp://env")
    monkeypatch.setenv("SPECTER_CP_TASK_QUEUE", "engine.task.env")

    config = load_engine_config()

    assert config.rabbitmq_url == "amqp://env"
    assert config.task_queue == "engine.task.env"
    assert config.task_routing_key == "task.scan.yaml"
    assert config.config_path == config_path


def test_load_engine_config_uses_canonical_defaults_without_yaml(monkeypatch, tmp_path) -> None:
    for key in (
        "SPECTER_CP_CONFIG_PATH",
        "SPECTER_CP_RABBITMQ_URL",
        "SPECTER_CP_TASK_QUEUE",
        "SPECTER_CP_TASK_ROUTING_KEY",
        "SPECTER_CP_TASK_CANCEL_QUEUE",
        "SPECTER_CP_TASK_CANCEL_ROUTING_KEY",
        "SPECTER_CP_TASK_CONTROL_QUEUE",
        "SPECTER_CP_TASK_CONTROL_ROUTING_KEY",
        "SPECTER_CP_TASK_ARTIFACT_REFRESH_REPLY_QUEUE",
        "SPECTER_CP_TASK_ARTIFACT_REFRESH_REPLY_ROUTING_KEY",
        "SPECTER_CP_EVENT_EXCHANGE",
        "SPECTER_CP_WORKDIR",
        "SPECTER_CP_POLL_INTERVAL_SEC",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(
        config_module,
        "_package_dir",
        lambda: tmp_path / "missing-package-dir",
    )
    monkeypatch.chdir(tmp_path)

    config = load_engine_config()

    assert config.rabbitmq_url == DEFAULT_RABBITMQ_URL
    assert config.task_exchange == DEFAULT_TASK_EXCHANGE
    assert config.task_queue == f"engine.task.{CANONICAL_ENGINE_TYPE}"
    assert config.task_routing_key == f"task.scan.{CANONICAL_ENGINE_TYPE}"
    assert config.task_cancel_queue == f"engine.task.cancel.{CANONICAL_ENGINE_TYPE}"
    assert config.task_cancel_routing_key == f"task.cancel.{CANONICAL_ENGINE_TYPE}"
    assert config.task_control_queue == DEFAULT_TASK_CONTROL_QUEUE
    assert config.task_control_routing_key == DEFAULT_TASK_CONTROL_ROUTING_KEY
    assert config.task_artifact_refresh_reply_queue == DEFAULT_TASK_ARTIFACT_REFRESH_REPLY_QUEUE
    assert (
        config.task_artifact_refresh_reply_routing_key
        == DEFAULT_TASK_ARTIFACT_REFRESH_REPLY_ROUTING_KEY
    )
    assert config.event_exchange == DEFAULT_EVENT_EXCHANGE
    assert config.workdir == (tmp_path / DEFAULT_WORKDIR).resolve()
    assert config.poll_interval_sec == DEFAULT_POLL_INTERVAL_SEC


def test_packaged_yaml_matches_builtin_defaults() -> None:
    config_path = config_module._package_dir() / "config.yaml"
    payload = yaml.safe_load(config_path.read_text(encoding="utf-8"))

    assert payload["rabbitmq"]["url"] == DEFAULT_RABBITMQ_URL
    assert payload["task"]["exchange"] == DEFAULT_TASK_EXCHANGE
    assert payload["task"]["control_queue"] == DEFAULT_TASK_CONTROL_QUEUE
    assert payload["task"]["control_routing_key"] == DEFAULT_TASK_CONTROL_ROUTING_KEY
    assert payload["task"]["artifact_refresh_reply_queue"] == DEFAULT_TASK_ARTIFACT_REFRESH_REPLY_QUEUE
    assert (
        payload["task"]["artifact_refresh_reply_routing_key"]
        == DEFAULT_TASK_ARTIFACT_REFRESH_REPLY_ROUTING_KEY
    )
    assert payload["event"]["exchange"] == DEFAULT_EVENT_EXCHANGE
    assert payload["workdir"] == f"./{DEFAULT_WORKDIR}"
    assert payload["poll_interval_sec"] == DEFAULT_POLL_INTERVAL_SEC
