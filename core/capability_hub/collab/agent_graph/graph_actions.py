import contextvars
import threading
from datetime import datetime, timezone

UTC = timezone.utc
from typing import Any, Literal

from core.capability_hub.capability_registry import register_tool


_agent_graph: dict[str, Any] = {
    "nodes": {},
    "edges": [],
}

_root_agent_id: str | None = None

_agent_messages: dict[str, list[dict[str, Any]]] = {}

_running_agents: dict[str, threading.Thread] = {}

_agent_instances: dict[str, Any] = {}

_agent_states: dict[str, Any] = {}


_SUBAGENT_LANGUAGE_PREFERENCE = (
    "所有自然语言输出、向父代理的报告、代理间消息和工具参数描述请优先使用简体中文。"
    "代码、命令、文件路径、标识符、载荷、CVE/CWE 编号、协议令牌和引证内容保持原始语言。"
)


def _build_agent_delegation_xml(state: Any, parent_name: str, context_status: str) -> str:
    return f"""<agent_delegation>
    <identity>
        ⚠️ 你不是你的父代理。你是一个全新的、独立的子代理（不是根代理）。

        你的信息: {state.agent_name} ({state.agent_id})
        父代理信息: {parent_name} ({state.parent_id})
    </identity>

    <your_task>{state.task}</your_task>

    <language_preference>
        - {_SUBAGENT_LANGUAGE_PREFERENCE}
    </language_preference>

    <instructions>
        - 你有 {context_status}
        - 继承的上下文仅用于背景理解 —— 不要继续父代理的工作
        - 保持严格的自我身份：永远不要以父代理的身份或代表父代理说话
        - 不要将你的对话与父代理的对话合并
        - 不要将父代理的行为或消息声称是你自己的
        - 仅专注于上面委托给你的任务
        - 使用你自己的方法独立工作
        - 完成后使用 agent_finish 向父代理报告
        - 你是针对此特定任务的专业代理
        - 你与其他代理共享同一个容器，但拥有自己的工具服务器实例
        - 所有代理共享 /workspace 目录和代理历史记录以便更好地协作
        - 你可以看到其他代理创建的文件以及之前工作的代理流量
        - 在之前工作的基础上继续，但专注于你被委托的具体任务
    </instructions>
</agent_delegation>"""


def _run_agent_in_thread(
    agent: Any, state: Any, inherited_messages: list[dict[str, Any]]
) -> dict[str, Any]:
    try:
        if inherited_messages:
            state.add_message("user", "<从父代理继承的上下文>")
            for msg in inherited_messages:
                state.add_message(
                    msg["role"],
                    msg["content"],
                    thinking_blocks=msg.get("thinking_blocks"),
                    reasoning_content=msg.get("reasoning_content"),
                )
            state.add_message("user", "</从父代理继承的上下文>")

        parent_info = _agent_graph["nodes"].get(state.parent_id, {})
        parent_name = parent_info.get("name", "未知父代理")

        context_status = (
            "从父代理继承的对话上下文，用于背景理解"
            if inherited_messages
            else "以全新的上下文启动"
        )

        task_xml = _build_agent_delegation_xml(state, parent_name, context_status)

        state.add_message("user", task_xml)

        _agent_states[state.agent_id] = state

        _agent_graph["nodes"][state.agent_id]["state"] = state.model_dump()

        import asyncio

        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            result = loop.run_until_complete(agent.agent_loop(state.task))
        finally:
            loop.close()

    except Exception as e:
        _agent_graph["nodes"][state.agent_id]["status"] = "error"
        _agent_graph["nodes"][state.agent_id]["finished_at"] = datetime.now(UTC).isoformat()
        _agent_graph["nodes"][state.agent_id]["result"] = {"error": str(e)}
        _running_agents.pop(state.agent_id, None)
        _agent_instances.pop(state.agent_id, None)
        raise
    else:
        if state.stop_requested:
            _agent_graph["nodes"][state.agent_id]["status"] = "stopped"
        else:
            _agent_graph["nodes"][state.agent_id]["status"] = "completed"
        _agent_graph["nodes"][state.agent_id]["finished_at"] = datetime.now(UTC).isoformat()
        _agent_graph["nodes"][state.agent_id]["result"] = result
        _running_agents.pop(state.agent_id, None)
        _agent_instances.pop(state.agent_id, None)

        return {"result": result}


