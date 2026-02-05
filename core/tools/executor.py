import inspect
import logging
from typing import Any
from core.telemetry.tracer import get_global_tracer
import httpx

from app.config import Config


if (Config.get("strix_sandbox_mode") or "false").lower() == "false":
    from core.sandbox import get_runtime

from .argument_parser import convert_arguments
from .registry import (
    get_tool_by_name,
    get_tool_names,
    get_tool_param_schema,
    needs_agent_state,
    should_execute_in_sandbox,
)


_SERVER_TIMEOUT = float(Config.get("strix_sandbox_execution_timeout") or "120")
SANDBOX_EXECUTION_TIMEOUT = _SERVER_TIMEOUT + 30
SANDBOX_CONNECT_TIMEOUT = float(Config.get("strix_sandbox_connect_timeout") or "10")

logger = logging.getLogger(__name__)


def _tool_io_debug_enabled() -> bool:
    value = Config.get("strix_debug") or Config.get("strix_log_debug")
    if not value:
        return False
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _summarize_tool_args(args: dict[str, Any]) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    for key, value in args.items():
        if isinstance(value, str):
            if len(value) > 200:
                summary[key] = value[:200] + "...[truncated]"
            else:
                summary[key] = value
        elif isinstance(value, (int, float, bool)) or value is None:
            summary[key] = value
        elif isinstance(value, list):
            summary[key] = f"<list len={len(value)}>"
        elif isinstance(value, dict):
            summary[key] = f"<dict keys={len(value)}>"
        else:
            summary[key] = f"<{type(value).__name__}>"
    return summary


def execute_tool(tool_name: str, agent_state: Any | None = None, **kwargs: Any) -> Any:
    execute_in_sandbox = should_execute_in_sandbox(tool_name)
    sandbox_mode = (Config.get("strix_sandbox_mode") or "false").lower() == "true"
    no_docker_mode = (Config.get("strix_no_docker") or "false").lower() == "true"

    if execute_in_sandbox and not sandbox_mode and not no_docker_mode:
        return _execute_tool_in_sandbox(tool_name, agent_state, **kwargs)

    return _execute_tool_locally(tool_name, agent_state, **kwargs)


def _execute_tool_in_sandbox(tool_name: str, agent_state: Any, **kwargs: Any) -> Any:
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
    server_url = runtime.get_sandbox_url(agent_state.sandbox_id, tool_server_port)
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

    with httpx.Client(trust_env=False, timeout=timeout) as client:
        try:
            response = client.post(request_url, json=request_data, headers=headers)
            response.raise_for_status()
            response_data = response.json()
            if response_data.get("error"):
                raise RuntimeError(f"Sandbox execution error: {response_data['error']}")
            return response_data.get("result")
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 401:
                raise RuntimeError("Authentication failed: Invalid or missing sandbox token") from e
            raise RuntimeError(f"HTTP error calling tool server: {e.response.status_code}") from e
        except httpx.RequestError as e:
            error_type = type(e).__name__
            raise RuntimeError(f"Request error calling tool server: {error_type}") from e


def _execute_tool_locally(tool_name: str, agent_state: Any | None, **kwargs: Any) -> Any:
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

    if inspect.isawaitable(result):
        raise RuntimeError(f"Tool '{tool_name}' returned awaitable in sync mode")
    return result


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


def execute_tool_with_validation(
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
        result = execute_tool(tool_name, agent_state, **kwargs)
    except Exception as e:  # noqa: BLE001
        error_str = str(e)
        if len(error_str) > 500:
            error_str = error_str[:500] + "... [truncated]"
        return f"Error executing {tool_name}: {error_str}"
    else:
        return result


def execute_tool_invocation(tool_inv: dict[str, Any], agent_state: Any | None = None) -> Any:
    tool_name = tool_inv.get("toolName")
    tool_args = tool_inv.get("args", {})

    return execute_tool_with_validation(tool_name, agent_state, **tool_args)


def _check_error_result(result: Any) -> tuple[bool, Any]:
    is_error = False
    error_payload: Any = None

    if isinstance(result, dict):
        if "error" in result:
            is_error = True
            error_payload = result.get("error") or result
        elif result.get("success") is False:
            is_error = True
            error_payload = result.get("error") or result.get("message") or result
    elif isinstance(result, str):
        normalized = result.strip().lower()
        if normalized.startswith("error"):
            is_error = True
            error_payload = result

    return is_error, error_payload


def _summarize_error_payload(error_payload: Any) -> str:
    if error_payload is None:
        return "unknown"

    if isinstance(error_payload, dict):
        value = (
            error_payload.get("error")
            or error_payload.get("message")
            or error_payload.get("detail")
            or error_payload
        )
    else:
        value = error_payload

    text = str(value)
    text = " ".join(text.split())
    if len(text) > 500:
        text = text[:500] + "... [truncated]"
    return text


def _log_tool_result(tool_name: str, is_error: bool, error_payload: Any) -> None:
    if is_error:
        reason = _summarize_error_payload(error_payload)
        logger.info(
            "事件=tool_result 说明=工具调用结果 字段=tool=%s status=failed reason=%s",
            tool_name,
            reason,
        )
    else:
        logger.info(
            "事件=tool_result 说明=工具调用结果 字段=tool=%s status=success",
            tool_name,
        )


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
        if len(final_result_str) > 10000:
            start_part = final_result_str[:4000]
            end_part = final_result_str[-4000:]
            final_result_str = start_part + "\n\n... [middle content truncated] ...\n\n" + end_part

    observation_xml = (
        f"<tool_result>\n<tool_name>{tool_name}</tool_name>\n"
        f"<result>{final_result_str}</result>\n</tool_result>"
    )

    return observation_xml, images


def _extract_result_text(observation_xml: str) -> str | None:
    if not isinstance(observation_xml, str) or not observation_xml:
        return None
    start_token = "<result>"
    end_token = "</result>"
    start = observation_xml.find(start_token)
    if start == -1:
        return None
    start += len(start_token)
    end = observation_xml.find(end_token, start)
    if end == -1:
        return None
    return observation_xml[start:end].strip()


def _parse_result_payload(result_text: str) -> Any | None:
    text = result_text.strip()
    if not text or text.lower() in {"none", "null"}:
        return None

    import ast
    import json

    for parser in (json.loads, ast.literal_eval):
        try:
            return parser(text)
        except (ValueError, SyntaxError, json.JSONDecodeError):
            continue

    return None


def _coerce_str_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str)]


