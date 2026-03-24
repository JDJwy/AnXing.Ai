from __future__ import annotations

import argparse
import json
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from app.specter_sourcecode_engine.config import (
    SpecterControlPlaneBridgeConfig,
    load_engine_config,
)
from app.specter_sourcecode_engine.publisher import import_pika


@dataclass(frozen=True)
class HealthStatus:
    """引擎健康检查结果。"""

    ok: bool
    checks: dict[str, dict[str, Any]]


def run_healthcheck(
    *,
    config: SpecterControlPlaneBridgeConfig,
    check_rabbitmq: bool,
) -> HealthStatus:
    """执行引擎健康检查。"""
    checks = {
        "workdir": _check_workdir(workdir=config.workdir),
    }
    if check_rabbitmq:
        checks["rabbitmq"] = _check_rabbitmq(rabbitmq_url=config.rabbitmq_url)

    ok = all(item.get("ok") is True for item in checks.values())
    return HealthStatus(ok=ok, checks=checks)


def main(argv: list[str] | None = None) -> int:
    """健康检查命令入口。"""
    parser = argparse.ArgumentParser(description="源码引擎 control-plane bridge 健康检查")
    parser.add_argument(
        "--check-rabbitmq",
        action="store_true",
        help="额外检查 RabbitMQ 连通性。",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="以 JSON 格式输出结果。",
    )
    args = parser.parse_args(argv)

    status = run_healthcheck(
        config=load_engine_config(),
        check_rabbitmq=args.check_rabbitmq,
    )
    payload = asdict(status)
    if args.json:
        print(json.dumps(payload, ensure_ascii=False))
    else:
        print(_format_text_report(status=status))
    return 0 if status.ok else 1


def _check_workdir(*, workdir: Path) -> dict[str, Any]:
    workdir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=workdir, prefix="health-", delete=True):
        pass
    return {
        "ok": True,
        "workdir": str(workdir),
    }


def _check_rabbitmq(*, rabbitmq_url: str) -> dict[str, Any]:
    pika = import_pika()
    parameters = pika.URLParameters(rabbitmq_url)
    parameters.connection_attempts = 1
    parameters.retry_delay = 0.0
    parameters.socket_timeout = 3
    parameters.stack_timeout = 3
    parameters.blocked_connection_timeout = 3

    connection = None
    try:
        connection = pika.BlockingConnection(parameters)
        return {
            "ok": True,
            "url": rabbitmq_url,
        }
    except Exception as exc:
        return {
            "ok": False,
            "url": rabbitmq_url,
            "error": str(exc),
        }
    finally:
        if connection is not None and connection.is_open:
            connection.close()


def _format_text_report(*, status: HealthStatus) -> str:
    lines = ["源码引擎 control-plane bridge 健康检查"]
    for name, check in status.checks.items():
        state = "OK" if check.get("ok") else "FAILED"
        detail = ", ".join(f"{key}={value}" for key, value in check.items() if key != "ok")
        lines.append(f"- {name}: {state}" + (f" ({detail})" if detail else ""))
    return "\n".join(lines)


if __name__ == "__main__":
    raise SystemExit(main())
