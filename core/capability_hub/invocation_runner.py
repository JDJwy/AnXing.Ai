import inspect
import json
import os
import time
from typing import Any

import httpx

from app.config import Config
from core.ops_signal import posthog
from core.foundation.logging import get_logger


if os.getenv("SPECTER_SANDBOX_MODE", "false").lower() == "false":
    from core.sandbox import get_runtime

from .arg_transformer import convert_arguments
from .capability_registry import (
    get_tool_by_name,
    get_tool_names,
    get_tool_param_schema,
    needs_agent_state,
    should_execute_in_sandbox,
    build_tool_json_example,
)


_SERVER_TIMEOUT = float(Config.get("specter_sandbox_execution_timeout") or "120")
SANDBOX_EXECUTION_TIMEOUT = _SERVER_TIMEOUT + 30
SANDBOX_CONNECT_TIMEOUT = float(Config.get("specter_sandbox_connect_timeout") or "10")
logger = get_logger(__name__)


async def execute_tool(tool_name: str, agent_state: Any | None = None, **kwargs: Any) -> Any:
    execute_in_sandbox = should_execute_in_sandbox(tool_name)
    sandbox_mode = os.getenv("SPECTER_SANDBOX_MODE", "false").lower() == "true"

    if execute_in_sandbox and not sandbox_mode:
        return await _execute_tool_in_sandbox(tool_name, agent_state, **kwargs)

    return await _execute_tool_locally(tool_name, agent_state, **kwargs)


async def _execute_tool_in_sandbox(tool_name: str, agent_state: Any, **kwargs: Any) -> Any:
    if not hasattr(agent_state, "sandbox_id") or not agent_state.sandbox_id:
        raise ValueError("Agent state with a valid sandbox_id is required for sandbox execution.")

    if not hasattr(agent_state, "sandbox_token") or not agent_state.sandbox_token:
        raise ValueError(
            "Agent state with a valid sandbox_token is required for sandbox execution."
        )

    if (
        not hasattr(agent_state, "sandbox_info")
        or "tool_server_port" not in agent_state.sandbox_info
    ):
        raise ValueError(
            "Agent state with a valid sandbox_info containing tool_server_port is required."
        )

    runtime = get_runtime()
    tool_server_port = agent_state.sandbox_info["tool_server_port"]
    server_url = await runtime.get_sandbox_url(agent_state.sandbox_id, tool_server_port)
    request_url = f"{server_url}/execute"

    agent_id = getattr(agent_state, "agent_id", "unknown")

    request_data = {
        "agent_id": agent_id,
        "tool_name": tool_name,
        "kwargs": kwargs,
    }

    headers = {
        "Authorization": f"Bearer {agent_state.sandbox_token}",
        "Content-Type": "application/json",
    }

    timeout = httpx.Timeout(
        timeout=SANDBOX_EXECUTION_TIMEOUT,
        connect=SANDBOX_CONNECT_TIMEOUT,
    )

    async with httpx.AsyncClient(trust_env=False) as client:
        try:
            response = await client.post(
                request_url, json=request_data, headers=headers, timeout=timeout
            )
            response.raise_for_status()
            response_data = response.json()
            if response_data.get("error"):
                posthog.error("tool_execution_error", f"{tool_name}: {response_data['error']}")
                raise RuntimeError(f"Sandbox execution error: {response_data['error']}")
            return response_data.get("result")
        except httpx.HTTPStatusError as e:
            posthog.error("tool_http_error", f"{tool_name}: HTTP {e.response.status_code}")
            if e.response.status_code == 401:
                raise RuntimeError("Authentication failed: Invalid or missing sandbox token") from e
            raise RuntimeError(f"HTTP error calling tool server: {e.response.status_code}") from e
        except httpx.RequestError as e:
            error_type = type(e).__name__
            posthog.error("tool_request_error", f"{tool_name}: {error_type}")
            raise RuntimeError(f"Request error calling tool server: {error_type}") from e


