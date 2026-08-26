from __future__ import annotations

import logging

from app.config import apply_saved_config
from app.specter_sourcecode_engine.config import load_engine_config
from app.specter_sourcecode_engine.consumer import TaskConsumer


def main(
    *,
    engine_type: str | None = None,
    default_config_path: str | None = None,
) -> None:
    """启动引擎 control-plane bridge 常驻进程。"""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    apply_saved_config()
    config = load_engine_config(
        engine_type=engine_type or "specter_sourcecode_agent_engine",
        default_config_path=default_config_path,
    )
    config.workdir.mkdir(parents=True, exist_ok=True)
    logging.getLogger(__name__).info(
        "引擎 bridge 启动配置已加载。engine_type=%s config_path=%s task_queue=%s cancel_queue=%s control_queue=%s artifact_refresh_reply_queue=%s event_exchange=%s workdir=%s max_concurrent_scans=%s",
        config.engine_type,
        config.config_path,
        config.task_queue,
        config.task_cancel_queue,
        config.task_control_queue,
        config.task_artifact_refresh_reply_queue,
        config.event_exchange,
        config.workdir,
        config.max_concurrent_scans,
    )
    consumer = TaskConsumer(config=config)
    try:
        consumer.run_forever()
    finally:
        consumer.close()


if __name__ == "__main__":
    main()
