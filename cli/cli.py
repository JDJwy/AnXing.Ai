import atexit
import json
import logging
import signal
import sys
from typing import Any

from core.telemetry import get_global_tracer

from app.agents import SpecterAgent
from core.llm.config import LLMConfig
from core.telemetry.tracer import Tracer, set_global_tracer

from .utils import format_vulnerability_report


def run_cli(args: Any) -> None:  # noqa: PLR0915
    logger = logging.getLogger(__name__)
    logger.info("事件=scan_config 说明=初始化扫描配置")
    scan_mode = getattr(args, "scan_mode", "deep")

    scan_config = {
        "scan_id": args.run_name,
        "targets": args.targets_info,
        "user_instructions": args.instruction or "",
        "run_name": args.run_name,
    }

    llm_config = LLMConfig(scan_mode=scan_mode)
    agent_config = {
        "llm_config": llm_config,
        "max_iterations": 300,
    }

    if getattr(args, "local_sources", None):
        agent_config["local_sources"] = args.local_sources

    tracer = Tracer(args.run_name)
    tracer.set_scan_config(scan_config)

    def display_vulnerability(report: dict[str, Any]) -> None:
        """
        一句话：把漏洞报告内容渲染成 CLI 里带颜色、有层次的文本输出。

          - 入参 report 是一个漏洞报告（title/severity/cvss/description 等字段）。
          - 逐字段检查是否存在，存在就按固定顺序追加到 Text。
          - 使用不同颜色/样式强调：
              - 标题用 bold #ea580c
              - 字段名用 bold #4ade80
              - 严重性、CVSS 用颜色映射（get_severity_color / get_cvss_color）。
          - 对 “CVSS 向量” 用字段拼成 AV/AC/PR/... 的形式。
          - 描述/影响/技术分析/PoC 等多段落展示。
          - code_* 和 poc_script_code 走 dim 样式，类似“代码块”。
        """
        vuln_text = format_vulnerability_report(report)

    tracer.vulnerability_found_callback = display_vulnerability

    def cleanup_on_exit() -> None:
        from core.sandbox import cleanup_runtime
        """
        • 这是一个“把扫描结果落盘”的函数，负责把最终报告和漏洞详情写到 specter_runs/<run_id>/ 目录里。
            一句话：把扫描的最终报告 + 每个漏洞的 markdown + CSV 索引持久化到本地 run 目录。

          - 计算/创建运行目录：run_dir = self.get_run_dir()，必要时更新结束时间。
          - 如果有 final_scan_result，写成 penetration_test_report.md（带生成时间）。
          - 如果有 vulnerability_reports：
              - 创建 vulnerabilities/ 子目录。
              - 只把新的报告写成单独的 vuln-xxxx.md 文件（避免重复写入）。
              - 按严重性 + 时间排序，生成 vulnerabilities.csv 索引。
          - 全程写日志，异常会 catch 并记录。
        """
        tracer.cleanup()
        cleanup_runtime()

    def signal_handler(_signum: int, _frame: Any) -> None:
        """
        • 这段是“进程退出时的清理和信号处理”：
        一句话：保证无论正常退出还是被信号打断，都能清理运行时并保存 tracer 数据。

          - cleanup_on_exit()：正常退出时执行，调用 tracer.cleanup()（落盘/收尾）和 cleanup_runtime()（清理运行时/沙箱等）。
          - signal_handler()：收到中断/终止信号时执行，同样先 tracer.cleanup()，再 sys.exit(1) 退出。
          - atexit.register(cleanup_on_exit)：确保程序正常退出时会跑清理。
          - signal.signal(SIGINT/SIGTERM[/SIGHUP])：拦截 Ctrl+C、终止、挂起信号，走统一的清理逻辑。

        """
        tracer.cleanup()
        sys.exit(1)

    atexit.register(cleanup_on_exit)
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, signal_handler)

    set_global_tracer(tracer)

    logger.info("事件=scan_mode 说明=扫描模式 字段=mode=%s", scan_mode)
    if args.instruction:
        logger.info("事件=instructions 说明=收到用户自定义指令")
    try:
        agent = SpecterAgent(agent_config)
        result = agent.execute_scan(scan_config)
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
        tracer = get_global_tracer()
        if tracer and getattr(tracer, "scan_config", None):
            logger.info("事件=scan_config_dump 说明=输入参数")
            logger.info(
                "事件=scan_config_dump 说明=输入参数 字段=config=%s",
                json.dumps(tracer.scan_config, ensure_ascii=False, indent=2),
            )
        if tracer and getattr(tracer, "last_llm_tool_calls", None):
            logger.info("事件=llm_tool_calls 说明=模型工具调用")
            logger.info(
                "事件=llm_tool_calls 说明=模型工具调用 字段=calls=%s",
                tracer.last_llm_tool_calls,
            )
        if tracer and getattr(tracer, "last_tool_results", None):
            logger.info("事件=tool_results 说明=工具执行结果")
            for item in tracer.last_tool_results:
                logger.info("事件=tool_result 说明=工具执行结果 字段=result=%s", item)
        raise

    if tracer.final_scan_result:
        logger.info(
            "事件=scan_result 说明=扫描最终结果 字段=result=%s",
            tracer.final_scan_result,
        )
    logger.info("事件=scan_complete 说明=扫描执行完成")