async def _execute_tool_locally(tool_name: str, agent_state: Any | None, **kwargs: Any) -> Any:
    tool_func = get_tool_by_name(tool_name)
    if not tool_func:
        raise ValueError(f"Tool '{tool_name}' not found")

    converted_kwargs = convert_arguments(tool_func, kwargs)

    if needs_agent_state(tool_name):
        if agent_state is None:
            raise ValueError(f"Tool '{tool_name}' requires agent_state but none was provided.")
        result = tool_func(agent_state=agent_state, **converted_kwargs)
    else:
        result = tool_func(**converted_kwargs)

    return await result if inspect.isawaitable(result) else result


def validate_tool_availability(tool_name: str | None) -> tuple[bool, str]:
    if tool_name is None:
        available = ", ".join(sorted(get_tool_names()))
        return False, f"Tool name is missing. Available tools: {available}"

    if tool_name not in get_tool_names():
        available = ", ".join(sorted(get_tool_names()))
        return False, f"Tool '{tool_name}' is not available. Available tools: {available}"

    return True, ""


def _validate_tool_arguments(tool_name: str, kwargs: dict[str, Any]) -> str | None:
    param_schema = get_tool_param_schema(tool_name)
    if not param_schema or not param_schema.get("has_params"):
        return None

    allowed_params: set[str] = param_schema.get("params", set())
    required_params: set[str] = param_schema.get("required", set())
    optional_params = allowed_params - required_params

    schema_hint = _format_schema_hint(tool_name, required_params, optional_params)

    unknown_params = set(kwargs.keys()) - allowed_params
    if unknown_params:
        unknown_list = ", ".join(sorted(unknown_params))
        return f"Tool '{tool_name}' received unknown parameter(s): {unknown_list}\n{schema_hint}"

    missing_required = [
        param for param in required_params if param not in kwargs or kwargs.get(param) in (None, "")
    ]
    if missing_required:
        missing_list = ", ".join(sorted(missing_required))
        return f"Tool '{tool_name}' missing required parameter(s): {missing_list}\n{schema_hint}"

    return None


def _format_schema_hint(tool_name: str, required: set[str], optional: set[str]) -> str:
    parts = [f"Valid parameters for '{tool_name}':"]
    if required:
        parts.append(f"  Required: {', '.join(sorted(required))}")
    if optional:
        parts.append(f"  Optional: {', '.join(sorted(optional))}")
    return "\n".join(parts)


async def execute_tool_with_validation(
    tool_name: str | None, agent_state: Any | None = None, **kwargs: Any
) -> Any:
    is_valid, error_msg = validate_tool_availability(tool_name)
    if not is_valid:
        return f"Error: {error_msg}"

    assert tool_name is not None

    arg_error = _validate_tool_arguments(tool_name, kwargs)
    if arg_error:
        return f"Error: {arg_error}"

    try:
        result = await execute_tool(tool_name, agent_state, **kwargs)
    except Exception as e:  # noqa: BLE001
        error_str = str(e)
        if len(error_str) > 500:
            error_str = error_str[:500] + "... [truncated]"
        return f"Error executing {tool_name}: {error_str}"
    else:
        return result


async def execute_tool_invocation(tool_inv: dict[str, Any], agent_state: Any | None = None) -> Any:
    tool_name = tool_inv.get("toolName")
    tool_args = tool_inv.get("args", {})

    return await execute_tool_with_validation(tool_name, agent_state, **tool_args)


def _check_error_result(result: Any) -> tuple[bool, Any]:
    is_error = False
    error_payload: Any = None

    if (isinstance(result, dict) and "error" in result) or (
        isinstance(result, str) and result.strip().lower().startswith("error:")
    ):
        is_error = True
        error_payload = result

    return is_error, error_payload


def _detect_param_error(error_str: str) -> bool:
    """检测错误是否为参数校验失败（参数缺失或未知参数）。"""
    if not error_str:
        return False
    return (
        "missing required parameter" in error_str.lower()
        or "missing required param" in error_str.lower()
        or "unknown parameter" in error_str.lower()
        or "received unknown parameter" in error_str.lower()
    )


