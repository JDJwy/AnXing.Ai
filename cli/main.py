#!/usr/bin/env python3
"""
Strix Agent Interface
"""

import argparse
import logging
import os
import shutil
import sys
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
    rewrite_localhost_targets,
    validate_llm_response,
)
from core.sandbox.docker_runtime import HOST_GATEWAY_HOSTNAME  # noqa: E402
from core.telemetry.tracer import get_global_tracer  # noqa: E402


_DEBUG_ENV_VARS = ("STRIX_DEBUG", "STRIX_LOG_DEBUG")


def _env_debug_enabled() -> bool:
    for var_name in _DEBUG_ENV_VARS:
        value = os.getenv(var_name)
        if value and value.strip().lower() in {"1", "true", "yes", "on"}:
            return True
    return False


def configure_logging(debug: bool) -> None:
    if debug:
        os.environ.setdefault("STRIX_DEBUG", "1")
        os.environ.setdefault("STRIX_LOG_DEBUG", "1")
    else:
        os.environ["STRIX_DEBUG"] = "0"
        os.environ["STRIX_LOG_DEBUG"] = "0"
    level = logging.DEBUG if debug else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=[logging.StreamHandler(sys.stdout)],
        force=True,
    )


def validate_environment() -> None:  # noqa: PLR0912, PLR0915
    missing_required_vars = []
    missing_optional_vars = []

    mock_llm_enabled = os.getenv("STRIX_MOCK_LLM", "false").lower() == "true"
    if not Config.get("strix_llm") and not mock_llm_enabled:
        missing_required_vars.append("STRIX_LLM")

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

    if not Config.get("perplexity_api_key"):
        missing_optional_vars.append("PERPLEXITY_API_KEY")

    if not Config.get("strix_reasoning_effort"):
        missing_optional_vars.append("STRIX_REASONING_EFFORT")

    if missing_required_vars:
        lines = ["MISSING REQUIRED ENVIRONMENT VARIABLES", ""]
        for var in missing_required_vars:
            lines.append(f"- {var} is not set")

        if missing_optional_vars:
            lines.append("")
            lines.append("Optional environment variables:")
            for var in missing_optional_vars:
                lines.append(f"- {var} is not set")

        lines.append("")
        lines.append("Required environment variables:")
        for var in missing_required_vars:
            if var == "STRIX_LLM":
                lines.append(
                    "- STRIX_LLM: Model name to use with litellm (e.g., 'openai/gpt-5')"
                )

        if missing_optional_vars:
            lines.append("")
            lines.append("Optional environment variables:")
            for var in missing_optional_vars:
                if var == "LLM_API_KEY":
                    lines.append(
                        "- LLM_API_KEY: API key for the LLM provider "
                        "(not needed for local models, Vertex AI, AWS, etc.)"
                    )
                elif var == "LLM_API_BASE":
                    lines.append(
                        "- LLM_API_BASE: Custom API base URL if using local models "
                        "(e.g., Ollama, LMStudio)"
                    )
                elif var == "PERPLEXITY_API_KEY":
                    lines.append(
                        "- PERPLEXITY_API_KEY: API key for Perplexity AI web search "
                        "(enables real-time research)"
                    )
                elif var == "STRIX_REASONING_EFFORT":
                    lines.append(
                        "- STRIX_REASONING_EFFORT: Reasoning effort level: none, minimal, "
                        "low, medium, high, xhigh (default: high)"
                    )

        lines.append("")
        lines.append("Example setup:")
        lines.append("export STRIX_LLM='openai/gpt-5'")
        if missing_optional_vars:
            for var in missing_optional_vars:
                if var == "LLM_API_KEY":
                    lines.append(
                        "export LLM_API_KEY='your-api-key-here'  "
                        "# not needed for local models, Vertex AI, AWS, etc."
                    )
                elif var == "LLM_API_BASE":
                    lines.append(
                        "export LLM_API_BASE='http://localhost:11434'  "
                        "# needed for local models only"
                    )
                elif var == "PERPLEXITY_API_KEY":
                    lines.append("export PERPLEXITY_API_KEY='your-perplexity-key-here'")
                elif var == "STRIX_REASONING_EFFORT":
                    lines.append("export STRIX_REASONING_EFFORT='high'")

        print("\n".join(lines))
        sys.exit(1)


def check_docker_installed() -> None:
    if shutil.which("docker") is None:
        print("DOCKER NOT INSTALLED")
        print("")
        print("The 'docker' CLI was not found in your PATH.")
        print("Please install Docker and ensure the 'docker' command is available.")
        sys.exit(1)


