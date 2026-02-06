#!/usr/bin/env python3
"""
Agent Interface
"""

import argparse
import atexit
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import litellm
from docker.errors import DockerException

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.config import Config
from cli.cli import run_cli  # noqa: E402
from cli.utils import (  # noqa: E402
    assign_workspace_subdirs,
    build_final_stats_text,
    check_docker_connection,
    clone_repository,
    collect_local_sources,
    generate_run_name,
    image_exists,
    infer_target_type,
    validate_llm_response,
)
from core.utils.logging import get_logger, setup_logging  # noqa: E402
from core.telemetry.tracer import get_global_tracer  # noqa: E402

logger = get_logger(__name__)


def _close_litellm_clients() -> None:
    cache = getattr(litellm, "in_memory_llm_clients_cache", None)
    if cache is None:
        return
    cache_dict = getattr(cache, "cache_dict", None)
    if not isinstance(cache_dict, dict):
        return
    for client in list(cache_dict.values()):
        close = getattr(client, "close", None)
        if callable(close):
            try:
                close()
            except Exception:  # noqa: BLE001
                logger.debug("litellm httpx client close failed", exc_info=True)


atexit.register(_close_litellm_clients)

def validate_environment() -> None:  # noqa: PLR0912, PLR0915
    missing_required_vars = []
    missing_optional_vars = []
    if not Config.get("specter_llm"):
        missing_required_vars.append("SPECTER_LLM")

    has_base_url = any(
        [
            Config.get("llm_api_base"),
            Config.get("openai_api_base"),
            Config.get("litellm_base_url"),
            Config.get("ollama_api_base"),
        ]
    )

    if not Config.get("llm_api_key"):
        missing_optional_vars.append("LLM_API_KEY")

    if not has_base_url:
        missing_optional_vars.append("LLM_API_BASE")

    if not Config.get("specter_reasoning_effort"):
        missing_optional_vars.append("SPECTER_REASONING_EFFORT")

    if missing_required_vars:
        required_text = ", ".join(missing_required_vars)
        if missing_optional_vars:
            optional_text = ", ".join(missing_optional_vars)
            logger.error(
                "事件=env_check 说明=环境变量校验失败 字段=required_missing=%s,optional_missing=%s",
                required_text,
                optional_text,
            )
        else:
            logger.error(
                "事件=env_check 说明=环境变量校验失败 字段=required_missing=%s",
                required_text,
            )
        sys.exit(1)


def check_docker_installed() -> None:
    if shutil.which("docker") is None:
        logger.error("事件=docker_check 说明=Docker 可用性检查失败 字段=reason=cli_not_found")
        sys.exit(1)


def build_image(context_dir: Path, dockerfile_path: Path, image_tag: str) -> None:
    client = check_docker_connection()
    if image_exists(client, Config.get("specter_image")):  # type: ignore[arg-type]
        return

    logger.info(
        "事件=image_build 说明=构建镜像参数 字段=dockerfile=%s,context=%s,tag=%s",
        dockerfile_path,
        context_dir,
        image_tag,
    )
    result = subprocess.run(  # noqa: S603
        [
            "docker",
            "build",
            "--progress=auto",
            "-t",
            image_tag,
            "-f",
            str(dockerfile_path),
            str(context_dir),
        ],
    )
    if result.returncode != 0:
        raise DockerException(f"构建镜像失败: code={result.returncode}")