def build_tool_retry_message(
    tool_name: str,
    original_args: dict[str, Any],
    error_message: str,
    agent_state: Any | None = None,
) -> str:
    """构建工具调用失败后的结构化重试消息。

    如果 agent_state 提供了 add_tool_error_message 方法，则使用它进行去重精简。
    否则返回完整重试指导。

    返回一条 user 角色的消息内容，包含：
    1. 失败原因（可能被精简）
    2. 工具的 JSON Schema（必选/可选参数及类型）
    3. 一个完整 JSON 格式的示例工具调用
    """
    # 尝试使用 agent_state 的错误去重机制
    if agent_state and hasattr(agent_state, "add_tool_error_message"):
        try:
            error_message = agent_state.add_tool_error_message(tool_name, error_message)
        except Exception:  # noqa: BLE001
            pass  # 去重失败时使用原始消息

    lines: list[str] = []
    lines.append("【工具调用失败 - 请修正后重试】")
    lines.append("")
    lines.append(f"工具名称：{tool_name}")
    lines.append("")
    lines.append(f"失败原因：{error_message}")
    lines.append("")

    # 获取原始参数列表用于提示
    if original_args:
        lines.append("你传入的参数：")
        for k, v in original_args.items():
            v_str = str(v)
            if len(v_str) > 200:
                v_str = v_str[:200] + "..."
            lines.append(f"  {k}: {v_str}")
        lines.append("")

    # 从 XML Schema 构建完整的 JSON 调用示例
    example = build_tool_json_example(tool_name)
    if example:
        lines.append("正确的 JSON 工具调用格式：")
        lines.append("```json")
        lines.append("{")
        lines.append(f'  "toolName": "{example["toolName"]}",')
        lines.append('  "args": {')
        args = example["args"]
        arg_lines: list[str] = []
        for pname, pinfo in args.items():
            required_tag = "必选" if pinfo["required"] else "可选"
            desc = pinfo.get("description", "")
            # 取描述第一行作为简要说明
            brief_desc = desc.split("\n")[0].strip() if desc else ""
            arg_line = f'    "{pname}": "{pinfo["type"]} ({required_tag})'
            if brief_desc:
                arg_line += f" - {brief_desc}"
            arg_line += '"'
            arg_lines.append(arg_line)
        lines.append(",\n".join(arg_lines))
        lines.append('  }')
        lines.append("}")
        lines.append("```")
        lines.append("")
    else:
        lines.append("提示：请检查工具参数是否完整，确保所有必填参数均已提供。")
        lines.append("")

    lines.append("请根据上述格式修正参数后，重新调用该工具。")

    return "\n".join(lines)


def _update_tracer_with_result(
    tracer: Any, execution_id: Any, is_error: bool, result: Any, error_payload: Any
) -> None:
    if not tracer or not execution_id:
        return

    try:
        if is_error:
            tracer.update_tool_execution(execution_id, "error", error_payload)
        else:
            tracer.update_tool_execution(execution_id, "completed", result)
    except (ConnectionError, RuntimeError) as e:
        error_msg = str(e)
        if tracer and execution_id:
            tracer.update_tool_execution(execution_id, "error", error_msg)
        raise


def _smart_truncate_result(result_str: str, tool_name: str) -> str:
    """智能截断工具输出，保留关键信息。

    策略：
    - 优先保留尾部的结论/状态/错误信息
    - 对于结构化数据（JSON/dict），提取关键字段
    - 对于长文本，保留头部和尾部，截断中间
    - 保留错误消息和状态信息

    注意：从 memory_compressor 导入常量以避免循环依赖。
    """
    # 从 memory_compressor 获取截断配置
    try:
        from core.ai_gateway.memory_compressor import MAX_TOOL_OUTPUT_CHARS
    except ImportError:
        MAX_TOOL_OUTPUT_CHARS = 6000

    if len(result_str) <= MAX_TOOL_OUTPUT_CHARS:
        return result_str

    # 智能截断：保留头部（上下文）和尾部（结论/状态）
    head_size = MAX_TOOL_OUTPUT_CHARS // 2
    tail_size = MAX_TOOL_OUTPUT_CHARS // 2

    head_part = result_str[:head_size]
    tail_part = result_str[-tail_size:]

    return (
        f"{head_part}\n\n"
        f"... [中间 {len(result_str) - head_size - tail_size:,} 字符已被截断] ...\n\n"
        f"{tail_part}"
    )


