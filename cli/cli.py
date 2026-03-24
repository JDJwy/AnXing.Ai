from typing import Any

from core.ops_signal.scan_journal import Tracer

from app.specter_sourcecode_engine.execution import (
    build_scan_execution_request,
    execute_scan_request,
)


def run_cli(
    args: Any,
    *,
    tracer: Tracer | None = None,
    install_signal_handlers: bool = True,
) -> None:
    request = build_scan_execution_request(args)
    execute_scan_request(
        request,
        tracer=tracer,
        install_signal_handlers=install_signal_handlers,
    )
