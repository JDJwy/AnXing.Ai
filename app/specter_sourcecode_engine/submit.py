"""用于联调的 MQ 扫描任务投递命令。"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from uuid import uuid4

from app.specter_sourcecode_engine.config import load_engine_config
from app.specter_sourcecode_engine.publisher import RabbitMQEventPublisher

SOURCE_ENGINE_TYPE = "specter_sourcecode_agent_engine"
PENTEST_ENGINE_TYPE = "specter_pentest_agent_engine"


def main(
    argv: list[str] | None = None,
    *,
    engine_type: str = SOURCE_ENGINE_TYPE,
    default_config_path: str | None = None,
) -> int:
    """构造并发布一条符合 bridge 契约的扫描任务。"""
    parser = argparse.ArgumentParser(description="投递引擎扫描任务到 RabbitMQ")
    parser.add_argument("--task-id", default=None, help="任务 ID，默认自动生成。")
    parser.add_argument("--session-id", default=None, help="会话 ID，默认自动生成。")
    parser.add_argument("--execution-id", default=None, help="执行 ID，默认自动生成。")
    parser.add_argument("--instruction", default="", help="附加扫描指令。")
    parser.add_argument("--model-name", required=True, help="LLM 模型名称。")
    parser.add_argument("--api-key", default="", help="LLM API Key。")
    parser.add_argument("--api-base", default="", help="LLM API Base。")
    parser.add_argument("--max-iterations", type=int, default=200, help="最大迭代次数。")
    if engine_type == SOURCE_ENGINE_TYPE:
        parser.add_argument("--download-url", required=True, help="源码压缩包预签名下载地址。")
        parser.add_argument("--bucket", default="", help="源码对象 bucket。")
        parser.add_argument("--object-key", default="", help="源码对象 key。")
        parser.add_argument("--sha256", default="", help="源码压缩包 SHA-256，可留空。")
        parser.add_argument("--size", type=int, default=None, help="源码压缩包字节数，可省略。")
    else:
        parser.add_argument("--url", default="", help="待测 URL 或域名。")
        parser.add_argument("--ip", default="", help="待测 IP 地址。")
    args = parser.parse_args(argv)

    if engine_type == PENTEST_ENGINE_TYPE and bool(args.url) == bool(args.ip):
        parser.error("渗透测试任务必须且只能指定 --url 或 --ip 之一。")
    if args.max_iterations <= 0:
        parser.error("--max-iterations 必须为正整数。")

    config = load_engine_config(
        engine_type=engine_type,
        default_config_path=default_config_path,
    )
    identifiers = {
        "task_id": args.task_id or f"task_{uuid4().hex}",
        "session_id": args.session_id or f"session_{uuid4().hex}",
        "execution_id": args.execution_id or f"execution_{uuid4().hex}",
    }
    payload = _build_payload(args=args, engine_type=engine_type, **identifiers)
    publisher = RabbitMQEventPublisher(rabbitmq_url=config.rabbitmq_url)
    try:
        publisher.declare_exchange(exchange=config.task_exchange)
        publisher.publish(
            exchange=config.task_exchange,
            routing_key=config.task_routing_key,
            payload=payload,
        )
    finally:
        publisher.close()
    print(json.dumps({**identifiers, "engine_type": engine_type}, ensure_ascii=False))
    return 0


def _build_payload(*, args, engine_type: str, task_id: str, session_id: str, execution_id: str) -> dict:
    input_payload: dict[str, object]
    scan_mode: str
    if engine_type == SOURCE_ENGINE_TYPE:
        input_payload = {
            "kind": "source_archive",
            "bucket": args.bucket,
            "object_key": args.object_key,
            "sha256": args.sha256,
            "size": args.size,
            "download_url": args.download_url,
        }
        scan_mode = "c_project"
        task_type = "source_scan"
    elif args.url:
        input_payload = {
            "kind": "network_targets",
            "targets": [{"type": "web_application", "target_url": args.url}],
        }
        scan_mode = "pentest"
        task_type = "penetration_scan"
    else:
        input_payload = {
            "kind": "network_targets",
            "targets": [{"type": "ip_address", "target_ip": args.ip}],
        }
        scan_mode = "pentest"
        task_type = "penetration_scan"
    return {
        "message_id": f"msg_{uuid4().hex}",
        "task_id": task_id,
        "session_id": session_id,
        "execution_id": execution_id,
        "engine_type": engine_type,
        "task_type": task_type,
        "input": input_payload,
        "engine_config": {
            "scan_mode": scan_mode,
            "instruction": args.instruction,
            "runtime": {"max_iterations": args.max_iterations},
            "llm": {
                "model_name": args.model_name,
                "api_key": args.api_key,
                "api_base": args.api_base,
            },
            "event_policy": {"heartbeat_interval_sec": 15},
        },
        "artifacts": [],
        "callback": {
            "exchange": "engine.event.exchange",
            "routing_key": f"event.{engine_type}",
        },
        "created_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }


if __name__ == "__main__":
    raise SystemExit(main())