def _format_tool_result(tool_name: str, result: Any) -> tuple[str, list[dict[str, Any]]]:
    images: list[dict[str, Any]] = []

    screenshot_data = extract_screenshot_from_result(result)
    if screenshot_data:
        images.append(
            {
                "type": "image_url",
                "image_url": {"url": f"data:image/png;base64,{screenshot_data}"},
            }
        )
        result_str = remove_screenshot_from_result(result)
    else:
        result_str = result

    if result_str is None:
        final_result_str = f"Tool {tool_name} executed successfully"
    else:
        final_result_str = str(result_str)
        # 前置截断：执行完成后立即截断，防止长输出进入对话历史
        final_result_str = _smart_truncate_result(final_result_str, tool_name)

    observation_text = (
        f"【Tool Result】\n"
        f"Tool: {tool_name}\n"
        f"Result:\n{final_result_str}"
    )

    return observation_text, images


async def _execute_single_tool(
    tool_inv: dict[str, Any],
    agent_state: Any | None,
    tracer: Any | None,
    agent_id: str,
) -> tuple[str, list[dict[str, Any]], bool, bool]:
    """Execute a single tool call.

    Returns:
        (observation_text, images, should_agent_finish, retry_pending)
        retry_pending=True 表示本次工具调用因参数问题失败，需要通知 LLM 重试。
    """
    tool_name = tool_inv.get("toolName", "unknown")
    args = tool_inv.get("args", {})
    execution_id = None
    should_agent_finish = False
    execution_started_at = time.monotonic()

    if tracer:
        execution_id = tracer.log_tool_execution_start(agent_id, tool_name, args)
    logger.info(
        "",
        extra={
            "tool_call_id": execution_id if execution_id is not None else "-",
            "log_block_title": "工具执行开始",
            "log_block_sections": [
                ("调用信息", f"工具: {tool_name}\nAgent: {agent_id}"),
                ("完整参数", _format_log_payload(args)),
            ],
        },
    )

    try:
        result = await execute_tool_invocation(tool_inv, agent_state)

        is_error, error_payload = _check_error_result(result)

        if (
            tool_name in ("finish_scan", "agent_finish")
            and not is_error
            and isinstance(result, dict)
        ):
            if tool_name == "finish_scan":
                should_agent_finish = result.get("scan_completed", False)
            elif tool_name == "agent_finish":
                should_agent_finish = result.get("agent_completed", False)

        _update_tracer_with_result(tracer, execution_id, is_error, result, error_payload)
        logger.info(
            "",
            extra={
                "tool_call_id": execution_id if execution_id is not None else "-",
                "log_block_title": "工具执行结果",
                "log_block_sections": [
                    ("调用信息", f"工具: {tool_name}\n状态: {'失败' if is_error else '成功'}"),
                    ("耗时", f"{int((time.monotonic() - execution_started_at) * 1000)}ms"),
                    ("原始输出", _format_log_payload(result)),
                ],
            },
        )

    except (ConnectionError, RuntimeError, ValueError, TypeError, OSError) as e:
        error_msg = str(e)
        if tracer and execution_id:
            tracer.update_tool_execution(execution_id, "error", error_msg)
        logger.exception(
            "",
            extra={
                "tool_call_id": execution_id if execution_id is not None else "-",
                "log_block_title": "工具执行异常",
                "log_block_sections": [
                    ("调用信息", f"工具: {tool_name}\n状态: 失败"),
                    ("耗时", f"{int((time.monotonic() - execution_started_at) * 1000)}ms"),
                    ("完整参数", _format_log_payload(args)),
                    ("错误", error_msg),
                ],
            },
        )
        # 检测是否为参数校验失败，如果是，构造重试消息而不触发异常
        if _detect_param_error(error_msg):
            retry_message = build_tool_retry_message(
                tool_name=tool_name,
                original_args=args,
                error_message=error_msg,
                agent_state=agent_state,
            )
            logger.info(
                "事件=tool_retry_pending 说明=检测到参数错误，触发工具重试 字段=tool=%s",
                tool_name,
            )
            return retry_message, [], should_agent_finish, True
        raise

    observation_text, images = _format_tool_result(tool_name, result)

    # 检查结果中是否包含参数相关的错误（例如 finish_scan 的非空校验）
    if is_error and isinstance(error_payload, dict):
        err_msg = str(error_payload.get("error", "") or error_payload.get("message", ""))
        if _detect_param_error(err_msg):
            retry_message = build_tool_retry_message(
                tool_name=tool_name,
                original_args=args,
                error_message=err_msg,
                agent_state=agent_state,
            )
            logger.info(
                "事件=tool_retry_pending 说明=检测到参数错误（返回结果中），触发工具重试 字段=tool=%s",
                tool_name,
            )
            return retry_message, [], should_agent_finish, True

    return observation_text, images, should_agent_finish, False


