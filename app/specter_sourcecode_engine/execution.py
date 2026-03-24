from __future__ import annotations

import asyncio
import atexit
import json
import logging
import signal
import sys
from typing import Any

from app.agents import SpecterAgent
from app.config import Config
from app.specter_sourcecode_engine.models import ScanExecutionRequest
from core.ai_gateway.config import LLMConfig
from core.ops_signal.scan_journal import Tracer, get_global_tracer, set_global_tracer
from core.rag import build_scan_rag
from rich.console import Console
from rich.progress import BarColumn, Progress, SpinnerColumn, TaskProgressColumn, TextColumn


logger = logging.getLogger(__name__)


class NullRagBuildProgress:
    def __enter__(self) -> "NullRagBuildProgress":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None

    def on_file_progress(self, progress_update: Any) -> None:
        return None

    def on_embedding_progress(self, processed: int, total: int) -> None:
        return None

    def on_storage_progress(self, processed: int, total: int) -> None:
        return None


class RagBuildProgress:
    def __init__(self) -> None:
        self.console = Console()
        self.progress = Progress(
            SpinnerColumn(),
            TextColumn("{task.description}"),
            BarColumn(),
            TaskProgressColumn(),
            console=self.console,
            transient=True,
        )
        self._file_task: int | None = None
        self._embedding_task: int | None = None
        self._storage_task: int | None = None

    def __enter__(self) -> "RagBuildProgress":
        self.progress.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.progress.stop()

    def on_file_progress(self, progress_update: Any) -> None:
        total = max(int(getattr(progress_update, "total_files", 0) or 0), 1)
        current_file = getattr(progress_update, "current_file", "") or "Scanning files"
        description = f"RAG scan files: {current_file[-60:]}"
        if self._file_task is None:
            self._file_task = self.progress.add_task(description, total=total)
        self.progress.update(
            self._file_task,
            total=total,
            completed=int(getattr(progress_update, "processed_files", 0) or 0),
            description=description,
        )

    def on_embedding_progress(self, processed: int, total: int) -> None:
        total = max(total, 1)
        if self._embedding_task is None:
            self._embedding_task = self.progress.add_task("RAG embed chunks", total=total)
        self.progress.update(self._embedding_task, total=total, completed=processed)

    def on_storage_progress(self, processed: int, total: int) -> None:
        total = max(total, 1)
        if self._storage_task is None:
            self._storage_task = self.progress.add_task("RAG store vectors", total=total)
        self.progress.update(self._storage_task, total=total, completed=processed)


def build_scan_execution_request(args: Any) -> ScanExecutionRequest:
    """从调用方上下文构建共享扫描执行请求。"""
    return ScanExecutionRequest(
        run_name=str(args.run_name),
        targets_info=list(getattr(args, "targets_info", [])),
        scan_mode=str(getattr(args, "scan_mode", "deep")),
        instruction=str(getattr(args, "instruction", "") or ""),
        local_sources=list(getattr(args, "local_sources", []) or []),
        max_iterations=int(getattr(args, "max_iterations", 300) or 300),
        non_interactive=bool(getattr(args, "non_interactive", True)),
        disable_rag_progress=bool(getattr(args, "disable_rag_progress", False)),
    )


