import contextlib
import logging
import time
from typing import TYPE_CHECKING, Any, Optional
from core.telemetry.tracer import get_global_tracer

if TYPE_CHECKING:
    from core.telemetry.tracer import Tracer

from jinja2 import (
    Environment,
    FileSystemLoader,
    select_autoescape,
)

from core.llm import LLM, LLMConfig, LLMRequestFailedError
from core.llm.memory_compressor import _extract_message_text, _get_message_tokens
from core.llm.utils import clean_content
from core.sandbox import SandboxInitializationError
from core.tools import process_tool_invocations
from app.config import Config
from core.utils.resource_paths import get_strix_resource_path

from .state import AgentState


logger = logging.getLogger(__name__)


class AgentMeta(type):
    agent_name: str
    jinja_env: Environment

    def __new__(cls, name: str, bases: tuple[type, ...], attrs: dict[str, Any]) -> type:
        new_cls = super().__new__(cls, name, bases, attrs)

        if name == "BaseAgent":
            return new_cls

        prompt_dir = get_strix_resource_path("agents", name)

        new_cls.agent_name = name
        new_cls.jinja_env = Environment(
            loader=FileSystemLoader(prompt_dir),
            autoescape=select_autoescape(enabled_extensions=(), default_for_string=False),
        )

        return new_cls


