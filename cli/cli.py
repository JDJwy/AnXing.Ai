import asyncio
import atexit
import json
import logging
import signal
import sys
from typing import Any

from app.agents import SpecterAgent
from app.agents.skill_policy import derive_root_skills
from app.config import Config
from core.ai_gateway.config import LLMConfig
from core.ops_signal.scan_journal import Tracer, get_global_tracer, set_global_tracer
from rich.console import Console


logger = logging.getLogger(__name__)


def _notify_tracer_stage(tracer: Tracer, stage: str, **payload: Any) -> None:
    notifier = getattr(tracer, "notify_stage", None)
    if callable(notifier):
        notifier(stage, payload)


def run_cli(
    args: Any,
    *,
    tracer: Tracer | None = None,
    install_signal_handlers: bool = True,
) -> None:
    logger.info("事件=scan_config 说明=初始化扫描配置")

    scan_mode = getattr(args, "scan_mode", "c_project")
    max_iterations = int(getattr(args, "max_iterations", 200) or 200)
    scan_config = {
        "scan_id": args.run_name,
        "targets": args.targets_info,
        "user_instructions": args.instruction or "",
        "run_name": args.run_name,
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

    root_skills = derive_root_skills(args.targets_info, mode_name=scan_mode)
    llm_config = LLMConfig(scan_mode=scan_mode, skills=root_skills)
    # 使用模式配置的 max_iterations 作为默认值
    final_max_iterations = max_iterations
    if max_iterations == 200 and llm_config.mode_config:
        final_max_iterations = llm_config.mode_config.max_iterations
    agent_config = {
        "llm_config": llm_config,
        "max_iterations": final_max_iterations,
        "non_interactive": True,
        "scan_targets": args.targets_info,
    }
    logger.info("事件=root_skills 说明=Root技能加载策略 字段=skills=%s", root_skills)

    if getattr(args, "local_sources", None):
        agent_config["local_sources"] = args.local_sources

    tracer = tracer or Tracer(args.run_name)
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
    if args.instruction:
        logger.info("事件=instructions 说明=收到用户自定义指令")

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