def execute_scan_request(
    request: ScanExecutionRequest,
    *,
    tracer: Tracer | None = None,
    install_signal_handlers: bool = True,
) -> None:  # noqa: PLR0915
    """执行共享扫描入口，供 CLI 与 MQ worker 共同调用。"""
    logger.info("事件=scan_config 说明=初始化扫描配置")

    scan_mode = request.scan_mode
    max_iterations = int(request.max_iterations or 300)
    scan_config = {
        "scan_id": request.run_name,
        "targets": request.targets_info,
        "user_instructions": request.instruction or "",
        "run_name": request.run_name,
        "max_iterations": max_iterations,
    }
    preserve_sandbox = (
        (Config.get("specter_preserve_sandbox_container") or "true").lower()
        in {"1", "true", "yes", "on"}
    )
    logger.info(
        "事件=sandbox_retention 说明=沙箱容器保留策略 字段=preserve_container=%s",
        preserve_sandbox,
    )

    llm_config = LLMConfig(scan_mode=scan_mode)
    agent_config = {
        "llm_config": llm_config,
        "max_iterations": max_iterations,
        "non_interactive": request.non_interactive,
    }

    if request.local_sources:
        agent_config["local_sources"] = request.local_sources

    tracer = tracer or Tracer(request.run_name)
    tracer.set_scan_config(scan_config)

    def display_vulnerability(report: dict[str, Any]) -> None:
        report_id = report.get("id", "unknown")
        title = report.get("title", "")
        severity = str(report.get("severity", "")).upper()
        logger.info(
            "事件=vulnerability_found 说明=发现漏洞 字段=id=%s,severity=%s,title=%s",
            report_id,
            severity,
            title,
        )

    existing_vulnerability_callback = tracer.vulnerability_found_callback
    if existing_vulnerability_callback is None:
        tracer.vulnerability_found_callback = display_vulnerability
    else:

        def chain_vulnerability_callbacks(report: dict[str, Any]) -> None:
            display_vulnerability(report)
            existing_vulnerability_callback(report)

        tracer.vulnerability_found_callback = chain_vulnerability_callbacks

    def cleanup_on_exit() -> None:
        from core.sandbox import cleanup_runtime

        tracer.cleanup()
        cleanup_runtime()

    def signal_handler(_signum: int, _frame: Any) -> None:
        tracer.cleanup()
        sys.exit(1)

    atexit.register(cleanup_on_exit)
    if install_signal_handlers:
        signal.signal(signal.SIGINT, signal_handler)
        signal.signal(signal.SIGTERM, signal_handler)
        if hasattr(signal, "SIGHUP"):
            signal.signal(signal.SIGHUP, signal_handler)

    set_global_tracer(tracer)

    logger.info("事件=scan_mode 说明=扫描模式 字段=mode=%s", scan_mode)
    if request.instruction:
        logger.info("事件=instructions 说明=收到用户自定义指令")

    rag_auto_index = (Config.get("rag_auto_index") or "true").lower() != "false"
    rag_build_mode = (Config.get("rag_build_mode") or "auto").strip().lower()
    if rag_build_mode not in {"auto", "force", "off"}:
        logger.warning(
            "事件=rag_build_mode_invalid 说明=RAG构建模式无效，回退auto 字段=rag_build_mode=%s",
            rag_build_mode,
        )
        rag_build_mode = "auto"
    rag_summary: dict[str, Any] | None = None
    if rag_auto_index and rag_build_mode != "off" and request.local_sources:
        logger.info(
            "事件=rag_index_prepare 说明=为白盒目标构建AST RAG知识库 字段=scan_id=%s,sources=%s,build_mode=%s",
            request.run_name,
            len(request.local_sources),
            rag_build_mode,
        )
        try:
            _notify_tracer_stage(
                tracer,
                "building_rag",
                message="开始构建 AST RAG 知识库",
                source_count=len(request.local_sources),
                build_mode=rag_build_mode,
            )
            rag_progress_cls = NullRagBuildProgress if request.disable_rag_progress else RagBuildProgress
            with rag_progress_cls() as rag_progress:
                rag_summary = asyncio.run(
                    build_scan_rag(
                        scan_id=request.run_name,
                        local_sources=request.local_sources,
                        build_mode=rag_build_mode,
                        progress_callback=rag_progress.on_file_progress,
                        embedding_progress_callback=rag_progress.on_embedding_progress,
                        storage_progress_callback=rag_progress.on_storage_progress,
                    )
                )
            logger.info(
                "事件=rag_index_ready 说明=AST RAG知识库构建完成 字段=enabled=%s,files=%s,chunks=%s,provider=%s,model=%s,mode=%s,health=%s,policy=%s",
                rag_summary.get("enabled"),
                rag_summary.get("indexed_files"),
                rag_summary.get("indexed_chunks"),
                rag_summary.get("embedding_provider"),
                rag_summary.get("embedding_model"),
                rag_summary.get("embedding_mode"),
                rag_summary.get("rag_health_status"),
                rag_summary.get("rag_policy"),
            )
            if rag_summary.get("rag_health_status") == "degraded":
                logger.warning(
                    "事件=rag_degraded 说明=RAG质量降级需交叉验证 字段=health=%s,policy=%s",
                    rag_summary.get("rag_health_status"),
                    rag_summary.get("rag_policy"),
                )
            if rag_summary.get("rag_health_status") == "disabled":
                logger.warning(
                    "事件=rag_disabled 说明=RAG被禁用 字段=health=%s,policy=%s",
                    rag_summary.get("rag_health_status"),
                    rag_summary.get("rag_policy"),
                )
        except Exception:
            logger.exception("事件=rag_index_failed 说明=AST RAG知识库构建失败")
            rag_summary = {
                "enabled": False,
                "reason": "index_build_failed",
                "message": (
                    "AST RAG indexing failed. Continue the scan with terminal and "
                    "keyword search tools."
                ),
            }
    elif request.local_sources:
        reason = "disabled" if not rag_auto_index else "build_mode_off"
        message = (
            "AST RAG auto indexing is disabled by RAG_AUTO_INDEX."
            if not rag_auto_index
            else "AST RAG auto indexing is disabled by RAG_BUILD_MODE=off."
        )
        rag_summary = {
            "enabled": False,
            "reason": reason,
            "message": message,
        }

    if rag_summary is not None:
        scan_config["rag_summary"] = rag_summary
        tracer.set_scan_config(scan_config)

    try:
        _notify_tracer_stage(tracer, "running_scan", message="开始执行扫描任务")
        agent = SpecterAgent(agent_config)
        result = asyncio.run(agent.execute_scan(scan_config))

        if isinstance(result, dict) and not result.get("success", True):
            error_msg = result.get("error", "Unknown error")
            error_details = result.get("details")
            logger.info("事件=scan_failed 说明=扫描失败 字段=error=%s", error_msg)
            if error_details:
                logger.info(
                    "事件=scan_failed_detail 说明=失败详情 字段=details=%s",
                    error_details,
                )
            sys.exit(1)

    except Exception as e:
        logger.exception("事件=scan_exception 说明=扫描异常")
        logger.info("事件=scan_exception 说明=扫描异常 字段=error=%s", e)

        tracer_instance = get_global_tracer()
        if tracer_instance and getattr(tracer_instance, "scan_config", None):
            logger.info("事件=scan_config_dump 说明=输入参数")
            logger.info(
                "事件=scan_config_dump 说明=输入参数 字段=config=%s",
                json.dumps(tracer_instance.scan_config, ensure_ascii=False, indent=2),
            )

        if tracer_instance and getattr(tracer_instance, "last_llm_tool_calls", None):
            logger.info("事件=llm_tool_calls 说明=模型工具调用")
            logger.info(
                "事件=llm_tool_calls 说明=模型工具调用 字段=calls=%s",
                tracer_instance.last_llm_tool_calls,
            )

        if tracer_instance and getattr(tracer_instance, "last_tool_results", None):
            logger.info("事件=tool_results 说明=工具执行结果")
            for item in tracer_instance.last_tool_results:
                logger.info("事件=tool_result 说明=工具执行结果 字段=result=%s", item)

        raise

    if tracer.final_scan_result:
        logger.info("事件=scan_result 说明=扫描最终结果 字段=result=%s", tracer.final_scan_result)

    logger.info("事件=scan_complete 说明=扫描执行完成")


def _notify_tracer_stage(tracer: Tracer, stage: str, **payload: Any) -> None:
    notifier = getattr(tracer, "notify_stage", None)
    if callable(notifier):
        notifier(stage, payload)