@register_tool(sandbox_execution=False)
def view_agent_graph(agent_state: Any) -> dict[str, Any]:
    try:
        structure_lines = ["=== 代理图谱结构 ==="]

        def _build_tree(agent_id: str, depth: int = 0) -> None:
            node = _agent_graph["nodes"][agent_id]
            indent = "  " * depth

            you_indicator = " ← 这是你" if agent_id == agent_state.agent_id else ""

            structure_lines.append(f"{indent}* {node['name']} ({agent_id}){you_indicator}")
            structure_lines.append(f"{indent}  任务: {node['task']}")
            structure_lines.append(f"{indent}  状态: {node['status']}")

            children = [
                edge["to"]
                for edge in _agent_graph["edges"]
                if edge["from"] == agent_id and edge["type"] == "delegation"
            ]

            if children:
                structure_lines.append(f"{indent}   子代理:")
                for child_id in children:
                    _build_tree(child_id, depth + 2)

        root_agent_id = _root_agent_id
        if not root_agent_id and _agent_graph["nodes"]:
            for agent_id, node in _agent_graph["nodes"].items():
                if node.get("parent_id") is None:
                    root_agent_id = agent_id
                    break
            if not root_agent_id:
                root_agent_id = next(iter(_agent_graph["nodes"].keys()))

        if root_agent_id and root_agent_id in _agent_graph["nodes"]:
            _build_tree(root_agent_id)
        else:
            structure_lines.append("图中尚无代理")

        graph_structure = "\n".join(structure_lines)

        total_nodes = len(_agent_graph["nodes"])
        running_count = sum(
            1 for node in _agent_graph["nodes"].values() if node["status"] == "running"
        )
        waiting_count = sum(
            1 for node in _agent_graph["nodes"].values() if node["status"] == "waiting"
        )
        stopping_count = sum(
            1 for node in _agent_graph["nodes"].values() if node["status"] == "stopping"
        )
        completed_count = sum(
            1 for node in _agent_graph["nodes"].values() if node["status"] == "completed"
        )
        stopped_count = sum(
            1 for node in _agent_graph["nodes"].values() if node["status"] == "stopped"
        )
        failed_count = sum(
            1 for node in _agent_graph["nodes"].values() if node["status"] in ["failed", "error"]
        )

    except Exception as e:  # noqa: BLE001
        return {
            "error": f"查看代理图谱失败: {e}",
            "graph_structure": "获取图谱结构时出错",
        }
    else:
        return {
            "graph_structure": graph_structure,
            "summary": {
                "total_agents": total_nodes,
                "running": running_count,
                "waiting": waiting_count,
                "stopping": stopping_count,
                "completed": completed_count,
                "stopped": stopped_count,
                "failed": failed_count,
            },
        }


