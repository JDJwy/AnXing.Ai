from __future__ import annotations

from app.specter_sourcecode_engine.config import CANONICAL_ENGINE_TYPE, load_engine_config


def test_load_engine_config_prefers_environment(monkeypatch, tmp_path) -> None:
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        """
rabbitmq:
  url: amqp://yaml
task:
  queue: engine.task.yaml
""".strip(),
        encoding="utf-8",
    )
    monkeypatch.setenv("SPECTER_CP_CONFIG_PATH", str(config_path))
    monkeypatch.setenv("SPECTER_CP_RABBITMQ_URL", "amqp://env")
    monkeypatch.setenv("SPECTER_CP_TASK_QUEUE", "engine.task.env")

    config = load_engine_config()

    assert config.rabbitmq_url == "amqp://env"
    assert config.task_queue == "engine.task.env"
    assert config.config_path == config_path


def test_load_engine_config_uses_canonical_defaults(monkeypatch, tmp_path) -> None:
    for key in (
        "SPECTER_CP_CONFIG_PATH",
        "SPECTER_CP_RABBITMQ_URL",
        "SPECTER_CP_TASK_QUEUE",
        "SPECTER_CP_TASK_ROUTING_KEY",
        "SPECTER_CP_TASK_CANCEL_QUEUE",
        "SPECTER_CP_TASK_CANCEL_ROUTING_KEY",
        "SPECTER_CP_EVENT_EXCHANGE",
        "SPECTER_CP_WORKDIR",
        "SPECTER_CP_POLL_INTERVAL_SEC",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.chdir(tmp_path)

    config = load_engine_config()

    assert config.task_queue == f"engine.task.{CANONICAL_ENGINE_TYPE}"
    assert config.task_routing_key == f"task.scan.{CANONICAL_ENGINE_TYPE}"
    assert config.task_cancel_queue == f"engine.task.cancel.{CANONICAL_ENGINE_TYPE}"
    assert config.task_cancel_routing_key == f"task.cancel.{CANONICAL_ENGINE_TYPE}"
