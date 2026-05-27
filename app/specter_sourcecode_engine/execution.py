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
    preserve_runtime: bool = False,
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

    root_skills = _normalize_skill_list(request.root_skills)
    llm_config = LLMConfig(scan_mode=scan_mode, skills=root_skills)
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
    logger.info("事件=root_skills 说明=Root技能加载策略 字段=skills=%s", root_skills)
    if request.instruction:
        logger.info("事件=instructions 说明=收到桥接自定义指令")

    rag_summary = _prepare_rag_summary(request=request, tracer=active_tracer)
    if rag_summary is not None:
        scan_config["rag_summary"] = rag_summary
        active_tracer.set_scan_config(scan_config)
    _emit_scan_retrieval_mode_log(
        tracer=active_tracer,
        rag_summary=rag_summary,
        has_local_sources=bool(request.local_sources),
    )

    scan_succeeded = False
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

        if not active_tracer.final_scan_result:
            logger.info("事件=scan_missing_finish_scan 说明=扫描未通过 finish_scan 生成最终结果")
            raise ScanExecutionFailedError(
                "扫描未通过 finish_scan 生成最终结果, 拒绝写入成功终态。"
            )

        logger.info(
            "事件=scan_result 说明=扫描最终结果 字段=result=%s",
            active_tracer.final_scan_result,
        )
        logger.info("事件=scan_complete 说明=桥接扫描执行完成")
        scan_succeeded = True
    except Exception as exc:
        logger.exception("事件=scan_exception 说明=扫描异常")
        logger.info("事件=scan_exception 说明=扫描异常 字段=error=%s", exc)
        _dump_tracer_diagnostics()
        raise
    finally:
        if preserve_runtime and scan_succeeded:
            active_tracer.save_run_data(mark_complete=True)
        else:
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