def warm_up_llm() -> None:
    if (Config.get("specter_mock_llm") or "false").lower() == "true":
        return
    try:
        start_time = time.time()
        model_name = Config.get("specter_llm")
        api_key = Config.get("llm_api_key")
        api_base = (
            Config.get("llm_api_base")
            or Config.get("openai_api_base")
            or Config.get("litellm_base_url")
            or Config.get("ollama_api_base")
        )
        llm_timeout = int(Config.get("llm_timeout") or "300")
        logger.info(
            "事件=llm_warmup_prepare 说明=准备预热请求 字段=model=%s,api_base=%s,timeout=%s",
            model_name,
            api_base,
            llm_timeout,
        )

        test_messages = [
            {"role": "system", "content": "You are a helpful assistant."},
            {"role": "user", "content": "Reply with just 'OK'."},
        ]

        completion_kwargs: dict[str, Any] = {
            "model": model_name,
            "messages": test_messages,
            "timeout": llm_timeout,
        }
        if api_key:
            completion_kwargs["api_key"] = api_key
        if api_base:
            completion_kwargs["api_base"] = api_base

        logger.info("事件=llm_warmup_request 说明=预热请求已发送")
        response = litellm.completion(**completion_kwargs)

        validate_llm_response(response)
        logger.info("事件=llm_warmup_validate 说明=校验响应格式通过")
        elapsed_ms = int((time.time() - start_time) * 1000)
        logger.info("事件=llm_warmup_ok 说明=预热成功 字段=elapsed_ms=%s", elapsed_ms)

    except Exception as e:  # noqa: BLE001
        logger.error("事件=llm_warmup 说明=LLM 连接预热失败 字段=error=%s", e)
        sys.exit(1)


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Specter Agent Cybersecurity Testing Tool",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
    Examples:
      # GitHub repository analysis
      python3 main.py --target https://github.com/user/repo
      python3 main.py --target git@github.com:user/repo.git
    
      # Local code analysis
      python3 main.py --target ./my-project
    
      # Multiple targets (e.g., white-box testing with source and deployed app)
      python3 main.py --target https://github.com/user/repo --target https://example.com
      python3 main.py --target ./my-project --target https://staging.example.com --target https://prod.example.com
    
      # Custom instructions (inline)
      python3 main.py --target example.com --instruction "Focus on authentication vulnerabilities"
            """,
    )

    parser.add_argument(
        "-t",
        "--target",
        type=str,
        required=True,
        action="append",
        help="Target to test (URL, repository, local directory path, domain name, or IP address). "
        "Can be specified multiple times for multi-target scans.",
    )
    parser.add_argument(
        "--instruction",
        type=str,
        help="Custom instructions for the penetration test. This can be "
        "specific vulnerability types to focus on (e.g., 'Focus on IDOR and XSS'), "
        "testing approaches (e.g., 'Perform thorough authentication testing'), "
        "test credentials (e.g., 'Use the following credentials to access the app: "
        "admin:password123'), "
        "or areas of interest (e.g., 'Check login API endpoint for security issues').",
    )

    parser.add_argument(
        "-m",
        "--scan-mode",
        type=str,
        choices=["quick", "standard", "deep"],
        default="deep",
        help=(
            "Scan mode: "
            "'quick' for fast CI/CD checks, "
            "'standard' for routine testing, "
            "'deep' for thorough security reviews (default). "
            "Default: deep."
        ),
    )

    args = parser.parse_args()

    args.targets_info = []
    for target in args.target:
        try:
            target_type, target_dict = infer_target_type(target)
            if target_type == "local_code":
                display_target = target_dict.get("target_path", target)
            else:
                display_target = target

            args.targets_info.append(
                {"type": target_type, "details": target_dict, "original": display_target}
            )
        except ValueError:
            parser.error(f"Invalid target '{target}'")
    logger.debug("事件=parse_args 说明=参数解析完成 字段=targets_info=%s", args.targets_info)
    assign_workspace_subdirs(args.targets_info)
    return args


def display_completion_message(args: argparse.Namespace, results_path: Path) -> None:
    tracer = get_global_tracer()

    scan_completed = False
    if tracer and tracer.scan_results:
        scan_completed = tracer.scan_results.get("scan_completed", False)

    has_vulnerabilities = tracer and len(tracer.vulnerability_reports) > 0

    lines: list[str] = []
    if scan_completed:
        lines.append("事件=scan_result 说明=扫描结果 字段=status=completed")
    else:
        lines.append("事件=scan_result 说明=扫描结果 字段=status=ended")
    if len(args.targets_info) == 1:
        lines.append(
            f"事件=scan_target 说明=目标信息 字段=target={args.targets_info[0]['original']}"
        )
    else:
        lines.append(f"事件=scan_targets 说明=目标数量 字段=count={len(args.targets_info)}")
        for target_info in args.targets_info:
            lines.append(
                f"事件=scan_target 说明=目标信息 字段=target={target_info['original']}"
            )

    stats_text = build_final_stats_text(tracer)
    if stats_text.plain:
        lines.append(f"事件=scan_stats 说明=统计信息 字段={stats_text.plain}")

    if scan_completed or has_vulnerabilities:
        lines.append(f"事件=scan_output 说明=输出路径 字段=path={results_path}")

    logger.info("\n".join(lines))


def main() -> None:
    setup_logging(enable_file_logging=False)
    args = parse_arguments()
    logger.info(
        "事件=parse_args 说明=解析参数完成 字段=targets=%d", len(args.targets_info)
    )
    logger.info("事件=docker_check 说明=检查 Docker 可用性")
    check_docker_installed()
    logger.info("事件=image_prepare 说明=构建运行镜像")
    build_image(ROOT_DIR, ROOT_DIR/"docker"/"Dockerfile", "specter-sandbox-ubuntu:latest")

    logger.info("事件=env_check 说明=校验环境变量")
    validate_environment()
    logger.info("事件=llm_warmup 说明=LLM 连接预热")
    warm_up_llm()

    "ffmpeg_ax0f"
    args.run_name = generate_run_name(args.targets_info)
    logger.info(
        "事件=scan_prepare 说明=准备扫描任务，生成任务名称 字段=run_name=%s",
        args.run_name,
    )
    results_path = Path("specter_runs") / args.run_name
    run_log_dir = results_path / "logs"
    setup_logging(log_dir=run_log_dir, enable_file_logging=True, reconfigure_files=True)

    """
    [{'type': 'local_code', 'details': {'target_path': '/home/swift/workstation/github/FFmpeg'}, 'original': '/home/swift/workstation/github/FFmpeg'}] targets_info
    """
    for target_info in args.targets_info:
        # 主要针对输入的是git地址
        if target_info["type"] == "repository":
            repo_url = target_info["details"]["target_repo"]
            dest_name = target_info["details"].get("workspace_subdir")
            cloned_path = clone_repository(repo_url, args.run_name, dest_name)
            target_info["details"]["cloned_repo_path"] = cloned_path

    args.local_sources = collect_local_sources(args.targets_info)
    """
    [{'source_path': '/home/swift/workstation/github/FFmpeg', 'workspace_subdir': 'FFmpeg'}]
    """
    try:
        logger.info(
            "事件=scan_start 说明=启动扫描执行 字段=run_name=%s,targets=%d",
            args.run_name,
            len(args.targets_info),
        )
        run_cli(args)
    except KeyboardInterrupt:
        exit_reason = "interrupted"
    except Exception as e:
        exit_reason = "error"
        raise
    finally:
        tracer = get_global_tracer()

    display_completion_message(args, results_path)

    tracer = get_global_tracer()
    if tracer and tracer.vulnerability_reports:
        sys.exit(2)


if __name__ == "__main__":
    main()