class BaseAgent(metaclass=AgentMeta):
    max_iterations = 300
    agent_name: str = ""
    jinja_env: Environment
    default_llm_config: LLMConfig | None = None

    def __init__(self, config: dict[str, Any]):
        self.config = config

        self.local_sources = config.get("local_sources", [])

        if "max_iterations" in config:
            self.max_iterations = config["max_iterations"]

        self.llm_config_name = config.get("llm_config_name", "default")
        self.llm_config = config.get("llm_config", self.default_llm_config)
        if self.llm_config is None:
            raise ValueError("llm_config is required but not provided")

        self.state = AgentState(
            agent_name="Root Agent",
            max_iterations=self.max_iterations,
        )

        self.llm = LLM(self.llm_config, agent_name=self.agent_name)

        self._current_task: Any | None = None
        self._force_stop = False

        tracer = get_global_tracer()
        if tracer:
            tracer.log_agent_creation(
                agent_id=self.state.agent_id,
                name=self.state.agent_name,
                task=self.state.task,
                parent_id=self.state.parent_id,
            )
            if self.state.parent_id is None:
                scan_config = tracer.scan_config or {}
                exec_id = tracer.log_tool_execution_start(
                    agent_id=self.state.agent_id,
                    tool_name="scan_start_info",
                    args=scan_config,
                )
                tracer.update_tool_execution(execution_id=exec_id, status="completed", result={})

            else:
                exec_id = tracer.log_tool_execution_start(
                    agent_id=self.state.agent_id,
                    tool_name="subagent_start_info",
                    args={
                        "name": self.state.agent_name,
                        "task": self.state.task,
                        "parent_id": self.state.parent_id,
                    },
                )
                tracer.update_tool_execution(execution_id=exec_id, status="completed", result={})

    def agent_loop(self, task: str) -> dict[str, Any]:  # noqa: PLR0912, PLR0915
        tracer = get_global_tracer()

        try:
            self._initialize_sandbox_and_state(task)
        except SandboxInitializationError as e:
            return self._handle_sandbox_error(e, tracer)

        while True:
            if self._force_stop:
                self._force_stop = False
                self._enter_waiting_state(tracer, was_cancelled=True)
                continue

            if self.state.is_waiting_for_input():
                self._wait_for_input()
                continue

            if self.state.should_stop():
                return self.state.final_result or {}

            if self.state.llm_failed:
                self._wait_for_input()
                continue

            # 迭代+1
            self.state.increment_iteration()
            logger.info(
                "事件=agent_loop 说明=进入第%d轮迭代",
                self.state.iteration,
            )

            # 迭代次数将要用尽，添加警告信息到message中
            if (
                self.state.is_approaching_max_iterations()
                and not self.state.max_iterations_warning_sent
            ):
                self.state.max_iterations_warning_sent = True
                remaining = self.state.max_iterations - self.state.iteration
                warning_msg = (
                    f"URGENT: You are approaching the maximum iteration limit. "
                    f"Current: {self.state.iteration}/{self.state.max_iterations} "
                    f"({remaining} iterations remaining). "
                    f"Please prioritize completing your required task(s) and calling "
                    f"the appropriate finish tool (finish_scan for root agent, "
                    f"agent_finish for sub-agents) as soon as possible."
                )
                self.state.add_message("user", warning_msg)

            if self.state.iteration == self.state.max_iterations - 3:
                final_warning_msg = (
                    "CRITICAL: You have only 3 iterations left! "
                    "Your next message MUST be the tool call to the appropriate "
                    "finish tool: finish_scan if you are the root agent, or "
                    "agent_finish if you are a sub-agent. "
                    "No other actions should be taken except finishing your work "
                    "immediately."
                )
                self.state.add_message("user", final_warning_msg)

            try:
                should_finish = self._process_iteration(tracer)
                if should_finish:
                    self.state.set_completed({"success": True})
                    if tracer:
                        tracer.update_agent_status(self.state.agent_id, "completed")
                    return self.state.final_result or {}

            except LLMRequestFailedError as e:
                result = self._handle_llm_error(e, tracer)
                if result is not None:
                    return result
                continue

            except (RuntimeError, ValueError, TypeError) as e:
                if not self._handle_iteration_error(e, tracer):
                    self.state.set_completed({"success": False, "error": str(e)})
                    if tracer:
                        tracer.update_agent_status(self.state.agent_id, "failed")
                    raise

    def _wait_for_input(self) -> None:
        if self._force_stop:
            return

        if self.state.has_waiting_timeout():
            self.state.resume_from_waiting()
            self.state.add_message("user", "Waiting timeout reached. Resuming execution.")
            tracer = get_global_tracer()
            if tracer:
                tracer.update_agent_status(self.state.agent_id, "running")
            return

        time.sleep(0.5)

    def _enter_waiting_state(
        self,
        tracer: Optional["Tracer"],
        task_completed: bool = False,
        error_occurred: bool = False,
        was_cancelled: bool = False,
    ) -> None:
        self.state.enter_waiting_state()

        if tracer:
            if task_completed:
                tracer.update_agent_status(self.state.agent_id, "completed")
            elif error_occurred:
                tracer.update_agent_status(self.state.agent_id, "error")
            elif was_cancelled:
                tracer.update_agent_status(self.state.agent_id, "stopped")
            else:
                tracer.update_agent_status(self.state.agent_id, "stopped")

        if task_completed:
            self.state.add_message(
                "assistant",
                "Task completed. I'm now waiting for follow-up instructions or new tasks.",
            )
        elif error_occurred:
            self.state.add_message(
                "assistant", "An error occurred. I'm now waiting for new instructions."
            )
        elif was_cancelled:
            self.state.add_message(
                "assistant", "Execution was cancelled. I'm now waiting for new instructions."
            )
        else:
            self.state.add_message(
                "assistant",
                "Execution paused. I'm now waiting for new instructions or any updates.",
            )

    def _initialize_sandbox_and_state(self, task: str) -> None:
        sandbox_mode = (Config.get("strix_sandbox_mode") or "false").lower() == "true"
        if not sandbox_mode and self.state.sandbox_id is None:
            from core.sandbox import get_runtime

            try:
                runtime = get_runtime()
                sandbox_info = runtime.create_sandbox(
                    self.state.agent_id, self.state.sandbox_token, self.local_sources
                )
                self.state.sandbox_id = sandbox_info["workspace_id"]
                self.state.sandbox_token = sandbox_info["auth_token"]
                self.state.sandbox_info = sandbox_info

                if "agent_id" in sandbox_info:
                    self.state.sandbox_info["agent_id"] = sandbox_info["agent_id"]
            except Exception as e:
                raise

        if not self.state.task:
            self.state.task = task

        self.state.add_message("user", task)

    def _process_iteration(self, tracer: Optional["Tracer"]) -> bool:
        self.llm.set_iteration(self.state.iteration)
        history = self.state.get_conversation_history()
        prev_count_raw = self.state.context.get("log_prev_message_count", 0)
        try:
            prev_count = int(prev_count_raw)
        except (TypeError, ValueError):
            prev_count = 0
        if prev_count < 0 or prev_count > len(history):
            prev_count = 0
        self.llm.set_log_delta_messages(list(history[prev_count:]))
        response = self.llm.generate(self.state.get_conversation_history())
        final_response = response
        if tracer and response.content:
            tracer.update_streaming_content(self.state.agent_id, response.content)

        if final_response is None:
            return False

        content_stripped = (final_response.content or "").strip()

        if not content_stripped:
            corrective_message = (
                "You MUST NOT respond with empty messages. "
                "If you currently have nothing to do or say, use an appropriate tool instead:\n"
                "- Use agents_graph_actions.wait_for_message to wait for messages "
                "from user or other agents\n"
                "- Use agents_graph_actions.agent_finish if you are a sub-agent "
                "and your task is complete\n"
                "- Use finish_actions.finish_scan if you are the root/main agent "
                "and the scan is complete"
            )
            self.state.add_message("user", corrective_message)
            return False

        self.state.context["log_prev_message_count"] = len(
            self.state.get_conversation_history()
        )
        thinking_blocks = getattr(final_response, "thinking_blocks", None)
        self.state.add_message("assistant", final_response.content, thinking_blocks=thinking_blocks)
        if tracer:
            tracer.clear_streaming_content(self.state.agent_id)
            tracer.log_chat_message(
                content=clean_content(final_response.content),
                role="assistant",
                agent_id=self.state.agent_id,
            )

        actions = (
            final_response.tool_invocations
            if hasattr(final_response, "tool_invocations") and final_response.tool_invocations
            else []
        )
        tool_entries: list[tuple[str, Any]] = []
        for action in actions:
            if isinstance(action, dict):
                name = action.get("toolName") or action.get("tool_name")
                args = action.get("args")
            else:
                name = getattr(action, "toolName", None) or getattr(action, "tool_name", None)
                args = getattr(action, "args", None)
            if name:
                tool_entries.append((str(name), args))
        if tool_entries:
            lines = ["事件=tool_calls 说明=大模型返回工具调用", ""]
            for name, args in tool_entries:
                lines.append("-" * 48)
                lines.append("")
                lines.append(f"《{name}》")
                if isinstance(args, dict):
                    lines.append("  args:")
                    for key, value in args.items():
                        lines.append(f"    {key}: {value}")
                else:
                    lines.append(f"  args: {args}")
                lines.append("")
                lines.append("-" * 48)
                lines.append("")
            logger.info("\n".join(lines))
            logger.debug(
                "事件=tool_calls_detail 说明=工具调用详情 字段=tool_calls=%s",
                final_response.tool_invocations,
            )
        else:
            logger.info("事件=tool_calls 说明=本轮无工具调用")
        if actions:
            should_finish = self._execute_actions(actions, tracer)
            self._log_new_message_summary()
            return should_finish

        self._log_new_message_summary()
        return False

    def _log_new_message_summary(self) -> None:
        messages = self.state.get_conversation_history()
        prev_count_raw = self.state.context.get("log_prev_message_count", 0)
        try:
            prev_count = int(prev_count_raw)
        except (TypeError, ValueError):
            prev_count = 0
        if prev_count < 0:
            prev_count = 0
        if prev_count > len(messages):
            prev_count = len(messages)

        new_messages = messages[prev_count:]
        model_name = self.llm_config.model_name
        lines = ["事件=conversation_append 说明=本轮新增消息摘要", "    messages:"]
        total_chars = 0
        total_tokens = 0
        for msg in new_messages:
            role = msg.get("role", "unknown")
            text = _extract_message_text(msg)
            chars = len(text)
            tokens = _get_message_tokens(msg, model_name)
            total_chars += chars
            total_tokens += tokens
            lines.append(f"      - role: {role}, chars: {chars}, tokens: {tokens}")
        lines.append(f"    total_chars: {total_chars}")
        lines.append(f"    total_tokens: {total_tokens}")
        logger.info("\n".join(lines))

    def _execute_actions(self, actions: list[Any], tracer: Optional["Tracer"]) -> bool:
        """Execute actions and return True if agent should finish."""
        for action in actions:
            self.state.add_action(action)

        conversation_history = self.state.get_conversation_history()

        should_agent_finish = process_tool_invocations(
            actions, conversation_history, self.state
        )

        self.state.messages = conversation_history

        if should_agent_finish:
            self.state.set_completed({"success": True})
            if tracer:
                tracer.update_agent_status(self.state.agent_id, "completed")
            return True

        return False

    def _handle_sandbox_error(
        self,
        error: SandboxInitializationError,
        tracer: Optional["Tracer"],
    ) -> dict[str, Any]:
        error_msg = str(error.message)
        error_details = error.details
        self.state.add_error(error_msg)
        self.state.set_completed({"success": False, "error": error_msg})
        if tracer:
            tracer.update_agent_status(self.state.agent_id, "failed", error_msg)
            if error_details:
                exec_id = tracer.log_tool_execution_start(
                    self.state.agent_id,
                    "sandbox_error_details",
                    {"error": error_msg, "details": error_details},
                )
                tracer.update_tool_execution(exec_id, "failed", {"details": error_details})
        return {"success": False, "error": error_msg, "details": error_details}

    def _handle_llm_error(
        self,
        error: LLMRequestFailedError,
        tracer: Optional["Tracer"],
    ) -> dict[str, Any] | None:
        error_msg = str(error)
        error_details = getattr(error, "details", None)
        self.state.add_error(error_msg)
        self.state.set_completed({"success": False, "error": error_msg})
        if tracer:
            tracer.update_agent_status(self.state.agent_id, "failed", error_msg)
            if error_details:
                exec_id = tracer.log_tool_execution_start(
                    self.state.agent_id,
                    "llm_error_details",
                    {"error": error_msg, "details": error_details},
                )
                tracer.update_tool_execution(exec_id, "failed", {"details": error_details})
        return {"success": False, "error": error_msg}

    def _handle_iteration_error(
        self,
        error: RuntimeError | ValueError | TypeError,
        tracer: Optional["Tracer"],
    ) -> bool:
        error_msg = f"Error in iteration {self.state.iteration}: {error!s}"
        logger.exception(
            "事件=iteration_error 说明=迭代异常 字段=iteration=%d,error=%s",
            self.state.iteration,
            error,
        )
        self.state.add_error(error_msg)
        if tracer:
            tracer.update_agent_status(self.state.agent_id, "error")
        return True

    def cancel_current_execution(self) -> None:
        self._force_stop = True
        self._current_task = None