@register_tool(sandbox_execution=False)
def create_agent(
    agent_state: Any,
    task: str,
    name: str,
    inherit_context: bool = False,
    skills: str | None = None,
) -> dict[str, Any]:
    try:
        parent_id = agent_state.agent_id

        skill_list = []
        if skills:
            skill_list = [s.strip() for s in skills.split(",") if s.strip()]

        if len(skill_list) > 5:
            return {
                "success": False,
                "error": (
                    "为代理指定的技能不能超过 5 个（请使用逗号分隔格式）"
                ),
                "agent_id": None,
            }

        # 延迟导入避免模块初始化阶段的 core→app 循环依赖
        from app.agents.skill_policy import ROOT_AGENT_SKILL

        if ROOT_AGENT_SKILL in skill_list:
            return {
                "success": False,
                "error": "技能 'root_agent' 保留给根代理使用，子代理不能使用。",
                "agent_id": None,
            }

        if skill_list:
            from core.skills import get_all_skill_names, validate_skill_names

            validation = validate_skill_names(skill_list)
            if validation["invalid"]:
                available_skills = list(get_all_skill_names())
                return {
                    "success": False,
                    "error": (
                        f"无效的技能: {validation['invalid']}。"
                        f"可用技能: {', '.join(available_skills)}"
                    ),
                    "agent_id": None,
                }

        from app.agents import SharedIterationCounter, SpecterAgent
        from app.agents.state import AgentState
        from core.ai_gateway.config import LLMConfig

        parent_agent = _agent_instances.get(parent_id)

        # 模式白名单校验：检查请求的技能是否在当前模式的 allowed_skills 中
        # （对齐 load_skill 工具中的模式校验逻辑，skill_actions.py）
        if skill_list and parent_agent is not None and hasattr(parent_agent, "llm_config"):
            mode_config = getattr(parent_agent.llm_config, "mode_config", None)
            if mode_config is not None and mode_config.allowed_skills is not None:
                disallowed: list[str] = []
                for skill in skill_list:
                    if not mode_config.is_skill_allowed(skill):
                        disallowed.append(skill)
                if disallowed:
                    allowed_list = sorted(mode_config.allowed_skills)
                    return {
                        "success": False,
                        "error": (
                            f"技能 {disallowed} 不在当前模式 "
                            f"({mode_config.name}) 的白名单中。"
                            f"当前模式允许的技能: {', '.join(allowed_list)}"
                        ),
                        "agent_id": None,
                    }

        shared_counter = None
        max_iterations = 100
        # 子 agent 固定为 100 轮，不继承父 agent 轮次
        # 子 agent 承担的是专项分析任务，100 轮足够，避免父子合计过多轮次
        if parent_agent and isinstance(
            getattr(parent_agent, "shared_iteration_counter", None), SharedIterationCounter
        ):
            shared_counter = parent_agent.shared_iteration_counter

        state = AgentState(
            task=task,
            agent_name=name,
            parent_id=parent_id,
            max_iterations=max_iterations,
        )

        timeout = None
        scan_mode = "c_project"
        if parent_agent and hasattr(parent_agent, "llm_config"):
            if hasattr(parent_agent.llm_config, "timeout"):
                timeout = parent_agent.llm_config.timeout
            if hasattr(parent_agent.llm_config, "scan_mode"):
                scan_mode = parent_agent.llm_config.scan_mode

        llm_config = LLMConfig(skills=skill_list, timeout=timeout, scan_mode=scan_mode)

        agent_config = {
            "llm_config": llm_config,
            "state": state,
        }
        if shared_counter is not None:
            agent_config["shared_iteration_counter"] = shared_counter
        if parent_agent and hasattr(parent_agent, "non_interactive"):
            agent_config["non_interactive"] = parent_agent.non_interactive

        agent = SpecterAgent(agent_config)

        inherited_messages = []
        if inherit_context:
            inherited_messages = agent_state.get_conversation_history()

        _agent_instances[state.agent_id] = agent

        parent_logging_context = contextvars.copy_context()
        thread = threading.Thread(
            target=_run_agent_in_copied_context,
            args=(parent_logging_context, agent, state, inherited_messages),
            daemon=True,
            name=f"Agent-{name}-{state.agent_id}",
        )
        thread.start()
        _running_agents[state.agent_id] = thread

    except Exception as e:  # noqa: BLE001
        return {"success": False, "error": f"创建代理失败: {e}", "agent_id": None}
    else:
        message = f"代理 '{name}' 已创建并异步启动"
        return {
            "success": True,
            "agent_id": state.agent_id,
            "message": message,
            "agent_info": {
                "id": state.agent_id,
                "name": name,
                "status": "running",
                "parent_id": parent_id,
            },
        }


def _run_agent_in_copied_context(
    logging_context: contextvars.Context,
    agent: Any,
    state: Any,
    inherited_messages: list[dict[str, Any]],
) -> dict[str, Any]:
    """在线程中恢复创建者的任务上下文，再绑定子 Agent 自身上下文。"""
    return logging_context.run(_run_agent_in_thread, agent, state, inherited_messages)


