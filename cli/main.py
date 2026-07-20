#!/usr/bin/env python3
"""
Specter Agent Interface
"""

import argparse
import atexit
import asyncio
import inspect
import re
import shutil
import subprocess
import sys
import time
from collections import deque
from pathlib import Path
from typing import Any

import litellm
from docker.errors import DockerException

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.config import Config, apply_saved_config, save_current_config
from cli.cli import run_cli
from cli.utils import (
    assign_workspace_subdirs,
    check_docker_connection,
    clone_repository,
    collect_local_sources,
    generate_run_name,
    image_exists,
    infer_target_type,
    rewrite_localhost_targets,
    validate_config_file,
    validate_llm_response,
)
from core.ai_gateway.client import (
    MODE_NON_STREAM,
    MODE_STREAM,
    call_llm_completion,
    describe_exception_briefly,
    set_completion_mode,
)
from core.sandbox.docker_runtime import HOST_GATEWAY_HOSTNAME
from core.ops_signal import posthog
from core.ops_signal.scan_journal import get_global_tracer
from core.foundation.logging import get_logger, setup_logging


logger = get_logger(__name__)
STEP_LOG_PATTERN = re.compile(r"^Step\s+(\d+)/(\d+)\s*:\s*(.+)$")
BUILDKIT_STEP_LOG_PATTERN = re.compile(r"^(?:#\d+\s+|=>\s*)?\[\s*(\d+)\s*/\s*(\d+)\]\s+(.+)$")
BUILD_LOG_MODES = {"raw", "structured", "both"}
DEFAULT_BUILD_LOG_MODE = "both"
DEFAULT_BUILD_LOG_TAIL_LINES = 200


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
                result = close()
                if inspect.isawaitable(result):
                    try:
                        asyncio.run(result)
                    except Exception:  # noqa: BLE001
                        logger.debug("事件=llm_client_close 说明=异步关闭失败")
            except Exception:  # noqa: BLE001
                logger.debug("事件=llm_client_close 说明=关闭失败")


atexit.register(_close_litellm_clients)


def validate_environment() -> None:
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
        required_text = ",".join(missing_required_vars)
        optional_text = ",".join(missing_optional_vars) if missing_optional_vars else ""
        logger.error(
            "事件=env_check 说明=环境变量校验失败 字段=required_missing=%s,optional_missing=%s",
            required_text,
            optional_text,
        )
        sys.exit(1)


def check_docker_installed() -> None:
    if shutil.which("docker") is None:
        logger.error("事件=docker_check 说明=检查 Docker 可用性失败 字段=reason=cli_not_found")
        sys.exit(1)


def _log_build_progress_line(image_name: str, line: dict[str, Any], state: dict[str, Any]) -> None:
    stream_text = line.get("stream")
    if isinstance(stream_text, str):
        for raw_line in stream_text.splitlines():
            _log_build_progress_text(image_name, raw_line, state)

    status = line.get("status")
    if isinstance(status, str):
        layer_id = str(line.get("id") or "global")
        last_status = state["layer_status"].get(layer_id)
        if last_status != status:
            state["layer_status"][layer_id] = status
            logger.info(
                "事件=image_build_progress 说明=构建层状态更新 字段=image=%s,layer=%s,status=%s",
                image_name,
                layer_id,
                status,
            )

    aux = line.get("aux")
    if isinstance(aux, dict):
        image_id = aux.get("ID")
        if image_id and image_id != state.get("image_id"):
            state["image_id"] = image_id
            logger.info("事件=image_build_progress 说明=镜像ID生成 字段=image=%s,image_id=%s", image_name, image_id)


def _build_log_mode() -> str:
    mode = (Config.get("specter_docker_build_log_mode") or DEFAULT_BUILD_LOG_MODE).strip().lower()
    if mode in BUILD_LOG_MODES:
        return mode
    logger.warning(
        "事件=image_build 说明=构建日志模式无效，已回退默认值 字段=invalid_mode=%s,default_mode=%s",
        mode,
        DEFAULT_BUILD_LOG_MODE,
    )
    return DEFAULT_BUILD_LOG_MODE


