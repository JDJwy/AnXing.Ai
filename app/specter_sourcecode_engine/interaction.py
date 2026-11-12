from __future__ import annotations

import json
import logging
import os
import queue
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from app.config import Config
from app.specter_sourcecode_engine.models import TaskControlMessage, TaskScanMessage
from core.ai_gateway.utils import normalize_model_name_for_runtime
from core.sandbox import cleanup_runtime


if TYPE_CHECKING:
    from collections.abc import Iterator

    from app.specter_sourcecode_engine.tracer_bridge import TaskEventEmitter
    from core.ops_signal.scan_journal import Tracer


logger = logging.getLogger(__name__)

SCAN_COMPLETED_READY = "scan_completed_ready"
INTERACTION_CLOSED = "interaction_closed"
RUNTIME_MISSING_MESSAGE = "会话运行时已失效，无法继续按原 Agent 上下文对话。"

_READONLY_SYSTEM_INSTRUCTION = """你正处于对已完成的安全扫描的只读复访问模式。
请使用保留的对话上下文和扫描证据回答用户问题。
不要调用工具。不要创建、修改或撤销发现。不要更改最终报告。
如果保留的上下文不足，请说明缺少什么内容，并建议用户在哪里可以查看已生成的产物。"""


class InteractionRuntime:
    """扫描子进程内的交互运行时。"""

    def __init__(
        self,
        *,
        task_message: TaskScanMessage,
        control_queue: Any,
        status_queue: Any,
        emitter: TaskEventEmitter,
        poll_interval_sec: float,
    ) -> None:
        self._task_message = task_message
        self._control_queue = control_queue
        self._status_queue = status_queue
        self._emitter = emitter
        self._poll_interval_sec = max(float(poll_interval_sec), 0.1)
        self._stop_event = threading.Event()
        self._listener_thread: threading.Thread | None = None
        self._scan_completed = False
        self._pending_root_messages: list[TaskControlMessage] = []
        self._readonly_llm_env_overrides = _build_readonly_llm_env_overrides(
            task_message=task_message,
        )

    def start(self) -> None:
        if self._listener_thread is not None:
            return
        self._listener_thread = threading.Thread(
            target=self._control_loop,
            name=f"specter-interaction-{self._task_message.execution_id}",
            daemon=True,
        )
        self._listener_thread.start()
        logger.info(
            "交互运行时监听线程已启动。execution_id=%s session_id=%s thread_name=%s",
            self._task_message.execution_id,
            self._task_message.session_id,
            self._listener_thread.name,
        )

    def notify_scan_completed(self) -> None:
        self._scan_completed = True
        self._send_status({"type": SCAN_COMPLETED_READY})
        self._flush_pending_root_messages()
        logger.info(
            "扫描已完成并进入交互等待态。execution_id=%s session_id=%s",
            self._task_message.execution_id,
            self._task_message.session_id,
        )

    async def wait_until_closed(self) -> None:
        while not self._stop_event.is_set():
            self._flush_pending_root_messages()
            await _sleep(self._poll_interval_sec)
        self._send_status({"type": INTERACTION_CLOSED})

    def stop(self) -> None:
        self._stop_event.set()
        listener_thread = self._listener_thread
        if listener_thread is not None and listener_thread.is_alive():
            listener_thread.join(timeout=self._poll_interval_sec + 1.0)
        logger.info(
            "交互运行时监听线程已停止。execution_id=%s session_id=%s",
            self._task_message.execution_id,
            self._task_message.session_id,
        )

    def _control_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                raw_message = self._control_queue.get(timeout=self._poll_interval_sec)
            except queue.Empty:
                self._flush_pending_root_messages()
                continue
            except (EOFError, OSError):
                logger.exception(
                    "交互控制 IPC 队列读取失败，运行时将退出。execution_id=%s session_id=%s",
                    self._task_message.execution_id,
                    self._task_message.session_id,
                )
                self._stop_event.set()
                break

            try:
                control_message = _coerce_control_message(raw_message)
                self._handle_control_message(control_message)
            except Exception:
                logger.exception(
                    "处理交互控制消息失败。execution_id=%s session_id=%s",
                    self._task_message.execution_id,
                    self._task_message.session_id,
                )

    def _handle_control_message(self, control_message: TaskControlMessage) -> None:
        if control_message.command == "end_interaction":
            logger.info(
                "收到结束交互指令。execution_id=%s session_id=%s message_id=%s",
                control_message.execution_id,
                control_message.session_id,
                control_message.message_id,
            )
            self._stop_event.set()
            return

        self._handle_user_message(control_message)

    def _handle_user_message(self, control_message: TaskControlMessage) -> None:
        target_agent_id = self._resolve_target_agent_id(control_message.target_agent_id)
        if target_agent_id is None:
            self._pending_root_messages.append(control_message)
            logger.info(
                "Root Agent 尚未注册，用户消息已暂存。execution_id=%s session_id=%s message_id=%s",
                control_message.execution_id,
                control_message.session_id,
                control_message.message_id,
            )
            return
        self._dispatch_user_message(
            control_message=control_message,
            target_agent_id=target_agent_id,
        )

    def _dispatch_user_message(
        self,
        *,
        control_message: TaskControlMessage,
        target_agent_id: str,
    ) -> None:
        state, node = _lookup_agent(target_agent_id)
        if state is None and node is None:
            self._publish_agent_message(
                agent_id=target_agent_id,
                agent_name="Unknown Agent",
                content="目标 Agent 上下文不存在，无法继续按该 Agent 对话。",
                source_user_message_id=control_message.message_id,
            )
            return

        if self._should_use_readonly_followup(state=state, node=node):
            self._run_readonly_followup(
                control_message=control_message,
                target_agent_id=target_agent_id,
                state=state,
                node=node,
            )
            return

        self._append_user_message(
            control_message=control_message,
            target_agent_id=target_agent_id,
        )

    def _should_use_readonly_followup(self, *, state: Any | None, node: dict[str, Any] | None) -> bool:
        if self._scan_completed:
            return True
        if state is not None and bool(getattr(state, "completed", False)):
            return True
        status = str((node or {}).get("status", "")).strip().lower()
        return status in {"completed", "finished", "failed", "error", "stopped"}

    def _append_user_message(
        self,
        *,
        control_message: TaskControlMessage,
        target_agent_id: str,
    ) -> None:
        from core.capability_hub.collab.agent_graph import graph_actions

        message_data = {
            "id": control_message.message_id,
            "from": "user",
            "to": target_agent_id,
            "content": control_message.content or "",
            "message_type": "instruction",
            "priority": "high",
            "timestamp": control_message.created_at,
            "delivered": True,
            "read": False,
        }
        graph_actions._agent_messages.setdefault(target_agent_id, []).append(message_data)
        logger.info(
            "用户消息已投递到 Agent 消息队列。execution_id=%s session_id=%s agent_id=%s message_id=%s",
            control_message.execution_id,
            control_message.session_id,
            target_agent_id,
            control_message.message_id,
        )

    def _run_readonly_followup(
        self,
        *,
        control_message: TaskControlMessage,
        target_agent_id: str,
        state: Any | None,
        node: dict[str, Any] | None,
    ) -> None:
        if state is None:
            self._publish_agent_message(
                agent_id=target_agent_id,
                agent_name=_agent_name(target_agent_id=target_agent_id, state=state, node=node),
                content="目标 Agent 状态不存在，无法读取保留上下文回答。",
                source_user_message_id=control_message.message_id,
            )
            return

        user_question = control_message.content or ""
        agent_name = _agent_name(target_agent_id=target_agent_id, state=state, node=node)
        try:
            response_content = _generate_readonly_response(
                state=state,
                user_question=user_question,
                llm_env_overrides=self._readonly_llm_env_overrides,
            )
        except Exception as exc:
            logger.exception(
                "只读问答生成失败。execution_id=%s session_id=%s agent_id=%s message_id=%s",
                control_message.execution_id,
                control_message.session_id,
                target_agent_id,
                control_message.message_id,
            )
            response_content = f"只读问答生成失败：{_describe_exception_briefly(exc)}"

        state.add_message("user", user_question)
        state.add_message("assistant", response_content)
        self._publish_agent_message(
            agent_id=target_agent_id,
            agent_name=agent_name,
            content=response_content,
            source_user_message_id=control_message.message_id,
        )

    def _publish_agent_message(
        self,
        *,
        agent_id: str,
        agent_name: str,
        content: str,
        source_user_message_id: str | None,
    ) -> None:
        self._emitter.publish(
            event_type="agent_message",
            payload={
                "agent_id": agent_id,
                "agent_name": agent_name,
                "role": "assistant",
                "content": content,
                "mode": "readonly_followup",
                "source_user_message_id": source_user_message_id,
            },
        )

    def _resolve_target_agent_id(self, requested_agent_id: str | None) -> str | None:
        if requested_agent_id:
            return requested_agent_id

        from core.capability_hub.collab.agent_graph import graph_actions

        root_agent_id = graph_actions._root_agent_id
        if root_agent_id:
            return root_agent_id

        for agent_id, node in graph_actions._agent_graph.get("nodes", {}).items():
            if node.get("parent_id") is None:
                return str(agent_id)
        return None

    def _flush_pending_root_messages(self) -> None:
        if not self._pending_root_messages:
            return

        target_agent_id = self._resolve_target_agent_id(None)
        if target_agent_id is None:
            return

        pending_messages = list(self._pending_root_messages)
        self._pending_root_messages.clear()
        for control_message in pending_messages:
            self._dispatch_user_message(
                control_message=control_message,
                target_agent_id=target_agent_id,
            )

    def _send_status(self, payload: dict[str, Any]) -> None:
        status_payload = {
            **payload,
            "execution_id": self._task_message.execution_id,
            "session_id": self._task_message.session_id,
            "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        }
        try:
            self._status_queue.put(status_payload)
        except Exception:
            logger.exception(
                "发送交互运行时状态失败。execution_id=%s session_id=%s payload_type=%s",
                self._task_message.execution_id,
                self._task_message.session_id,
                payload.get("type"),
            )


def finalize_interaction_runtime(*, tracer: Tracer) -> None:
    """结束交互运行时并清理保留的扫描资源。"""
    tracer.cleanup()
    cleanup_runtime()
    clear_agent_runtime_state()


def clear_agent_runtime_state() -> None:
    """清理 Agent 图、实例和消息缓存。"""
    from core.capability_hub.collab.agent_graph import graph_actions

    graph_actions._agent_graph["nodes"].clear()
    graph_actions._agent_graph["edges"].clear()
    graph_actions._agent_messages.clear()
    graph_actions._running_agents.clear()
    graph_actions._agent_instances.clear()
    graph_actions._agent_states.clear()
    graph_actions._root_agent_id = None


def build_runtime_missing_event_payload(*, control_message: TaskControlMessage) -> dict[str, Any]:
    return {
        "event_id": f"evt_{uuid4().hex}",
        "task_id": control_message.task_id,
        "session_id": control_message.session_id,
        "execution_id": control_message.execution_id,
        "seq": 0,
        "event_type": "runtime_missing",
        "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "payload": {
            "message": RUNTIME_MISSING_MESSAGE,
            "execution_id": control_message.execution_id,
            "session_id": control_message.session_id,
        },
    }