@register_tool(sandbox_execution=False)
def send_message_to_agent(
    agent_state: Any,
    target_agent_id: str,
    message: str,
    message_type: Literal["query", "instruction", "information"] = "information",
    priority: Literal["low", "normal", "high", "urgent"] = "normal",
) -> dict[str, Any]:
    try:
        if target_agent_id not in _agent_graph["nodes"]:
            return {
                "success": False,
                "error": f"图中未找到目标代理 '{target_agent_id}'",
                "message_id": None,
            }

        sender_id = agent_state.agent_id

        from uuid import uuid4

        message_id = f"msg_{uuid4().hex[:8]}"
        message_data = {
            "id": message_id,
            "from": sender_id,
            "to": target_agent_id,
            "content": message,
            "message_type": message_type,
            "priority": priority,
            "timestamp": datetime.now(UTC).isoformat(),
            "delivered": False,
            "read": False,
        }

        if target_agent_id not in _agent_messages:
            _agent_messages[target_agent_id] = []

        _agent_messages[target_agent_id].append(message_data)

        _agent_graph["edges"].append(
            {
                "from": sender_id,
                "to": target_agent_id,
                "type": "message",
                "message_id": message_id,
                "message_type": message_type,
                "priority": priority,
                "created_at": datetime.now(UTC).isoformat(),
            }
        )

        message_data["delivered"] = True

        target_name = _agent_graph["nodes"][target_agent_id]["name"]
        sender_name = _agent_graph["nodes"][sender_id]["name"]

        return {
            "success": True,
            "message_id": message_id,
            "message": f"消息已从 '{sender_name}' 发送至 '{target_name}'",
            "delivery_status": "delivered",
            "target_agent": {
                "id": target_agent_id,
                "name": target_name,
                "status": _agent_graph["nodes"][target_agent_id]["status"],
            },
        }

    except Exception as e:  # noqa: BLE001
        return {"success": False, "error": f"发送消息失败: {e}", "message_id": None}


@register_tool(sandbox_execution=False)
def agent_finish(
    agent_state: Any,
    result_summary: str,
    findings: list[str] | None = None,
    success: bool = True,
    report_to_parent: bool = True,
    final_recommendations: list[str] | None = None,
) -> dict[str, Any]:
    try:
        if not hasattr(agent_state, "parent_id") or agent_state.parent_id is None:
            return {
                "agent_completed": False,
                "error": (
                    "此工具仅可由子代理使用。"
                    "根代理/主代理必须使用 finish_scan 代替。"
                ),
                "parent_notified": False,
            }

        agent_id = agent_state.agent_id

        if agent_id not in _agent_graph["nodes"]:
            return {"agent_completed": False, "error": "图中未找到当前代理"}

        agent_node = _agent_graph["nodes"][agent_id]

        agent_node["status"] = "finished" if success else "failed"
        agent_node["finished_at"] = datetime.now(UTC).isoformat()
        agent_node["result"] = {
            "summary": result_summary,
            "findings": findings or [],
            "success": success,
            "recommendations": final_recommendations or [],
        }

        parent_notified = False

        if report_to_parent and agent_node["parent_id"]:
            parent_id = agent_node["parent_id"]

            if parent_id in _agent_graph["nodes"]:
                findings_xml = "\n".join(
                    f"        <finding>{finding}</finding>" for finding in (findings or [])
                )
                recommendations_xml = "\n".join(
                    f"        <recommendation>{rec}</recommendation>"
                    for rec in (final_recommendations or [])
                )

                report_message = f"""<agent_completion_report>
    <agent_info>
        <agent_name>{agent_node["name"]}</agent_name>
        <agent_id>{agent_id}</agent_id>
        <task>{agent_node["task"]}</task>
        <status>{"成功" if success else "失败"}</status>
        <completion_time>{agent_node["finished_at"]}</completion_time>
    </agent_info>
    <results>
        <summary>{result_summary}</summary>
        <findings>
{findings_xml}
        </findings>
        <recommendations>
{recommendations_xml}
        </recommendations>
    </results>
</agent_completion_report>"""

                if parent_id not in _agent_messages:
                    _agent_messages[parent_id] = []

                from uuid import uuid4

                _agent_messages[parent_id].append(
                    {
                        "id": f"report_{uuid4().hex[:8]}",
                        "from": agent_id,
                        "to": parent_id,
                        "content": report_message,
                        "message_type": "information",
                        "priority": "high",
                        "timestamp": datetime.now(UTC).isoformat(),
                        "delivered": True,
                        "read": False,
                    }
                )

                parent_notified = True

        _running_agents.pop(agent_id, None)

        return {
            "agent_completed": True,
            "parent_notified": parent_notified,
            "completion_summary": {
                "agent_id": agent_id,
                "agent_name": agent_node["name"],
                "task": agent_node["task"],
                "success": success,
                "findings_count": len(findings or []),
                "has_recommendations": bool(final_recommendations),
                "finished_at": agent_node["finished_at"],
            },
        }

    except Exception as e:  # noqa: BLE001
        return {
            "agent_completed": False,
            "error": f"完成代理失败: {e}",
            "parent_notified": False,
        }