def _should_emit_raw_logs(build_log_mode: str) -> bool:
    return build_log_mode in {"raw", "both"}


def _should_emit_structured_logs(build_log_mode: str) -> bool:
    return build_log_mode in {"structured", "both"}


def _build_tail_limit() -> int:
    raw_limit = Config.get("specter_docker_build_tail_lines")
    if raw_limit is None:
        return DEFAULT_BUILD_LOG_TAIL_LINES
    try:
        return max(1, int(raw_limit))
    except ValueError:
        return DEFAULT_BUILD_LOG_TAIL_LINES


def _append_raw_build_lines(line: dict[str, Any], raw_tail: deque[str]) -> None:
    stream_text = line.get("stream")
    if isinstance(stream_text, str):
        for raw_line in stream_text.splitlines():
            cleaned = raw_line.rstrip()
            if cleaned:
                raw_tail.append(cleaned)

    status = line.get("status")
    if isinstance(status, str):
        layer_id = str(line.get("id") or "global")
        progress = line.get("progress")
        if isinstance(progress, str) and progress.strip():
            raw_tail.append(f"{layer_id}: {status} {progress}")
        else:
            raw_tail.append(f"{layer_id}: {status}")

    error_text = line.get("error")
    if isinstance(error_text, str) and error_text.strip():
        raw_tail.append(f"error: {error_text.strip()}")

    error_detail = line.get("errorDetail")
    if isinstance(error_detail, dict):
        message = error_detail.get("message")
        if isinstance(message, str) and message.strip():
            raw_tail.append(f"errorDetail: {message.strip()}")


def _extract_build_step(text: str) -> tuple[str, str, str] | None:
    legacy_step = STEP_LOG_PATTERN.match(text)
    if legacy_step:
        step, total, detail = legacy_step.groups()
        return step.strip(), total.strip(), detail.strip()

    buildkit_step = BUILDKIT_STEP_LOG_PATTERN.match(text)
    if buildkit_step:
        step, total, detail = buildkit_step.groups()
        return step.strip(), total.strip(), detail.strip()

    return None


def _log_build_progress_text(image_name: str, raw_line: str, state: dict[str, Any]) -> None:
    text = raw_line.strip()
    if not text:
        return

    if text in state["seen_stream_lines"]:
        return
    state["seen_stream_lines"].add(text)

    step_data = _extract_build_step(text)
    if step_data:
        step, total, detail = step_data
        state["current_step"] = f"{step}/{total} {detail}"
        logger.info(
            "事件=image_build_progress 说明=构建步骤 字段=image=%s,step=%s,total=%s,detail=%s",
            image_name,
            step,
            total,
            detail,
        )
        return

    if text.startswith("Successfully built"):
        logger.info("事件=image_build_progress 说明=镜像构建产物生成 字段=image=%s,detail=%s", image_name, text)
        return

    if text.startswith("Successfully tagged"):
        logger.info("事件=image_build_progress 说明=镜像标签写入完成 字段=image=%s,detail=%s", image_name, text)


def _emit_raw_build_line(raw_line: str, build_log_mode: str) -> None:
    if _should_emit_raw_logs(build_log_mode):
        print(raw_line, flush=True)


def _emit_raw_lines_from_sdk_payload(line: dict[str, Any], build_log_mode: str) -> None:
    if not _should_emit_raw_logs(build_log_mode):
        return

    stream_text = line.get("stream")
    if isinstance(stream_text, str):
        for raw_line in stream_text.splitlines():
            cleaned = raw_line.rstrip()
            if cleaned:
                _emit_raw_build_line(cleaned, build_log_mode)

    status = line.get("status")
    if isinstance(status, str):
        layer_id = str(line.get("id") or "global")
        progress = line.get("progress")
        if isinstance(progress, str) and progress.strip():
            _emit_raw_build_line(f"{layer_id}: {status} {progress}", build_log_mode)
        else:
            _emit_raw_build_line(f"{layer_id}: {status}", build_log_mode)

    error_text = line.get("error")
    if isinstance(error_text, str) and error_text.strip():
        _emit_raw_build_line(f"error: {error_text.strip()}", build_log_mode)

    error_detail = line.get("errorDetail")
    if isinstance(error_detail, dict):
        message = error_detail.get("message")
        if isinstance(message, str) and message.strip():
            _emit_raw_build_line(f"errorDetail: {message.strip()}", build_log_mode)