def _coerce_control_message(raw_message: Any) -> TaskControlMessage:
    if isinstance(raw_message, TaskControlMessage):
        return raw_message
    if isinstance(raw_message, dict):
        return TaskControlMessage.from_raw(raw_message)
    raise TypeError("交互控制消息类型无效。")


def _lookup_agent(target_agent_id: str) -> tuple[Any | None, dict[str, Any] | None]:
    from core.capability_hub.collab.agent_graph import graph_actions

    state = graph_actions._agent_states.get(target_agent_id)
    node = graph_actions._agent_graph.get("nodes", {}).get(target_agent_id)
    return state, node


def _agent_name(
    *,
    target_agent_id: str,
    state: Any | None,
    node: dict[str, Any] | None,
) -> str:
    if state is not None and getattr(state, "agent_name", None):
        return str(state.agent_name)
    if node and node.get("name"):
        return str(node["name"])
    return target_agent_id


def _generate_readonly_response(
    *,
    state: Any,
    user_question: str,
    llm_env_overrides: dict[str, str] | None = None,
) -> str:
    with _temporary_environment(llm_env_overrides or {}):
        messages = _build_readonly_messages(state=state, user_question=user_question)
        completion_args = _build_readonly_completion_args(messages=messages)
        response = call_llm_completion(completion_args)
    content = _extract_completion_content(response)
    cleaned_content = clean_content(content)
    if cleaned_content:
        return cleaned_content
    return "保留上下文不足，无法生成可靠回答。请查看已生成的报告、漏洞列表和证据链。"