def _extract_file_lists(observation_xml: str) -> tuple[list[str], list[str]] | None:
    result_text = _extract_result_text(observation_xml)
    if not result_text:
        return None

    payload = _parse_result_payload(result_text)
    if not isinstance(payload, dict):
        return None

    files = _coerce_str_list(payload.get("files"))
    dirs = _coerce_str_list(payload.get("directories"))
    if not files and not dirs:
        return None

    return files, dirs


def _print_list(name: str, items: list[str]) -> None:
    print(f"{name}:")
    for item in items:
        print(f"  - {item}")


def _execute_single_tool(
    tool_inv: dict[str, Any],
    agent_state: Any | None,
    tracer: Any | None,
    agent_id: str,
) -> tuple[str, list[dict[str, Any]], bool]:
    tool_name = tool_inv.get("toolName", "unknown")
    args = tool_inv.get("args", {})
    execution_id = None
    should_agent_finish = False

    if tracer:
        execution_id = tracer.log_tool_execution_start(agent_id, tool_name, args)

    if logger.isEnabledFor(logging.DEBUG):
        logger.debug(
            "Tool execution started: %s agent=%s args=%s",
            tool_name,
            agent_id,
            _summarize_tool_args(args),
        )

    try:
        result = execute_tool_invocation(tool_inv, agent_state)

        is_error, error_payload = _check_error_result(result)
        _log_tool_result(tool_name, is_error, error_payload)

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
        if logger.isEnabledFor(logging.DEBUG):
            if is_error:
                logger.debug(
                    "Tool execution error: %s agent=%s error=%s",
                    tool_name,
                    agent_id,
                    error_payload,
                )
            else:
                logger.debug("Tool execution completed: %s agent=%s", tool_name, agent_id)

    except (ConnectionError, RuntimeError, ValueError, TypeError, OSError) as e:
        error_msg = str(e)
        _log_tool_result(tool_name, True, error_msg)
        if tracer and execution_id:
            tracer.update_tool_execution(execution_id, "error", error_msg)
        logger.exception("Tool execution failed: %s agent=%s", tool_name, agent_id)
        raise

    observation_xml, images = _format_tool_result(tool_name, result)
    if tracer and hasattr(tracer, "record_tool_result"):
        tracer.record_tool_result(observation_xml)
    if _tool_io_debug_enabled():
        print("[tool-result]\n" + observation_xml, flush=True)
    return observation_xml, images, should_agent_finish


def _get_tracer_and_agent_id(agent_state: Any | None) -> tuple[Any | None, str]:
    try:
        tracer = get_global_tracer()
        agent_id = agent_state.agent_id if agent_state else "unknown_agent"
    except (ImportError, AttributeError):
        tracer = None
        agent_id = "unknown_agent"

    return tracer, agent_id


def process_tool_invocations(
    tool_invocations: list[dict[str, Any]],
    conversation_history: list[dict[str, Any]],
    agent_state: Any | None = None,
) -> bool:
    observation_parts: list[str] = []
    all_images: list[dict[str, Any]] = []
    should_agent_finish = False

    tracer, agent_id = _get_tracer_and_agent_id(agent_state)

    for tool_inv in tool_invocations:
        observation_xml, images, tool_should_finish = _execute_single_tool(
            tool_inv, agent_state, tracer, agent_id
        )
        observation_parts.append(observation_xml)
        all_images.extend(images)

        if tool_should_finish:
            should_agent_finish = True

    if all_images:
        content = [{"type": "text", "text": "Tool Results:\n\n" + "\n\n".join(observation_parts)}]
        content.extend(all_images)
        conversation_history.append({"role": "user", "content": content})
    else:
        observation_content = "Tool Results:\n\n" + "\n\n".join(observation_parts)
        conversation_history.append({"role": "user", "content": observation_content})

    return should_agent_finish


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