def stop_agent(agent_id: str) -> dict[str, Any]:
    try:
        if agent_id not in _agent_graph["nodes"]:
            return {
                "success": False,
                "error": f"图中未找到代理 '{agent_id}'",
                "agent_id": agent_id,
            }

        agent_node = _agent_graph["nodes"][agent_id]

        if agent_node["status"] in ["completed", "error", "failed", "stopped"]:
            return {
                "success": True,
                "message": f"代理 '{agent_node['name']}' 已停止",
                "agent_id": agent_id,
                "previous_status": agent_node["status"],
            }

        if agent_id in _agent_states:
            agent_state = _agent_states[agent_id]
            agent_state.request_stop()

        if agent_id in _agent_instances:
            agent_instance = _agent_instances[agent_id]
            if hasattr(agent_instance, "state"):
                agent_instance.state.request_stop()
            if hasattr(agent_instance, "cancel_current_execution"):
                agent_instance.cancel_current_execution()

        agent_node["status"] = "stopping"

        try:
            from core.ops_signal.scan_journal import get_global_tracer

            tracer = get_global_tracer()
            if tracer:
                tracer.update_agent_status(agent_id, "stopping")
        except (ImportError, AttributeError):
            pass

        agent_node["result"] = {
            "summary": "用户请求停止代理",
            "success": False,
            "stopped_by_user": True,
        }

        return {
            "success": True,
            "message": f"已向代理 '{agent_node['name']}' 发送停止请求",
            "agent_id": agent_id,
            "agent_name": agent_node["name"],
            "note": "代理将在当前迭代后优雅停止",
        }

    except Exception as e:  # noqa: BLE001
        return {
            "success": False,
            "error": f"停止代理失败: {e}",
            "agent_id": agent_id,
        }


def send_user_message_to_agent(agent_id: str, message: str) -> dict[str, Any]:
    try:
        if agent_id not in _agent_graph["nodes"]:
            return {
                "success": False,
                "error": f"图中未找到代理 '{agent_id}'",
                "agent_id": agent_id,
            }

        agent_node = _agent_graph["nodes"][agent_id]

        if agent_id not in _agent_messages:
            _agent_messages[agent_id] = []

        from uuid import uuid4

        message_data = {
            "id": f"user_msg_{uuid4().hex[:8]}",
            "from": "user",
            "to": agent_id,
            "content": message,
            "message_type": "instruction",
            "priority": "high",
            "timestamp": datetime.now(UTC).isoformat(),
            "delivered": True,
            "read": False,
        }

        _agent_messages[agent_id].append(message_data)

        return {
            "success": True,
            "message": f"消息已发送至代理 '{agent_node['name']}'",
            "agent_id": agent_id,
            "agent_name": agent_node["name"],
        }

    except Exception as e:  # noqa: BLE001
        return {
            "success": False,
            "error": f"向代理发送消息失败: {e}",
            "agent_id": agent_id,
        }


@register_tool(sandbox_execution=False)
def wait_for_message(
    agent_state: Any,
    reason: str = "等待其他代理的消息",
) -> dict[str, Any]:
    try:
        agent_id = agent_state.agent_id
        agent_name = agent_state.agent_name

        agent_state.enter_waiting_state()

        if agent_id in _agent_graph["nodes"]:
            _agent_graph["nodes"][agent_id]["status"] = "waiting"
            _agent_graph["nodes"][agent_id]["waiting_reason"] = reason

        try:
            from core.ops_signal.scan_journal import get_global_tracer

            tracer = get_global_tracer()
            if tracer:
                tracer.update_agent_status(agent_id, "waiting")
        except (ImportError, AttributeError):
            pass

    except Exception as e:  # noqa: BLE001
        return {"success": False, "error": f"进入等待状态失败: {e}", "status": "error"}
    else:
        return {
            "success": True,
            "status": "waiting",
            "message": f"代理 '{agent_name}' 正在等待消息",
            "reason": reason,
            "agent_info": {
                "id": agent_id,
                "name": agent_name,
                "status": "waiting",
            },
            "resume_conditions": [
                "收到其他代理的消息",
                "收到用户消息",
                "直接通信",
                "等待超时",
            ],
        }