def _build_readonly_messages(*, state: Any, user_question: str) -> list[dict[str, Any]]:
    history = _normalize_history(getattr(state, "messages", []))
    context_message = {
        "role": "user",
        "content": (
            "<agent_context>\n"
            f"Agent ID: {getattr(state, 'agent_id', '')}\n"
            f"Agent name: {getattr(state, 'agent_name', '')}\n"
            f"Parent agent ID: {getattr(state, 'parent_id', None)}\n"
            f"Assigned task: {_stringify_content(getattr(state, 'task', ''))}\n"
            f"Final result: {_stringify_content(getattr(state, 'final_result', None))}\n"
            "</agent_context>"
        ),
    }
    return [
        {"role": "system", "content": _READONLY_SYSTEM_INSTRUCTION},
        context_message,
        *history[-80:],
        {"role": "user", "content": user_question},
    ]


def _normalize_history(raw_messages: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_messages, list):
        return []
    normalized: list[dict[str, Any]] = []
    for item in raw_messages:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role", "user")).strip().lower()
        if role not in {"system", "user", "assistant"}:
            role = "user"
        content = _stringify_content(item.get("content", ""))
        if content:
            message: dict[str, Any] = {"role": role, "content": content}
            if role == "assistant":
                # DeepSeek 思考模式要求 assistant 消息回传 reasoning_content
                reasoning = item.get("reasoning_content") or _extract_thinking_text(
                    item.get("thinking_blocks")
                )
                if isinstance(reasoning, str) and reasoning:
                    message["reasoning_content"] = reasoning
            normalized.append(message)
    return normalized