def _build_with_cli_streaming(
    image_name: str,
    dockerfile_path: Path,
    build_log_mode: str,
    progress_state: dict[str, Any],
) -> tuple[str, int]:
    command = [
        "docker",
        "build",
        "--progress=plain",
        "-f",
        str(dockerfile_path),
        "-t",
        str(image_name),
        str(ROOT_DIR),
    ]
    command_text = " ".join(command)

    process = subprocess.Popen(  # noqa: S603
        command,
        cwd=ROOT_DIR,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )

    assert process.stdout is not None
    for raw_line in process.stdout:
        line = raw_line.rstrip("\n")
        if not line:
            continue
        progress_state["raw_tail"].append(line)
        _emit_raw_build_line(line, build_log_mode)
        if _should_emit_structured_logs(build_log_mode):
            _log_build_progress_text(image_name, line, progress_state)

    return_code = process.wait()
    return command_text, return_code


def _build_with_sdk_fallback(
    client: Any,
    image_name: str,
    build_log_mode: str,
    progress_state: dict[str, Any],
) -> None:
    for line in client.api.build(
        path=str(ROOT_DIR),
        dockerfile="docker/Dockerfile",
        tag=image_name,
        rm=True,
        forcerm=True,
        decode=True,
    ):
        if not isinstance(line, dict):
            continue
        _append_raw_build_lines(line, progress_state["raw_tail"])
        _emit_raw_lines_from_sdk_payload(line, build_log_mode)
        if _should_emit_structured_logs(build_log_mode):
            _log_build_progress_line(image_name, line, progress_state)
        if line.get("error"):
            error_text = str(line["error"])
            error_detail = line.get("errorDetail")
            if isinstance(error_detail, dict):
                message = error_detail.get("message")
                if isinstance(message, str) and message.strip():
                    error_text = message.strip()
            raise DockerException(error_text)


def prepare_docker_image() -> None:
    client = check_docker_connection()
    image_name = Config.get("specter_image")

    if image_exists(client, image_name):  # type: ignore[arg-type]
        logger.info("事件=image_prepare 说明=镜像已存在 字段=image=%s", image_name)
        return

    dockerfile_path = ROOT_DIR / "docker" / "Dockerfile"
    if not dockerfile_path.exists():
        logger.error(
            "事件=image_build_failed 说明=镜像构建失败 字段=image=%s,error=dockerfile_not_found,path=%s",
            image_name,
            dockerfile_path,
        )
        sys.exit(1)

    logger.info("事件=image_prepare 说明=构建运行镜像 字段=image=%s", image_name)
    logger.info(
        "事件=image_build 说明=构建镜像参数 字段=dockerfile=%s,context=%s,tag=%s",
        dockerfile_path,
        ROOT_DIR,
        image_name,
    )

    start = time.time()
    build_log_mode = _build_log_mode()
    tail_line_limit = _build_tail_limit()
    progress_state: dict[str, Any] = {
        "seen_stream_lines": set(),
        "layer_status": {},
        "image_id": None,
        "current_step": None,
        "raw_tail": deque(maxlen=tail_line_limit),
    }
    build_command = f"docker build --progress=plain -f {dockerfile_path} -t {image_name} {ROOT_DIR}"
    exit_code: int | None = None
    try:
        try:
            build_command, exit_code = _build_with_cli_streaming(
                image_name=image_name,
                dockerfile_path=dockerfile_path,
                build_log_mode=build_log_mode,
                progress_state=progress_state,
            )
            if exit_code != 0:
                raise DockerException(f"docker_cli_build_failed: exit_code={exit_code}")
        except OSError as cli_error:
            logger.warning(
                "事件=image_build 说明=CLI流式构建不可用，回退SDK构建 字段=error=%s",
                cli_error,
            )
            _build_with_sdk_fallback(
                client=client,
                image_name=image_name,
                build_log_mode=build_log_mode,
                progress_state=progress_state,
            )
    except DockerException as e:
        logger.error(
            "事件=image_build_failed 说明=镜像构建失败 字段=image=%s,error=%s,current_step=%s",
            image_name,
            e,
            progress_state.get("current_step") or "unknown",
        )
        logger.error("事件=image_build_failed 说明=构建命令 字段=command=%s", build_command)
        if exit_code is not None:
            logger.error("事件=image_build_failed 说明=构建退出码 字段=exit_code=%s", exit_code)
        for raw_line in progress_state["raw_tail"]:
            logger.error("事件=image_build_raw 说明=原始构建日志 字段=image=%s,detail=%s", image_name, raw_line)
        sys.exit(1)

    elapsed = int((time.time() - start) * 1000)
    logger.info("事件=image_ready 说明=镜像构建完成 字段=image=%s,elapsed_ms=%s", image_name, elapsed)


