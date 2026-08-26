from __future__ import annotations

import asyncio
import json
import logging
import os
from typing import Any

from app.agents import SpecterAgent
from app.config import Config
from app.specter_sourcecode_engine.models import ScanExecutionRequest
from core.ai_gateway.config import LLMConfig
from core.ops_signal.scan_journal import Tracer, get_global_tracer, set_global_tracer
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
    # 写入环境变量以供 generate_skills_description() 按 scan_mode 过滤技能列表。
    os.environ["SPECTER_SCAN_MODE"] = scan_mode
    max_iterations = int(request.max_iterations or 200)
    preserve_sandbox = (
        (Config.get("specter_preserve_sandbox_container") or "true").lower()
        in {"1", "true", "yes", "on"}
    )
    logger.info(
        "事件=sandbox_retention 说明=沙箱容器保留策略 字段=preserve_container=%s",
        preserve_sandbox,
    )

    root_skills = _normalize_skill_list(request.root_skills)
    injected_skill_contents = {
        skill.id: skill.content for skill in request.injected_skills
    }
    root_skills = _normalize_skill_list([*root_skills, *injected_skill_contents])
    llm_config = LLMConfig(
        scan_mode=scan_mode,
        skills=root_skills,
        inline_skill_contents=injected_skill_contents,
    )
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
    if request.injected_skills:
        for skill in request.injected_skills:
            logger.info(
                "事件=skill_bundle_injected 说明=已向RootAgent初始提示词注入控制平面技能 "
                "字段=id=%s,name=%s,engine_type=%s,version=%s,sha256=%s（技能正文不在终端打印）",
                skill.id,
                skill.name,
                skill.engine_type,
                skill.version,
                skill.sha256 or "未提供",
            )
    else:
        logger.info("事件=skill_bundle_injected 说明=本次任务未收到控制平面技能快照")
    if request.instruction:
        logger.info(
            "",
            extra={
                "log_block_title": "前端注入提示词",
                "log_block_sections": [
                    ("完整内容", request.instruction),
                ],
            },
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

        if active_tracer.final_scan_result:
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
    max_iterations = int(request.max_iterations or 200)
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
    category: str = "runtime",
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