def _format_log_payload(value: Any) -> str:
    """以完整、稳定的 JSON 形式展示工具输入输出，方便终端排障。"""
    try:
        return json.dumps(value, ensure_ascii=False, indent=2, default=str)
    except (TypeError, ValueError):
        return str(value)


def _get_tracer_and_agent_id(agent_state: Any | None) -> tuple[Any | None, str]:
    try:
        from core.ops_signal.scan_journal import get_global_tracer

        tracer = get_global_tracer()
        agent_id = agent_state.agent_id if agent_state else "unknown_agent"
    except (ImportError, AttributeError):
        tracer = None
        agent_id = "unknown_agent"

    return tracer, agent_id


async def process_tool_invocations(
    tool_invocations: list[dict[str, Any]],
    conversation_history: list[dict[str, Any]],
    agent_state: Any | None = None,
) -> tuple[bool, bool]:
    """处理工具调用。

    Returns:
        (should_agent_finish, retry_pending)
        retry_pending=True 表示有工具因参数问题需要重试。
    """
    observation_parts: list[str] = []
    all_images: list[dict[str, Any]] = []
    should_agent_finish = False
    retry_pending = False

    tracer, agent_id = _get_tracer_and_agent_id(agent_state)

    for tool_inv in tool_invocations:
        observation_text, images, tool_should_finish, tool_retry = await _execute_single_tool(
            tool_inv, agent_state, tracer, agent_id
        )
        observation_parts.append(observation_text)
        all_images.extend(images)

        if tool_retry:
            retry_pending = True

        if tool_should_finish:
            should_agent_finish = True

    if retry_pending:
        # 参数错误时，将重试引导消息写入对话历史，不写 Tool Results
        for msg_text in observation_parts:
            conversation_history.append({"role": "user", "content": msg_text})
        return should_agent_finish, True

    if all_images:
        content = [{"type": "text", "text": "Tool Results:\n\n" + "\n\n".join(observation_parts)}]
        content.extend(all_images)
        conversation_history.append({"role": "user", "content": content})
    else:
        observation_content = "Tool Results:\n\n" + "\n\n".join(observation_parts)
        conversation_history.append({"role": "user", "content": observation_content})

    return should_agent_finish, False


def extract_screenshot_from_result(result: Any) -> str | None:
    if not isinstance(result, dict):
        return None

    screenshot = result.get("screenshot")
    if isinstance(screenshot, str) and screenshot:
        return screenshot

    return None


def remove_screenshot_from_result(result: Any) -> Any:
    if not isinstance(result, dict):
        return result

    result_copy = result.copy()
    if "screenshot" in result_copy:
        result_copy["screenshot"] = "[Image data extracted - see attached image]"

    return result_copy