def _extract_thinking_text(thinking_blocks: Any) -> str:
    if not isinstance(thinking_blocks, list):
        return ""
    parts: list[str] = []
    for block in thinking_blocks:
        if isinstance(block, dict):
            text = block.get("text")
            if isinstance(text, str) and text.strip():
                parts.append(text.strip())
    return "\n".join(parts)


def _stringify_content(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    try:
        return json.dumps(content, ensure_ascii=False, default=str)
    except TypeError:
        return str(content)


def _build_readonly_completion_args(*, messages: list[dict[str, Any]]) -> dict[str, Any]:
    from core.ai_gateway.config import LLMConfig
    from core.ai_gateway.utils import resolve_specter_model

    llm_config = LLMConfig(skills=[])
    # 规范化模型名（无前缀时默认加 openai/）
    litellm_model, _ = resolve_specter_model(llm_config.model_name)
    completion_args: dict[str, Any] = {
        "model": litellm_model or llm_config.model_name,
        "messages": messages,
        "timeout": llm_config.timeout,
    }
    if api_key := Config.get("llm_api_key"):
        completion_args["api_key"] = api_key
    if api_base := (
        Config.get("llm_api_base")
        or Config.get("openai_api_base")
        or Config.get("litellm_base_url")
        or Config.get("ollama_api_base")
    ):
        completion_args["api_base"] = api_base

    reasoning_effort = Config.get("specter_reasoning_effort")
    if reasoning_effort and _supports_reasoning(model_name=str(llm_config.model_name)):
        completion_args["reasoning_effort"] = reasoning_effort
    return completion_args


def _build_readonly_llm_env_overrides(*, task_message: TaskScanMessage) -> dict[str, str]:
    engine_config = (
        task_message.engine_config if isinstance(task_message.engine_config, dict) else {}
    )
    llm_config = engine_config.get("llm", {}) if isinstance(engine_config.get("llm"), dict) else {}
    raw_model_name = _optional_str(llm_config.get("model_name"))
    normalized_model_name = normalize_model_name_for_runtime(raw_model_name)
    overrides = {
        "SPECTER_LLM": normalized_model_name,
        "LLM_API_KEY": _optional_str(llm_config.get("api_key")),
        "LLM_API_BASE": _optional_str(llm_config.get("api_base")),
        "LLM_TIMEOUT": _optional_str(llm_config.get("timeout_sec")),
        "SPECTER_REASONING_EFFORT": _optional_str(llm_config.get("reasoning_effort")),
        "SPECTER_LLM_MAX_RETRIES": _optional_str(llm_config.get("max_retries")),
    }
    return {key: value for key, value in overrides.items() if value is not None}


def _optional_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


@contextmanager
def _temporary_environment(overrides: dict[str, str]) -> Iterator[None]:
    """临时注入任务级 LLM 环境避免等待态问答丢失扫描配置。"""

    previous_values = {key: os.environ.get(key) for key in overrides}
    try:
        for key, value in overrides.items():
            os.environ[key] = value
        yield
    finally:
        for key, previous in previous_values.items():
            if previous is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = previous


def _supports_reasoning(*, model_name: str) -> bool:
    try:
        from litellm import supports_reasoning
        from core.ai_gateway.utils import resolve_canonical_model

        model = resolve_canonical_model(model_name) or model_name
        return bool(supports_reasoning(model=model))
    except Exception:
        return False


def _extract_completion_content(response: Any) -> str:
    if response and getattr(response, "choices", None):
        message = response.choices[0].message
        content = getattr(message, "content", None) or ""
        if content:
            return str(content)
        refusal = getattr(message, "refusal", None) or ""
        return str(refusal)
    return ""


def call_llm_completion(completion_args: dict[str, Any]) -> Any:
    from core.ai_gateway.client import call_llm_completion as _call_llm_completion

    return _call_llm_completion(completion_args)


def clean_content(content: str) -> str:
    from core.ai_gateway.utils import clean_content as _clean_content

    return _clean_content(content)


def _describe_exception_briefly(exc: Exception) -> str:
    try:
        from core.ai_gateway.client import describe_exception_briefly

        return describe_exception_briefly(exc)
    except Exception:
        return f"{type(exc).__name__}: {exc}"


async def _sleep(seconds: float) -> None:
    import asyncio

    await asyncio.sleep(seconds)
