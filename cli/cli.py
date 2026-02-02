import atexit
import json
import logging
import signal
import sys
from typing import Any

from strix.telemetry import get_global_tracer

from strix.agents.StrixAgent import StrixAgent
from strix.llm.config import LLMConfig
from strix.telemetry.tracer import Tracer, set_global_tracer

from .utils import format_vulnerability_report


def run_cli(args: Any) -> None:  # noqa: PLR0915
    logger = logging.getLogger(__name__)
    debug_enabled = bool(getattr(args, "debug", False))
    flow_prefix = "【流程】"

    def debug_log(message: str, *params: Any) -> None:
        if debug_enabled:
            logger.debug(message, *params)

    print(f"{flow_prefix} 初始化扫描配置")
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
        "non_interactive": True,
    }

    if getattr(args, "local_sources", None):
        agent_config["local_sources"] = args.local_sources

    tracer = Tracer(args.run_name)
    tracer.set_scan_config(scan_config)

    def display_vulnerability(report: dict[str, Any]) -> None:
        """
          关键点：

  - 入参 report 是一个漏洞报告（title/severity/cvss/description 等字段）。
  - 逐字段检查是否存在，存在就按固定顺序追加到 Text。
  - 使用不同颜色/样式强调：
      - 标题用 bold #ea580c
      - 字段名用 bold #4ade80
      - 严重性、CVSS 用颜色映射（get_severity_color / get_cvss_color）。
  - 对 “CVSS 向量” 用字段拼成 AV/AC/PR/... 的形式。
  - 描述/影响/技术分析/PoC 等多段落展示。
  - code_* 和 poc_script_code 走 dim 样式，类似“代码块”。

  一句话：把漏洞报告内容渲染成 CLI 里带颜色、有层次的文本输出。

        """
        vuln_text = format_vulnerability_report(report)

    tracer.vulnerability_found_callback = display_vulnerability

    def cleanup_on_exit() -> None:
        from strix.runtime import cleanup_runtime
        """
        • 这是一个“把扫描结果落盘”的函数，负责把最终报告和漏洞详情写到 strix_runs/<run_id>/ 目录里。

  核心做的事：

  - 计算/创建运行目录：run_dir = self.get_run_dir()，必要时更新结束时间。
  - 如果有 final_scan_result，写成 penetration_test_report.md（带生成时间）。
  - 如果有 vulnerability_reports：
      - 创建 vulnerabilities/ 子目录。
      - 只把新的报告写成单独的 vuln-xxxx.md 文件（避免重复写入）。
      - 按严重性 + 时间排序，生成 vulnerabilities.csv 索引。
  - 全程写日志，异常会 catch 并记录。

  一句话：把扫描的最终报告 + 每个漏洞的 markdown + CSV 索引持久化到本地 run 目录。
        """
        tracer.cleanup()
        cleanup_runtime()

    def signal_handler(_signum: int, _frame: Any) -> None:
        tracer.cleanup()
        sys.exit(1)

    """
    • 这段是“进程退出时的清理和信号处理”：

  - cleanup_on_exit()：正常退出时执行，调用 tracer.cleanup()（落盘/收尾）和 cleanup_runtime()（清理运行时/沙箱等）。
  - signal_handler()：收到中断/终止信号时执行，同样先 tracer.cleanup()，再 sys.exit(1) 退出。
  - atexit.register(cleanup_on_exit)：确保程序正常退出时会跑清理。
  - signal.signal(SIGINT/SIGTERM[/SIGHUP])：拦截 Ctrl+C、终止、挂起信号，走统一的清理逻辑。

  一句话：保证无论正常退出还是被信号打断，都能清理运行时并保存 tracer 数据。

    """
    atexit.register(cleanup_on_exit)
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, signal_handler)

    set_global_tracer(tracer)


    print(scan_mode,"Scan mode")
    if args.instruction:
        print("Custom instructions provided")
    if getattr(args, "local_sources", None):
        print("Local sources:", len(args.local_sources))
    print("Agent config: ", agent_config)

    try:
        agent = StrixAgent(agent_config)
        result = agent.execute_scan(scan_config)
        if isinstance(result, dict) and not result.get("success", True):
            error_msg = result.get("error", "Unknown error")
            error_details = result.get("details")
            print()
            print(f"Penetration test failed: {error_msg}")
            if error_details:
                print(error_details)
            print()
            sys.exit(1)
    except Exception as e:
        logger.exception("Error during penetration test")
        print(f"Error during penetration test: {e}")
        tracer = get_global_tracer()
        if tracer and getattr(tracer, "scan_config", None):
            print("输入参数:")
            print(json.dumps(tracer.scan_config, ensure_ascii=False, indent=2))
        if tracer and getattr(tracer, "last_llm_tool_calls", None):
            print("模型工具调用(<tool>):")
            print(tracer.last_llm_tool_calls)
        if tracer and getattr(tracer, "last_tool_results", None):
            print("工具执行结果:")
            for item in tracer.last_tool_results:
                print(item)
        raise

    if tracer.final_scan_result:
        print(tracer.final_scan_result)
    print(f"{flow_prefix} 扫描执行完成")
