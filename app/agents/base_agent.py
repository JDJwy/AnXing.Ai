import asyncio
import contextlib
import logging
import time
from typing import TYPE_CHECKING, Any, Optional


if TYPE_CHECKING:
    from core.ops_signal.scan_journal import Tracer

from app.config import Config
from core.ai_gateway import LLM, LLMConfig, LLMRequestFailedError
from core.ai_gateway.memory_compressor import _extract_message_text, _get_message_tokens
from core.ai_gateway.utils import clean_content
from core.foundation.logging_context import (
    agent_logging_context,
    set_agent_logging_iteration,
    set_global_logging_iteration,
)
from core.sandbox import SandboxInitializationError
from core.capability_hub import process_tool_invocations

from .iteration_budget import SharedIterationBudget, SharedIterationCounter
from .state import AgentState
from .thinking_stream import create_agent_thinking_stream


logger = logging.getLogger(__name__)


def _normalize_skill_names(skills: Any) -> list[str]:
    if not isinstance(skills, list):
        return []
    normalized: list[str] = []
    seen: set[str] = set()
    for value in skills:
        skill_name = str(value).strip()
        if not skill_name or skill_name in seen:
            continue
        normalized.append(skill_name)
        seen.add(skill_name)
    return normalized


class AgentMeta(type):
    agent_name: str

    def __new__(cls, name: str, bases: tuple[type, ...], attrs: dict[str, Any]) -> type:
        new_cls = super().__new__(cls, name, bases, attrs)

        if name == "BaseAgent":
            return new_cls

        new_cls.agent_name = name

        return new_cls


