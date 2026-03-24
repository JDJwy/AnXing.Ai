from __future__ import annotations

import logging

from app.config import apply_saved_config
from app.specter_sourcecode_engine.config import load_engine_config
from app.specter_sourcecode_engine.consumer import TaskConsumer


def main() -> None:
    """启动源码引擎 control-plane bridge 常驻进程。"""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    apply_saved_config()
    config = load_engine_config()
    config.workdir.mkdir(parents=True, exist_ok=True)
    consumer = TaskConsumer(config=config)
    try:
        consumer.run_forever()
    finally:
        consumer.close()


if __name__ == "__main__":
    main()
