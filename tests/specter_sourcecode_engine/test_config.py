from __future__ import annotations

from app.specter_sourcecode_engine.config import load_engine_config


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