def warm_up_llm() -> None:
    if (Config.get("specter_mock_llm") or "false").lower() == "true":
        return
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
        {"role": "system", "content": "你是一个有帮助的助手。"},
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

    errors: dict[str, str] = {}
    for mode in (MODE_NON_STREAM, MODE_STREAM):
        try:
            logger.info("事件=llm_warmup_request 说明=预热请求已发送 字段=mode=%s", mode)
            response = call_llm_completion(completion_kwargs, mode=mode)
            validate_llm_response(response)
            set_completion_mode(mode)
            logger.info("事件=llm_warmup_validate 说明=校验响应格式通过 字段=mode=%s", mode)
            elapsed_ms = int((time.time() - start_time) * 1000)
            logger.info(
                "事件=llm_warmup_ok 说明=预热成功 字段=mode=%s,elapsed_ms=%s",
                mode,
                elapsed_ms,
            )
            return
        except Exception as e:  # noqa: BLE001
            errors[mode] = describe_exception_briefly(e)
            if mode == MODE_NON_STREAM:
                logger.warning(
                    "事件=llm_warmup_retry 说明=普通预热失败，切换流式预热 字段=error=%s",
                    errors[mode],
                )
                continue

    logger.error(
        "事件=llm_warmup 说明=LLM 连接预热失败 字段=non_stream_error=%s,stream_error=%s",
        errors.get(MODE_NON_STREAM, "unknown"),
        errors.get(MODE_STREAM, "unknown"),
    )
    sys.exit(1)