class BaseAgent(metaclass=AgentMeta):
    max_iterations = 200
    agent_name: str = ""
    default_llm_config: LLMConfig | None = None

    def __init__(self, config: dict[str, Any]):
        self.config = config

        self.local_sources = config.get("local_sources", [])
        self.non_interactive = config.get("non_interactive", False)

        if "max_iterations" in config:
            self.max_iterations = config["max_iterations"]

        self.llm_config_name = config.get("llm_config_name", "default")
        self.llm_config = config.get("llm_config", self.default_llm_config)
        if self.llm_config is None:
            raise ValueError("llm_config is required but not provided")
        state_from_config = config.get("state")
        if state_from_config is not None:
            self.state = state_from_config
        else:
            self.state = AgentState(
                agent_name="Root Agent",
                max_iterations=self.max_iterations,
            )

        shared_budget = config.get("shared_iteration_budget")
        if isinstance(shared_budget, SharedIterationBudget):
            self.shared_iteration_budget = shared_budget
        else:
            self.shared_iteration_budget = SharedIterationBudget(limit=int(self.state.max_iterations))
        self.max_iterations = self.shared_iteration_budget.limit
        self.state.max_iterations = self.shared_iteration_budget.limit
        shared_counter = config.get("shared_iteration_counter")
        if isinstance(shared_counter, SharedIterationCounter):
            self.shared_iteration_counter = shared_counter
        else:
            self.shared_iteration_counter = SharedIterationCounter()

        self.llm = LLM(self.llm_config, agent_name=self.state.agent_name)

        with contextlib.suppress(Exception):
            self.llm.set_agent_identity(self.state.agent_name, self.state.agent_id)
        self._current_task: asyncio.Task[Any] | None = None
        self._force_stop = False

        from core.ops_signal.scan_journal import get_global_tracer

        tracer = get_global_tracer()
        self._thinking_stream = create_agent_thinking_stream(
            agent_id=self.state.agent_id,
            parent_id=self.state.parent_id,
            tracer=tracer,
        )
        if self.state.parent_id is None:
            pass

        if tracer:
            initial_skills = _normalize_skill_names(getattr(self.llm_config, "skills", None))
            tracer.log_agent_creation(
                agent_id=self.state.agent_id,
                name=self.state.agent_name,
                task=self.state.task,
                parent_id=self.state.parent_id,
                skills=initial_skills,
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

        self._add_to_agents_graph()

    def _add_to_agents_graph(self) -> None:
        from core.capability_hub.collab.agent_graph import graph_actions as agents_graph_actions

        node = {
            "id": self.state.agent_id,
            "name": self.state.agent_name,
            "task": self.state.task,
            "status": "running",
            "parent_id": self.state.parent_id,
            "created_at": self.state.start_time,
            "finished_at": None,
            "result": None,
            "llm_config": self.llm_config_name,
            "agent_type": self.__class__.__name__,
            "state": self.state.model_dump(),
        }
        agents_graph_actions._agent_graph["nodes"][self.state.agent_id] = node

        agents_graph_actions._agent_instances[self.state.agent_id] = self
        agents_graph_actions._agent_states[self.state.agent_id] = self.state

        logger.info(
            "事件=agent_graph_register 说明=代理注册到图结构 字段=agent_id=%s,parent_id=%s,name=%s,agent_type=%s",
            self.state.agent_id,
            self.state.parent_id,
            self.state.agent_name,
            self.__class__.__name__,
        )

        if self.state.parent_id:
            agents_graph_actions._agent_graph["edges"].append(
                {"from": self.state.parent_id, "to": self.state.agent_id, "type": "delegation"}
            )
            logger.info(
                "事件=agent_graph_edge 说明=建立父子调度关系 字段=from=%s,to=%s,type=delegation",
                self.state.parent_id,
                self.state.agent_id,
            )

        if self.state.agent_id not in agents_graph_actions._agent_messages:
            agents_graph_actions._agent_messages[self.state.agent_id] = []

        if self.state.parent_id is None and agents_graph_actions._root_agent_id is None:
            agents_graph_actions._root_agent_id = self.state.agent_id

    def _consume_agent_iteration_budget(self, tracer: Optional["Tracer"]) -> bool:
        # 如果本轮是工具重试（不消耗新的迭代预算），直接返回 True
        if self.state.context.get("retry_in_progress"):
            self.state.context["retry_in_progress"] = False
            return True

        snapshot = self.shared_iteration_budget.consume()
        if snapshot.granted:
            counter_snapshot = self.shared_iteration_counter.consume()
            self.state.update_context("global_iteration", counter_snapshot.value)
            set_global_logging_iteration(counter_snapshot.value)
            self.state.update_context("global_iteration_remaining", snapshot.remaining)
            self.state.update_context("agent_iteration_remaining", snapshot.remaining)
            return True

        logger.info(
            "事件=agent_iteration_budget_exhausted 说明=当前agent迭代预算耗尽 字段=agent_id=%s,agent_name=%s,limit=%s",
            self.state.agent_id,
            self.state.agent_name,
            snapshot.limit,
        )
        if not self.state.completed:
            self.state.set_completed(
                self.state.final_result
                or {
                    "success": True,
                    "message": "已达到当前agent最大迭代次数，任务正常结束。",
                    "max_iterations": snapshot.limit,
                }
            )
        if tracer:
            tracer.update_agent_status(self.state.agent_id, "completed")
        return False

    async def agent_loop(self, task: str) -> dict[str, Any]:
        """在 Agent 日志上下文中运行，确保并发子 Agent 可被准确关联。"""
        with agent_logging_context(
            agent_id=self.state.agent_id,
            agent_name=self.state.agent_name,
            parent_agent_id=self.state.parent_id,
        ):
            return await self._agent_loop(task)

    async def _agent_loop(self, task: str) -> dict[str, Any]:  # noqa: PLR0912, PLR0915
        from core.ops_signal.scan_journal import get_global_tracer

        tracer = get_global_tracer()

        try:
            await self._initialize_sandbox_and_state(task)
        except SandboxInitializationError as e:
            return self._handle_sandbox_error(e, tracer)

        while True:
            if self._force_stop:
                self._force_stop = False
                await self._enter_waiting_state(tracer, was_cancelled=True)
                continue

            self._check_agent_messages(self.state)

            if self.state.is_waiting_for_input():
                await self._wait_for_input()
                continue

            if self.state.should_stop():
                if self.non_interactive:
                    return self.state.final_result or {}
                await self._enter_waiting_state(tracer)
                continue

            if self.state.llm_failed:
                await self._wait_for_input()
                continue

            if not self._consume_agent_iteration_budget(tracer):
                if self.non_interactive:
                    return self.state.final_result or {}
                await self._enter_waiting_state(tracer, task_completed=True)
                continue

            self.state.increment_iteration()
            set_agent_logging_iteration(self.state.iteration)
            self._log_iteration_start()

            if (
                self.state.is_approaching_max_iterations()
                and not self.state.max_iterations_warning_sent
            ):
                self.state.max_iterations_warning_sent = True
                remaining = self.state.max_iterations - self.state.iteration
                warning_msg = (
                    f"紧急：你正在接近最大迭代次数限制。"
                    f"当前：{self.state.iteration}/{self.state.max_iterations} "
                    f"（剩余 {remaining} 次迭代）。"
                    f"请优先完成你的必要任务，并尽快调用相应的结束工具"
                    f"（根代理使用 finish_scan，子代理使用 agent_finish）。"
                )
                self.state.add_message("user", warning_msg)

            if self.state.iteration == self.state.max_iterations - 3:
                final_warning_msg = (
                    "紧急：你只剩下 3 次迭代！"
                    "你的下一条消息必须是调用相应的结束工具："
                    "如果你是根代理请使用 finish_scan，如果你是子代理请使用 agent_finish。"
                    "除了立即结束你的工作外，不应采取其他任何行动。"
                )
                self.state.add_message("user", final_warning_msg)

            try:
                iteration_task = asyncio.create_task(self._process_iteration(tracer))
                self._current_task = iteration_task
                wait_start = time.time()
                heartbeat_s = 20
                while not iteration_task.done():
                    try:
                        await asyncio.wait_for(asyncio.shield(iteration_task), timeout=heartbeat_s)
                    except TimeoutError:
                        elapsed = int(time.time() - wait_start)
                        logger.info(
                            "事件=agent_iteration_wait 说明=等待本轮执行结果 字段=iteration=%s,elapsed_s=%s",
                            self.state.iteration,
                            elapsed,
                        )
                should_finish = await iteration_task
                self._current_task = None

                if should_finish:
                    if self.non_interactive:
                        self.state.set_completed({"success": True})
                        if tracer:
                            tracer.update_agent_status(self.state.agent_id, "completed")
                        return self.state.final_result or {}
                    await self._enter_waiting_state(tracer, task_completed=True)
                    continue

                # 检测 _process_iteration 是否通过迭代内部完成了工具重试
                try:
                    tool_retry_count = int(self.state.context.get("tool_retry_count", 0))
                except (TypeError, ValueError):
                    tool_retry_count = 0
                if tool_retry_count > 0:
                    # 已通过 _process_iteration 内部的 retry 分支处理，消耗的迭代预算已经退还
                    self.state.context["tool_retry_count"] = 0

            except asyncio.CancelledError:
                self._current_task = None
                if tracer:
                    partial_content = tracer.finalize_streaming_as_interrupted(self.state.agent_id)
                    if partial_content and partial_content.strip():
                        self.state.add_message(
                            "assistant", f"{partial_content}\n\n[ABORTED BY USER]"
                        )
                if self.non_interactive:
                    raise
                await self._enter_waiting_state(tracer, error_occurred=False, was_cancelled=True)
                continue

            except LLMRequestFailedError as e:
                result = self._handle_llm_error(e, tracer)
                if result is not None:
                    return result
                continue

            except (RuntimeError, ValueError, TypeError) as e:
                if not await self._handle_iteration_error(e, tracer):
                    if self.non_interactive:
                        self.state.set_completed({"success": False, "error": str(e)})
                        if tracer:
                            tracer.update_agent_status(self.state.agent_id, "failed")
                        raise
                    await self._enter_waiting_state(tracer, error_occurred=True)
                    continue

    def _try_fast_finish_waiting_when_budget_exhausted(self) -> bool:
        if not self.non_interactive:
            return False
        if self.state.parent_id is not None:
            return False

        snapshot = self.shared_iteration_budget.snapshot()
        if snapshot.granted:
            return False

        self.state.resume_from_waiting()
        if not self.state.completed:
            self.state.set_completed(
                self.state.final_result
                or {
                    "success": True,
                    "message": "已达到当前agent最大迭代次数，任务正常结束。",
                    "max_iterations": snapshot.limit,
                }
            )

        logger.info(
            "事件=agent_waiting_budget_exhausted 说明=等待态检测到当前agent迭代预算耗尽，触发快速收口 字段=agent_id=%s,agent_name=%s,limit=%s",
            self.state.agent_id,
            self.state.agent_name,
            snapshot.limit,
        )
        return True

    def _log_iteration_start(self) -> None:
        global_iteration_raw = self.state.context.get("global_iteration", 0)
        try:
            global_iteration = int(global_iteration_raw)
        except (TypeError, ValueError):
            global_iteration = 0
        if self.state.parent_id is None:
            logger.info(
                "",
                extra={
                    "log_block_title": "Agent 新一轮迭代",
                    "log_block_sections": [
                        (
                            "运行状态",
                            f"Agent: 主 Agent\n当前轮次: {self.state.iteration}\n累计总轮次: {global_iteration}",
                        ),
                    ],
                },
            )
        else:
            logger.info(
                "",
                extra={
                    "log_block_title": "Agent 新一轮迭代",
                    "log_block_sections": [
                        (
                            "运行状态",
                            f"Agent: {self.state.agent_name}\n当前轮次: {self.state.iteration}\n累计总轮次: {global_iteration}",
                        ),
                    ],
                },
            )

    def _emit_thinking_replace(self, *, phase: str, text: str, next_tools: list[str] | None = None) -> None:
        thinking_stream = getattr(self, "_thinking_stream", None)
        if thinking_stream is None:
            return
        thinking_stream.emit_replace(phase=phase, text=text, next_tools=next_tools)

    def _emit_thinking_clear(self) -> None:
        thinking_stream = getattr(self, "_thinking_stream", None)
        if thinking_stream is None:
            return
        thinking_stream.emit_clear()

    async def _wait_for_input(self) -> None:
        if self._force_stop:
            return

        if self._try_fast_finish_waiting_when_budget_exhausted():
            return

        if self.state.has_waiting_timeout():
            self.state.resume_from_waiting()
            self.state.add_message("user", "Waiting timeout reached. Resuming execution.")

            from core.ops_signal.scan_journal import get_global_tracer

            tracer = get_global_tracer()
            if tracer:
                tracer.update_agent_status(self.state.agent_id, "running")

            try:
                from core.capability_hub.collab.agent_graph.graph_actions import _agent_graph

                if self.state.agent_id in _agent_graph["nodes"]:
                    _agent_graph["nodes"][self.state.agent_id]["status"] = "running"
            except (ImportError, KeyError):
                pass

            return

        await asyncio.sleep(0.5)

    async def _enter_waiting_state(
        self,
        tracer: Optional["Tracer"],
        task_completed: bool = False,
        error_occurred: bool = False,
        was_cancelled: bool = False,
    ) -> None:
        self._emit_thinking_clear()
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

    async def _initialize_sandbox_and_state(self, task: str) -> None:
        import os

        sandbox_mode = os.getenv("SPECTER_SANDBOX_MODE", "false").lower() == "true"
        if not sandbox_mode and self.state.sandbox_id is None:
            from core.sandbox import get_runtime

            try:
                runtime = get_runtime()
                sandbox_info = await runtime.create_sandbox(
                    self.state.agent_id, self.state.sandbox_token, self.local_sources
                )
                self.state.sandbox_id = sandbox_info["workspace_id"]
                self.state.sandbox_token = sandbox_info["auth_token"]
                self.state.sandbox_info = sandbox_info

                if "agent_id" in sandbox_info:
                    self.state.sandbox_info["agent_id"] = sandbox_info["agent_id"]

                caido_port = sandbox_info.get("caido_port")
                if caido_port:
                    from core.ops_signal.scan_journal import get_global_tracer

                    tracer = get_global_tracer()
                    if tracer:
                        tracer.caido_url = f"localhost:{caido_port}"
            except Exception as e:
                from core.ops_signal import posthog

                posthog.error("sandbox_init_error", str(e))
                raise

        if not self.state.task:
            self.state.task = task

        self.state.add_message("user", task)

    async def _process_iteration(self, tracer: Optional["Tracer"]) -> bool:
        self.llm.set_iteration(self.state.iteration)
        self._emit_thinking_replace(
            phase="analyze",
            text="正在分析当前上下文并确认下一步动作。",
        )
        history = self.state.get_conversation_history()
        prev_count_raw = self.state.context.get("log_prev_message_count", 0)
        try:
            prev_count = int(prev_count_raw)
        except (TypeError, ValueError):
            prev_count = 0
        if prev_count < 0 or prev_count > len(history):
            prev_count = 0
        self.llm.set_log_delta_messages(list(history[prev_count:]))

        # 工具重试最大次数
        try:
            max_tool_retry = int(Config.get("specter_tool_retry_max") or "3")
        except (TypeError, ValueError):
            max_tool_retry = 3
        if max_tool_retry < 1:
            max_tool_retry = 1

        # 清空错误签名缓存，准备新一轮迭代
        self.state.clear_error_signatures()

        # 本轮工具重试计数器（从 context 中读取）
        try:
            retry_count = int(self.state.context.get("tool_retry_count", 0))
        except (TypeError, ValueError):
            retry_count = 0

        final_response = self.llm.generate(history)
        if tracer and final_response.content:
            tracer.update_streaming_content(self.state.agent_id, final_response.content)

        if final_response is None:
            return False

        actions = (
            final_response.tool_invocations
            if hasattr(final_response, "tool_invocations") and final_response.tool_invocations
            else []
        )

        content_stripped = (final_response.content or "").strip()
        try:
            empty_limit = int(Config.get("specter_empty_response_no_action_limit") or "3")
        except (TypeError, ValueError):
            empty_limit = 3
        if empty_limit < 1:
            empty_limit = 1
        if not content_stripped and not actions:
            empty_count = int(self.state.context.get("empty_no_action_count", 0)) + 1
            self.state.context["empty_no_action_count"] = empty_count
            logger.warning(
                "事件=agent_empty_response 说明=模型响应为空且无工具调用 字段=agent_id=%s,iteration=%s,has_content=%s,parsed_tool_calls=%s,empty_no_action_count=%s,threshold=%s,model=%s",
                self.state.agent_id,
                self.state.iteration,
                False,
                0,
                empty_count,
                empty_limit,
                self.llm_config.model_name,
            )
            if empty_count >= empty_limit:
                fail_message = (
                    "模型连续返回空响应且无工具调用，"
                    "为避免空转消耗迭代预算，扫描已停止。"
                )
                self.state.add_error(fail_message)
                if self.non_interactive:
                    self.state.set_completed({"success": False, "error": fail_message})
                return False
            corrective_message = (
                "You MUST NOT respond with empty messages. "
                "If you currently have nothing to do or say, use an appropriate tool instead:\n"
                "- Use wait_for_message to wait for messages "
                "from user or other agents\n"
                "- Use agent_finish if you are a sub-agent "
                "and your task is complete\n"
                "- Use finish_scan if you are the root/main agent "
                "and the scan is complete"
            )
            self.state.add_message("user", corrective_message)
            return False
        self.state.context["empty_no_action_count"] = 0

        self.state.context["log_prev_message_count"] = len(
            self.state.get_conversation_history()
        )
        thinking_blocks = getattr(final_response, "thinking_blocks", None)
        reasoning_content = getattr(final_response, "reasoning_content", None)
        if content_stripped:
            self.state.add_message(
                "assistant",
                final_response.content,
                thinking_blocks=thinking_blocks,
                reasoning_content=reasoning_content,
            )
        if tracer:
            tracer.clear_streaming_content(self.state.agent_id)
            if content_stripped:
                tracer.log_chat_message(
                    content=clean_content(final_response.content),
                    role="assistant",
                    agent_id=self.state.agent_id,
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
            tool_names = [name for name, _ in tool_entries]
            self._emit_thinking_replace(
                phase="decide",
                text=f"准备调用工具：{', '.join(tool_names[:3])}",
                next_tools=tool_names,
            )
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
            logger.info(
                "事件=tool_calls 说明=本轮无工具调用 字段=model=%s,has_content=%s",
                self.llm_config.model_name,
                bool(content_stripped),
            )
        if actions:
            should_finish, retry_pending = await self._execute_actions(actions, tracer)
            self._log_new_message_summary()

            # 工具重试循环：当 _execute_actions 返回 retry_pending=True 时，
            # 在同一轮迭代中重新调用 LLM，重试次数不超过 max_tool_retry
            if retry_pending:
                retry_count += 1
                self.state.context["tool_retry_count"] = retry_count
                if retry_count > max_tool_retry:
                    logger.warning(
                        "事件=tool_retry_exhausted 说明=工具调用重试次数耗尽 字段=agent_id=%s,retry_count=%s,max_retry=%s",
                        self.state.agent_id,
                        retry_count,
                        max_tool_retry,
                    )
                    self.state.add_error(f"工具调用重试 {max_tool_retry} 次后仍失败，终止本轮迭代。")
                    return False

                # 退还本轮迭代预算（不消耗迭代次数）
                self.state.context["retry_in_progress"] = True

                logger.info(
                    "事件=tool_retry 说明=工具调用参数错误，第 %d/%d 次重试 字段=agent_id=%s",
                    retry_count,
                    max_tool_retry,
                    self.state.agent_id,
                )

                # 重新调用 LLM 生成（已有纠正消息在 history 中）
                history2 = self.state.get_conversation_history()
                self.llm.set_log_delta_messages(list(history2[prev_count:]))
                final_response2 = self.llm.generate(history2)

                if final_response2 is None:
                    return False

                actions2 = (
                    final_response2.tool_invocations
                    if hasattr(final_response2, "tool_invocations") and final_response2.tool_invocations
                    else []
                )
                content_stripped2 = (final_response2.content or "").strip()

                if content_stripped2:
                    self.state.add_message(
                        "assistant",
                        final_response2.content,
                        thinking_blocks=getattr(final_response2, "thinking_blocks", None),
                        reasoning_content=getattr(final_response2, "reasoning_content", None),
                    )
                if tracer and content_stripped2:
                    tracer.update_streaming_content(self.state.agent_id, final_response2.content)

                if not actions2:
                    logger.warning(
                        "事件=tool_retry_no_action 说明=重试后模型未返回工具调用 字段=agent_id=%s,retry_count=%s",
                        self.state.agent_id,
                        retry_count,
                    )
                    # 没有工具调用就再试一次
                    return False

                # 执行重试后的工具调用
                should_finish2, _ = await self._execute_actions(actions2, tracer)
                self._log_new_message_summary()

                # 如果是 finish 类工具成功，直接返回
                if should_finish2:
                    return True

                return False

            return should_finish

        if content_stripped:
            self._emit_thinking_replace(
                phase="verify",
                text="正在整理当前结论并生成回复。",
            )
        self._emit_thinking_clear()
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
        logger.debug("\n".join(lines))

    async def _execute_actions(self, actions: list[Any], tracer: Optional["Tracer"]) -> tuple[bool, bool]:
        """Execute actions and return (should_finish, retry_pending)."""
        self._emit_thinking_clear()
        for action in actions:
            self.state.add_action(action)

        conversation_history = self.state.get_conversation_history()
        old_len = len(conversation_history)

        tool_task = asyncio.create_task(
            process_tool_invocations(actions, conversation_history, self.state)
        )
        self._current_task = tool_task

        try:
            wait_start = time.time()
            heartbeat_s = 20
            while not tool_task.done():
                try:
                    await asyncio.wait_for(asyncio.shield(tool_task), timeout=heartbeat_s)
                except TimeoutError:
                    elapsed = int(time.time() - wait_start)
                    logger.info(
                        "事件=tool_wait 说明=等待工具执行完成 字段=iteration=%s,elapsed_s=%s",
                        self.state.iteration,
                        elapsed,
                    )
            should_agent_finish, retry_pending = await tool_task
            self._current_task = None
        except asyncio.CancelledError:
            self._current_task = None
            self.state.add_error("Tool execution cancelled by user")
            raise

        self.state.messages = conversation_history
        new_items = self.state.messages[old_len:]
        if new_items:
            logger.debug("事件=conversation_append 说明=本轮新增消息摘要")
            for msg in new_items:
                content_text = msg.get("content", "")
                if isinstance(content_text, list):
                    content_text = str(content_text)
                if content_text is None:
                    content_text = ""
                logger.debug(
                    "    messages:\n      - role: %s, chars: %s",
                    msg.get("role", "unknown"),
                    len(str(content_text)),
                )

        if retry_pending:
            self._emit_thinking_replace(
                phase="analyze",
                text="工具参数有误，正在重新生成调用。",
            )
            return False, True

        if should_agent_finish:
            self._emit_thinking_clear()
            self.state.set_completed({"success": True})
            if tracer:
                tracer.update_agent_status(self.state.agent_id, "completed")
            if self.non_interactive and self.state.parent_id is None:
                return True, False
            return True, False

        self._emit_thinking_replace(
            phase="verify",
            text="正在核对工具结果并准备下一步决策。",
        )
        return False, False

    def _check_agent_messages(self, state: AgentState) -> None:  # noqa: PLR0912
        try:
            from core.capability_hub.collab.agent_graph.graph_actions import _agent_graph, _agent_messages

            agent_id = state.agent_id
            if not agent_id or agent_id not in _agent_messages:
                return

            messages = _agent_messages[agent_id]
            if messages:
                has_new_messages = False
                for message in messages:
                    if not message.get("read", False):
                        sender_id = message.get("from")

                        if state.is_waiting_for_input():
                            if state.llm_failed:
                                if sender_id == "user":
                                    state.resume_from_waiting()
                                    has_new_messages = True

                                    from core.ops_signal.scan_journal import get_global_tracer

                                    tracer = get_global_tracer()
                                    if tracer:
                                        tracer.update_agent_status(state.agent_id, "running")
                            else:
                                state.resume_from_waiting()
                                has_new_messages = True

                                from core.ops_signal.scan_journal import get_global_tracer

                                tracer = get_global_tracer()
                                if tracer:
                                    tracer.update_agent_status(state.agent_id, "running")

                        if sender_id == "user":
                            sender_name = "User"
                            state.add_message("user", message.get("content", ""))
                        else:
                            if sender_id and sender_id in _agent_graph.get("nodes", {}):
                                sender_name = _agent_graph["nodes"][sender_id]["name"]

                            message_content = f"""<inter_agent_message>
    <delivery_notice>
        <important>你收到了来自其他代理的消息。你应该根据其内容
        确认并适当回应。但是，不要在你的回复中重复整个消息结构。
        只需处理内容并按需自然回应。</important>
    </delivery_notice>
    <sender>
        <agent_name>{sender_name}</agent_name>
        <agent_id>{sender_id}</agent_id>
    </sender>
    <message_metadata>
        <type>{message.get("message_type", "information")}</type>
        <priority>{message.get("priority", "normal")}</priority>
        <timestamp>{message.get("timestamp", "")}</timestamp>
    </message_metadata>
    <content>
{message.get("content", "")}
    </content>
    <delivery_info>
        <note>此消息在你的任务执行期间送达。请确认并按需回应。</note>
    </delivery_info>
</inter_agent_message>"""
                            state.add_message("user", message_content.strip())

                        message["read"] = True

                if has_new_messages and not state.is_waiting_for_input():
                    from core.ops_signal.scan_journal import get_global_tracer

                    tracer = get_global_tracer()
                    if tracer:
                        tracer.update_agent_status(agent_id, "running")

        except (AttributeError, KeyError, TypeError) as e:
            import logging

            logger = logging.getLogger(__name__)
            logger.warning(f"Error checking agent messages: {e}")
            return

    def _handle_sandbox_error(
        self,
        error: SandboxInitializationError,
        tracer: Optional["Tracer"],
    ) -> dict[str, Any]:
        error_msg = str(error.message)
        error_details = error.details
        self.state.add_error(error_msg)

        if self.non_interactive:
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

        self.state.enter_waiting_state()
        if tracer:
            tracer.update_agent_status(self.state.agent_id, "sandbox_failed", error_msg)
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

        if self.non_interactive:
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

        self.state.enter_waiting_state(llm_failed=True)
        if tracer:
            tracer.update_agent_status(self.state.agent_id, "llm_failed", error_msg)
            if error_details:
                exec_id = tracer.log_tool_execution_start(
                    self.state.agent_id,
                    "llm_error_details",
                    {"error": error_msg, "details": error_details},
                )
                tracer.update_tool_execution(exec_id, "failed", {"details": error_details})

        return None

    async def _handle_iteration_error(
        self,
        error: RuntimeError | ValueError | TypeError | asyncio.CancelledError,
        tracer: Optional["Tracer"],
    ) -> bool:
        error_msg = f"Error in iteration {self.state.iteration}: {error!s}"
        logger.exception(error_msg)
        self.state.add_error(error_msg)
        if tracer:
            tracer.update_agent_status(self.state.agent_id, "error")
        return True

    def cancel_current_execution(self) -> None:
        self._force_stop = True
        if self._current_task and not self._current_task.done():
            try:
                loop = self._current_task.get_loop()
                loop.call_soon_threadsafe(self._current_task.cancel)
            except RuntimeError:
                self._current_task.cancel()
        self._current_task = None