def warm_up_llm() -> None:
    if os.getenv("STRIX_MOCK_LLM", "false").lower() == "true":
        return
    try:
        model_name = Config.get("strix_llm")
        api_key = Config.get("llm_api_key")
        api_base = (
            Config.get("llm_api_base")
            or Config.get("openai_api_base")
            or Config.get("litellm_base_url")
            or Config.get("ollama_api_base")
        )

        test_messages = [
            {"role": "system", "content": "You are a helpful assistant."},
            {"role": "user", "content": "Reply with just 'OK'."},
        ]

        llm_timeout = int(Config.get("llm_timeout") or "300")

        completion_kwargs: dict[str, Any] = {
            "model": model_name,
            "messages": test_messages,
            "timeout": llm_timeout,
        }
        if api_key:
            completion_kwargs["api_key"] = api_key
        if api_base:
            completion_kwargs["api_base"] = api_base

        response = litellm.completion(**completion_kwargs)

        validate_llm_response(response)

    except Exception as e:  # noqa: BLE001
        print("LLM CONNECTION FAILED")
        print("")
        print("Could not establish connection to the language model.")
        print("Please check your configuration and try again.")
        print(f"Error: {e}")
        sys.exit(1)


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Strix Multi-Agent Cybersecurity Penetration Testing Tool",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Web application penetration test
  strix --target https://example.com

  # GitHub repository analysis
  strix --target https://github.com/user/repo
  strix --target git@github.com:user/repo.git

  # Local code analysis
  strix --target ./my-project

  # Multiple targets (e.g., white-box testing with source and deployed app)
  strix --target https://github.com/user/repo --target https://example.com
  strix --target ./my-project --target https://staging.example.com --target https://prod.example.com

  # Custom instructions (inline)
  strix --target example.com --instruction "Focus on authentication vulnerabilities"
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

    parser.add_argument(
        "--debug",
        action="store_true",
        help="Enable verbose debug logging to stdout (also enabled via STRIX_DEBUG=1).",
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
    print(args.targets_info,'targets_info')
    """
    • 这段函数是在给每个 target 分配一个唯一的 workspace 子目录名，避免同名冲突。

  逻辑说明：

  - 入参：targets_info（目标列表）。
  - 只处理两种类型：
      - repository：用 details["target_repo"] 推导仓库名（derive_repo_base_name）。
      - local_code：用 details["target_path"] 推导本地目录名（derive_local_base_name，默认 "local"）。
  - 用 name_counts 统计同名出现次数：
      - 第一次出现用原名 base_name
      - 第二次及以后用 base_name-2, base_name-3 …
  - 最终把 details["workspace_subdir"] 设置为生成的名字。
  - print(workspace_subdir, base_name, 'workspace_subdir') 是调试输出。
    """
    assign_workspace_subdirs(args.targets_info)


    """
    • 这段函数的作用是把扫描目标里的“localhost/127.0.0.1/::1”等本地地址改写成容器可达的宿主网关地址（host_gateway），避免
  容器里访问不到宿主机本地服务。

  具体逻辑：

  - 入参：targets_info（一组目标 dict）、host_gateway（宿主机网关 IP）。
  - 遍历每个目标：
      - type == "web_application"：从 details["target_url"] 解析 URL；如果 url.host 是 localhost，则替换成
        host_gateway。
      - type == "ip_address"：从 details["target_ip"] 取 IP；如果是 localhost，则替换为 host_gateway。
  - 失败的 URL 解析会被忽略（ValueError/TypeError）。

  如果你给我 targets_info 的结构定义或调用处，我可以更具体说明影响范围。


    """
    rewrite_localhost_targets(args.targets_info, HOST_GATEWAY_HOSTNAME)

    args.debug = bool(args.debug) or _env_debug_enabled()

    return args


def display_completion_message(args: argparse.Namespace, results_path: Path) -> None:
    tracer = get_global_tracer()

    scan_completed = False
    if tracer and tracer.scan_results:
        scan_completed = tracer.scan_results.get("scan_completed", False)

    has_vulnerabilities = tracer and len(tracer.vulnerability_reports) > 0

    print()
    if scan_completed:
        print("Penetration test completed")
    else:
        print("SESSION ENDED")
    print()
    if len(args.targets_info) == 1:
        print(f"Target: {args.targets_info[0]['original']}")
    else:
        print(f"Targets: {len(args.targets_info)}")
        for target_info in args.targets_info:
            print(f"- {target_info['original']}")

    stats_text = build_final_stats_text(tracer)
    if stats_text.plain:
        print()
        print(stats_text.plain)

    if scan_completed or has_vulnerabilities:
        print()
        print(f"Output: {results_path}")
    print()


def pull_docker_image() -> None:
    client = check_docker_connection()

    if image_exists(client, Config.get("strix_image")):  # type: ignore[arg-type]
        return

    print()
    print(f"Pulling image {Config.get('strix_image')}")
    print("This only happens on first run and may take a few minutes...")
    try:
        for _line in client.api.pull(Config.get("strix_image"), stream=True, decode=True):
            pass
    except DockerException as e:
        print()
        print("FAILED TO PULL IMAGE")
        print(f"Could not download: {Config.get('strix_image')}")
        print(str(e))
        sys.exit(1)

    print("Docker image ready")
    print()


def main() -> None:
    args = parse_arguments()
    configure_logging(args.debug)
    flow_prefix = "【流程】"
    print(f"{flow_prefix} 解析参数完成")
    sandbox_mode = os.getenv("STRIX_SANDBOX_MODE", "false").lower() == "true"
    no_docker_mode = os.getenv("STRIX_NO_DOCKER", "false").lower() == "true"
    if sandbox_mode or no_docker_mode:
        print(f"{flow_prefix} 跳过 Docker 检查 (sandbox/no-docker)")
    else:
        print(f"{flow_prefix} 检查 Docker 可用性")
        check_docker_installed()
        print(f"{flow_prefix} 拉取/准备运行镜像")
        pull_docker_image()

    print(f"{flow_prefix} 校验环境变量")
    validate_environment()
    print(f"{flow_prefix} LLM 连接预热")
    warm_up_llm()

    print(f"{flow_prefix} 准备扫描任务,生成任务名称")
    "ffmpeg_ax0f"
    args.run_name = generate_run_name(args.targets_info)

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
    is_whitebox = bool(args.local_sources)

    exit_reason = "user_exit"
    try:
        print(f"{flow_prefix} 启动扫描执行")
        run_cli(args)
    except KeyboardInterrupt:
        exit_reason = "interrupted"
    except Exception as e:
        exit_reason = "error"
        raise
    finally:
        tracer = get_global_tracer()

    results_path = Path("strix_runs") / args.run_name
    display_completion_message(args, results_path)

    tracer = get_global_tracer()
    if tracer and tracer.vulnerability_reports:
        sys.exit(2)


if __name__ == "__main__":
    main()