def get_version() -> str:
    try:
        from importlib.metadata import version

        return version("specter-agent")
    except Exception:  # noqa: BLE001
        return "unknown"


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Specter Multi-Agent Cybersecurity Penetration Testing Tool"
    )

    parser.add_argument(
        "-v",
        "--version",
        action="version",
        version=f"specter {get_version()}",
    )

    parser.add_argument(
        "-t",
        "--target",
        type=str,
        required=True,
        action="append",
        help="Target to test (URL, repository, local directory path, domain name, or IP address).",
    )

    parser.add_argument("--instruction", type=str, help="Custom instructions for the scan.")

    parser.add_argument(
        "--instruction-file",
        type=str,
        help="Path to a file containing detailed custom instructions.",
    )

    parser.add_argument(
        "-n",
        "--non-interactive",
        action="store_true",
        help="Run in non-interactive mode.",
    )

    parser.add_argument(
        "-m",
        "--scan-mode",
        type=str,
        choices=["c_project", "web", "pentest", "afl"],
        default="c_project",
        help="Scan mode: c_project (C/C++ audit), web (Web source audit), "
             "pentest (Web black-box pentest), afl (AFL fuzzing).",
    )

    parser.add_argument(
        "--config",
        type=str,
        help="Path to a custom config file (JSON).",
    )

    args = parser.parse_args()

    if args.instruction and args.instruction_file:
        parser.error("Cannot specify both --instruction and --instruction-file.")

    if args.instruction_file:
        instruction_path = Path(args.instruction_file)
        try:
            with instruction_path.open(encoding="utf-8") as f:
                args.instruction = f.read().strip()
                if not args.instruction:
                    parser.error(f"Instruction file '{instruction_path}' is empty")
        except Exception as e:  # noqa: BLE001
            parser.error(f"Failed to read instruction file '{instruction_path}': {e}")

    args.targets_info = []
    for target in args.target:
        try:
            target_type, target_dict = infer_target_type(target)
            display_target = target_dict.get("target_path", target) if target_type == "local_code" else target
            args.targets_info.append(
                {"type": target_type, "details": target_dict, "original": display_target}
            )
        except ValueError:
            parser.error(f"Invalid target '{target}'")

    assign_workspace_subdirs(args.targets_info)
    rewrite_localhost_targets(args.targets_info, HOST_GATEWAY_HOSTNAME)

    return args


def apply_config_override(config_path: str) -> None:
    Config._config_file_override = validate_config_file(config_path)
    apply_saved_config(force=True)


def persist_config() -> None:
    if Config._config_file_override is None:
        save_current_config()


def main() -> None:
    setup_logging(enable_file_logging=False)

    args = parse_arguments()
    logger.info("事件=parse_args 说明=解析参数完成 字段=targets=%s", len(args.targets_info))

    if args.config:
        apply_config_override(args.config)

    logger.info("事件=docker_check 说明=检查 Docker 可用性")
    check_docker_installed()

    prepare_docker_image()

    logger.info("事件=env_check 说明=校验环境变量")
    validate_environment()

    logger.info("事件=llm_warmup 说明=LLM 连接预热")
    warm_up_llm()

    persist_config()

    args.run_name = generate_run_name(args.targets_info)
    logger.info(
        "事件=scan_prepare 说明=准备扫描任务，生成任务名称 字段=run_name=%s",
        args.run_name,
    )

    run_log_dir = Path("runtime_data") / args.run_name / "logs"
    setup_logging(enable_file_logging=True, reconfigure_files=True, log_dir=run_log_dir)

    for target_info in args.targets_info:
        if target_info["type"] == "repository":
            repo_url = target_info["details"]["target_repo"]
            dest_name = target_info["details"].get("workspace_subdir")
            cloned_path = clone_repository(repo_url, args.run_name, dest_name)
            target_info["details"]["cloned_repo_path"] = cloned_path

    args.local_sources = collect_local_sources(args.targets_info)

    is_whitebox = bool(args.local_sources)
    posthog.start(
        model=Config.get("specter_llm"),
        scan_mode=args.scan_mode,
        is_whitebox=is_whitebox,
        interactive=False,
        has_instructions=bool(args.instruction),
    )

    exit_reason = "user_exit"
    try:
        logger.info(
            "事件=scan_start 说明=启动扫描执行 字段=run_name=%s,targets=%s",
            args.run_name,
            len(args.targets_info),
        )
        run_cli(args)
    except KeyboardInterrupt:
        exit_reason = "interrupted"
    except Exception as e:  # noqa: BLE001
        exit_reason = "error"
        posthog.error("unhandled_exception", str(e))
        raise
    finally:
        tracer = get_global_tracer()
        if tracer:
            posthog.end(tracer, exit_reason=exit_reason)

    results_path = Path("reports") / args.run_name
    logger.info("事件=scan_output 说明=输出路径 字段=path=%s", results_path)

    tracer = get_global_tracer()
    if args.non_interactive and tracer and tracer.vulnerability_reports:
        sys.exit(2)


if __name__ == "__main__":
    main()
