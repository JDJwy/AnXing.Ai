from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from app.agents import SpecterAgent
from app.config import Config
from app.specter_sourcecode_engine.models import ScanExecutionRequest
from core.ai_gateway.config import LLMConfig
from core.ops_signal.scan_journal import Tracer, get_global_tracer, set_global_tracer
from core.rag import build_scan_rag
from core.sandbox import cleanup_runtime


logger = logging.getLogger(__name__)


class ScanExecutionFailedError(RuntimeError):
    """源码扫描执行失败。"""

    def __init__(self, message: str, *, details: Any | None = None) -> None:
        super().__init__(message)
        self.details = details


def execute_scan_request(
    request: ScanExecutionRequest,
    *,
    tracer: Tracer | None = None,
) -> None:
    """执行 bridge 内部的源码扫描编排。"""
    logger.info("事件=scan_config 说明=初始化桥接扫描配置")

    scan_config = _build_scan_config(request)
    scan_mode = request.scan_mode
    max_iterations = int(request.max_iterations or 300)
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

    active_tracer = tracer or Tracer(request.run_name)
    active_tracer.set_scan_config(scan_config)
    _bind_vulnerability_logging(active_tracer)
    set_global_tracer(active_tracer)

    logger.info("事件=scan_mode 说明=扫描模式 字段=mode=%s", scan_mode)
    if request.instruction:
        logger.info("事件=instructions 说明=收到桥接自定义指令")

    rag_summary = _prepare_rag_summary(request=request, tracer=active_tracer)
    if rag_summary is not None:
        scan_config["rag_summary"] = rag_summary
        active_tracer.set_scan_config(scan_config)

    try:
        _notify_tracer_stage(active_tracer, "running_scan", message="开始执行扫描任务")
        agent = SpecterAgent(agent_config)
        result = asyncio.run(agent.execute_scan(scan_config))

        if isinstance(result, dict) and not result.get("success", True):
            error_msg = str(result.get("error", "Unknown error"))
            error_details = result.get("details")
            logger.info("事件=scan_failed 说明=扫描失败 字段=error=%s", error_msg)
            if error_details:
                logger.info(
                    "事件=scan_failed_detail 说明=失败详情 字段=details=%s",
                    error_details,
                )
            raise ScanExecutionFailedError(error_msg, details=error_details)

        if active_tracer.final_scan_result:
            logger.info(
                "事件=scan_result 说明=扫描最终结果 字段=result=%s",
                active_tracer.final_scan_result,
            )
        logger.info("事件=scan_complete 说明=桥接扫描执行完成")
    except Exception as exc:
        logger.exception("事件=scan_exception 说明=扫描异常")
        logger.info("事件=scan_exception 说明=扫描异常 字段=error=%s", exc)
        _dump_tracer_diagnostics()
        raise
    finally:
        active_tracer.cleanup()
        cleanup_runtime()


def _build_scan_config(request: ScanExecutionRequest) -> dict[str, Any]:
    max_iterations = int(request.max_iterations or 300)
    return {
        "scan_id": request.run_name,
        "targets": request.targets_info,
        "user_instructions": request.instruction or "",
        "run_name": request.run_name,
        "max_iterations": max_iterations,
    }


def _bind_vulnerability_logging(tracer: Tracer) -> None:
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
        return

    def chain_vulnerability_callbacks(report: dict[str, Any]) -> None:
        display_vulnerability(report)
        existing_vulnerability_callback(report)

    tracer.vulnerability_found_callback = chain_vulnerability_callbacks


def _prepare_rag_summary(
    *,
    request: ScanExecutionRequest,
    tracer: Tracer,
) -> dict[str, Any] | None:
    rag_auto_index = (Config.get("rag_auto_index") or "true").lower() != "false"
    rag_build_mode = (Config.get("rag_build_mode") or "auto").strip().lower()
    if rag_build_mode not in {"auto", "force", "off"}:
        logger.warning(
            "事件=rag_build_mode_invalid 说明=RAG构建模式无效，回退auto 字段=rag_build_mode=%s",
            rag_build_mode,
        )
        rag_build_mode = "auto"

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
            rag_summary = asyncio.run(
                build_scan_rag(
                    scan_id=request.run_name,
                    local_sources=request.local_sources,
                    build_mode=rag_build_mode,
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
            return rag_summary
        except Exception:
            logger.exception("事件=rag_index_failed 说明=AST RAG知识库构建失败")
            return {
                "enabled": False,
                "reason": "index_build_failed",
                "message": (
                    "AST RAG indexing failed. Continue the scan with terminal and "
                    "keyword search tools."
                ),
            }

    if request.local_sources:
        reason = "disabled" if not rag_auto_index else "build_mode_off"
        message = (
            "AST RAG auto indexing is disabled by RAG_AUTO_INDEX."
            if not rag_auto_index
            else "AST RAG auto indexing is disabled by RAG_BUILD_MODE=off."
        )
        return {
            "enabled": False,
            "reason": reason,
            "message": message,
        }

    return None


def _dump_tracer_diagnostics() -> None:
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


def _notify_tracer_stage(tracer: Tracer, stage: str, **payload: Any) -> None:
    notifier = getattr(tracer, "notify_stage", None)
    if callable(notifier):
        notifier(stage, payload)