def _normalize_skill_list(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    normalized: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str):
            continue
        skill_name = item.strip()
        if not skill_name or skill_name in seen:
            continue
        normalized.append(skill_name)
        seen.add(skill_name)
    return normalized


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
            rag_log_state: dict[str, Any] = {}

            def rag_event_callback(event: dict[str, Any]) -> None:
                _emit_rag_event_log(tracer=tracer, event=event, state=rag_log_state)

            def rag_index_progress_callback(progress: Any) -> None:
                _emit_rag_file_progress(tracer=tracer, progress=progress, state=rag_log_state)

            def rag_embedding_progress_callback(processed: int, total: int) -> None:
                _emit_rag_embedding_progress(
                    tracer=tracer,
                    processed=processed,
                    total=total,
                    state=rag_log_state,
                )

            def rag_storage_progress_callback(processed: int, total: int) -> None:
                _emit_rag_storage_progress(
                    tracer=tracer,
                    processed=processed,
                    total=total,
                    state=rag_log_state,
                )

            rag_summary = asyncio.run(
                build_scan_rag(
                    scan_id=request.run_name,
                    local_sources=request.local_sources,
                    build_mode=rag_build_mode,
                    progress_callback=rag_index_progress_callback,
                    embedding_progress_callback=rag_embedding_progress_callback,
                    storage_progress_callback=rag_storage_progress_callback,
                    rag_event_callback=rag_event_callback,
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
            _emit_rag_summary_log(tracer=tracer, rag_summary=rag_summary)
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
            _emit_tracer_progress_log(
                tracer,
                stage="building_rag",
                level="error",
                code="rag_index_build_failed",
                message="RAG 构建失败，已回退为非 RAG 扫描路径。",
            )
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
        _emit_tracer_progress_log(
            tracer,
            stage="building_rag",
            level="info",
            code=reason,
            message=(
                "RAG 构建已关闭，系统将直接使用源码直查模式。"
                if reason == "build_mode_off"
                else "RAG 自动索引已禁用，系统将直接使用源码直查模式。"
            ),
            meta={"reason": reason, "raw_message": message},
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


def _emit_tracer_progress_log(
    tracer: Tracer,
    *,
    stage: str,
    message: str,
    level: str = "info",
    code: str | None = None,
    category: str = "rag",
    progress: int | None = None,
    meta: dict[str, Any] | None = None,
) -> None:
    emitter = getattr(tracer, "emit_progress_log", None)
    if callable(emitter):
        emitter(
            stage=stage,
            message=message,
            level=level,
            code=code,
            category=category,
            progress=progress,
            meta=meta,
        )


def _rag_user_log_verbosity() -> str:
    value = (Config.get("rag_user_log_verbosity") or "user").strip().lower()
    if value not in {"user", "debug"}:
        return "user"
    return value


def _format_failure_percent(value: Any) -> str:
    try:
        ratio = float(value)
    except (TypeError, ValueError):
        return "n/a"
    ratio = max(0.0, min(ratio, 1.0))
    return f"{ratio * 100:.1f}%"


def _resolve_rag_user_state(rag_summary: dict[str, Any] | None) -> str:
    if not isinstance(rag_summary, dict):
        return "DISABLED"
    if not bool(rag_summary.get("enabled")):
        return "DISABLED"
    health = str(rag_summary.get("rag_health_status") or "").strip().lower()
    if health == "healthy":
        return "READY"
    if health in {"pending_smoke", "degraded"}:
        return "DEGRADED"
    if health == "disabled":
        return "DISABLED"
    return "DEGRADED"


def _emit_scan_retrieval_mode_log(
    *,
    tracer: Tracer,
    rag_summary: dict[str, Any] | None,
    has_local_sources: bool,
) -> None:
    if not has_local_sources:
        return
    user_state = _resolve_rag_user_state(rag_summary)
    rag_backend = ""
    if isinstance(rag_summary, dict):
        rag_backend = str(rag_summary.get("rag_backend") or "").strip().lower()
    message = "本次扫描模式：源码直查（未启用 RAG）"
    level = "info"
    code = "scan_mode_source_only"
    if user_state == "READY":
        message = "本次扫描模式：RAG优先"
        code = "scan_mode_rag_first"
    elif user_state == "DEGRADED":
        if rag_backend == "lexical":
            message = "本次扫描模式：词法检索（BM25-like）+源码直查（交叉验证）"
            code = "scan_mode_lexical_cross_check"
        else:
            message = "本次扫描模式：RAG+源码直查（交叉验证）"
            code = "scan_mode_hybrid_cross_check"
        level = "warning"
    elif isinstance(rag_summary, dict):
        reason = str(rag_summary.get("reason") or "unavailable")
        message = "本次扫描模式：源码直查（RAG不可用）"
        code = f"scan_mode_source_only_{reason}"
    _emit_tracer_progress_log(
        tracer,
        stage="running_scan",
        level=level,
        code=code,
        category="runtime",
        message=message,
    )


def _compute_phase_progress(
    *,
    processed: int,
    total: int,
    start: int,
    end: int,
) -> int:
    if total <= 0:
        return start
    bounded_processed = max(0, min(processed, total))
    ratio = bounded_processed / total
    return start + int((end - start) * ratio)


def _should_emit_rag_phase_progress(
    *,
    state: dict[str, Any],
    key: str,
    processed: int,
    total: int,
) -> bool:
    if total <= 0:
        return False
    bounded_processed = max(0, min(processed, total))
    threshold = max(1, total // 20)
    last_value = int(state.get(key, 0))
    if bounded_processed >= total or bounded_processed - last_value >= threshold:
        state[key] = bounded_processed
        return True
    return False


def _emit_rag_file_progress(
    *,
    tracer: Tracer,
    progress: Any,
    state: dict[str, Any],
) -> None:
    processed_files = int(getattr(progress, "processed_files", 0) or 0)
    total_files = int(getattr(progress, "total_files", 0) or 0)
    if total_files <= 0:
        return
    bounded_processed = max(0, min(processed_files, total_files))
    if bounded_processed not in {1, total_files}:
        return
    state["rag_file_progress_last"] = bounded_processed
    current_file = str(getattr(progress, "current_file", "") or "").strip()
    total_chunks = int(getattr(progress, "total_chunks", 0) or 0)
    message = f"RAG 索引进度：已处理源码文件 {bounded_processed}/{total_files}"
    if current_file:
        message += f"，当前文件 {current_file}"
    progress_value = _compute_phase_progress(
        processed=bounded_processed,
        total=total_files,
        start=20,
        end=28,
    )
    _emit_tracer_progress_log(
        tracer,
        stage="building_rag",
        level="info",
        code="rag_indexing_progress",
        category="rag",
        message=message,
        progress=progress_value,
        meta={
            "processed_files": bounded_processed,
            "total_files": total_files,
            "current_file": current_file,
            "queued_chunks": total_chunks,
        },
    )


def _emit_rag_embedding_progress(
    *,
    tracer: Tracer,
    processed: int,
    total: int,
    state: dict[str, Any],
) -> None:
    if not _should_emit_rag_phase_progress(
        state=state,
        key="rag_embedding_progress_last",
        processed=processed,
        total=total,
    ):
        return
    progress_value = _compute_phase_progress(
        processed=processed,
        total=total,
        start=28,
        end=35,
    )
    _emit_tracer_progress_log(
        tracer,
        stage="building_rag",
        level="info",
        code="rag_embedding_progress",
        category="rag",
        message=f"RAG 向量化进度：已生成嵌入 {processed}/{total}",
        progress=progress_value,
        meta={"processed_chunks": processed, "total_chunks": total},
    )


def _emit_rag_storage_progress(
    *,
    tracer: Tracer,
    processed: int,
    total: int,
    state: dict[str, Any],
) -> None:
    if not _should_emit_rag_phase_progress(
        state=state,
        key="rag_storage_progress_last",
        processed=processed,
        total=total,
    ):
        return
    progress_value = _compute_phase_progress(
        processed=processed,
        total=total,
        start=35,
        end=39,
    )
    _emit_tracer_progress_log(
        tracer,
        stage="building_rag",
        level="info",
        code="rag_storage_progress",
        category="rag",
        message=f"RAG 入库进度：已写入向量 {processed}/{total}",
        progress=progress_value,
        meta={"stored_chunks": processed, "total_chunks": total},
    )


def _emit_rag_event_log(
    *,
    tracer: Tracer,
    event: dict[str, Any],
    state: dict[str, Any] | None = None,
) -> None:
    verbosity = _rag_user_log_verbosity()
    state = state if isinstance(state, dict) else {}
    event_name = str(event.get("event") or "").strip().lower()
    if event_name == "embedding_batch_failed":
        if verbosity == "user":
            if state.get("batch_failed_notice_emitted"):
                return
            state["batch_failed_notice_emitted"] = True
            _emit_tracer_progress_log(
                tracer,
                stage="building_rag",
                level="warning",
                code="rag_embedding_batch_failed",
                message="RAG 嵌入出现异常，系统正在继续构建并自动降噪处理。",
                meta=event,
            )
            return
        batch = event.get("batch")
        total_batches = event.get("total_batches")
        reason = event.get("reason") or "embedding_unavailable"
        status_code = event.get("status_code") or "n/a"
        action = event.get("action") or "continue"
        message = (
            f"RAG批处理失败：batch {batch}/{total_batches}，"
            f"reason={reason}，status={status_code}，action={action}"
        )
        _emit_tracer_progress_log(
            tracer,
            stage="building_rag",
            level="warning",
            code=str(reason),
            message=message,
            meta=event,
        )
        return
    if event_name == "embedding_batch_summary":
        if verbosity == "user":
            failed_batches = int(event.get("failed_batches") or 0)
            if failed_batches <= 0:
                return
            action = str(event.get("action") or "continue")
            failure_percent = _format_failure_percent(event.get("failure_rate"))
            failed_chunks = event.get("failed_chunks")
            total_chunks = event.get("total_chunks")
            if action == "abort":
                message = "RAG 构建已中止，系统将自动切换为源码直查模式继续扫描。"
                level = "error"
                code = "rag_build_aborted_source_fallback"
            else:
                message = (
                    "RAG 构建中出现部分嵌入失败："
                    f"{failed_chunks}/{total_chunks}（约 {failure_percent}）。"
                )
                level = "warning"
                code = "rag_embedding_partial_failure"
            _emit_tracer_progress_log(
                tracer,
                stage="building_rag",
                level=level,
                code=code,
                message=message,
                meta=event,
            )
            return
        failed_batches = event.get("failed_batches")
        total_batches = event.get("total_batches")
        failure_rate = event.get("failure_rate")
        reason = event.get("reason") or "embedding_unavailable"
        action = event.get("action") or "continue"
        first_error_code = event.get("first_error_code") or "n/a"
        message = (
            f"RAG聚合摘要：failed_batches={failed_batches}/{total_batches}，"
            f"failure_rate={failure_rate}，reason={reason}，"
            f"first_error_code={first_error_code}，action={action}"
        )
        level = "error" if str(action) == "abort" else "warning"
        _emit_tracer_progress_log(
            tracer,
            stage="building_rag",
            level=level,
            code=f"rag_{action}",
            message=message,
            meta=event,
        )


def _emit_rag_summary_log(*, tracer: Tracer, rag_summary: dict[str, Any]) -> None:
    health = str(rag_summary.get("rag_health_status") or "unknown").lower()
    policy = str(rag_summary.get("rag_policy") or "n/a")
    rag_backend = str(rag_summary.get("rag_backend") or "").strip().lower()
    indexed_files = rag_summary.get("indexed_files")
    indexed_chunks = rag_summary.get("indexed_chunks")
    embedding_mode = rag_summary.get("embedding_mode")
    failure_percent = _format_failure_percent(rag_summary.get("embedding_failure_rate"))
    failure_threshold_percent = _format_failure_percent(Config.get("rag_embed_fail_threshold"))
    failed_chunks = int(rag_summary.get("embedding_failed_chunks") or 0)
    user_state = _resolve_rag_user_state(rag_summary)
    if user_state == "READY":
        message = (
            "RAG 已就绪：将优先使用 RAG 检索。"
            f"已索引 {indexed_files} 个文件 / {indexed_chunks} 个片段。"
        )
        level = "info"
        code = "rag_ready"
    elif user_state == "DEGRADED":
        if rag_backend == "lexical" and failed_chunks > 0 and failure_percent != "n/a":
            threshold_fragment = ""
            if failure_threshold_percent != "n/a":
                threshold_display = failure_threshold_percent
                if threshold_display.endswith(".0%"):
                    threshold_display = threshold_display[:-3] + "%"
                threshold_fragment = f"（超过{threshold_display}阈值）"
            message = (
                "RAG 构建已降级："
                f"已索引 {indexed_files} 个文件 / {indexed_chunks} 个片段，"
                f"嵌入失败约{failure_percent}{threshold_fragment}，"
                "已退出本次向量RAG构建，将使用词法检索（BM25-like）+源码直查交叉验证。"
            )
        else:
            failure_fragment = ""
            if failed_chunks > 0 and failure_percent != "n/a":
                failure_fragment = f"，嵌入失败约{failure_percent}"
            message = (
                "RAG 可用质量需要模型调用工具验证：本次将使用 RAG+源码直查交叉验证。"
                f"已索引 {indexed_files} 个文件 / {indexed_chunks} 个片段"
                f"{failure_fragment}。"
            )
        level = "warning"
        code = "rag_degraded"
    else:
        message = "RAG 不可用：已自动切换为源码直查模式，扫描将继续执行。"
        if failed_chunks > 0:
            message += f"本次嵌入失败约 {failure_percent}。"
        level = "warning"
        code = "rag_disabled"
    _emit_tracer_progress_log(
        tracer,
        stage="building_rag",
        level=level,
        code=code,
        message=message,
        meta={
            "health": health,
            "policy": policy,
            "indexed_files": indexed_files,
            "indexed_chunks": indexed_chunks,
            "embedding_mode": embedding_mode,
            "failed_chunks": failed_chunks,
            "failure_rate": rag_summary.get("embedding_failure_rate"),
            "user_state": user_state,
        },
    )
