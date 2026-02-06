from typing import Any

from core.tools.registry import register_tool

# Shared in-memory graph for lightweight agent coordination state.
_agent_graph: dict[str, dict[str, dict[str, Any]]] = {
    "nodes": {},
}


def _ensure_agent_node(agent_state: Any) -> dict[str, Any] | None:
    if not agent_state or not hasattr(agent_state, "agent_id"):
        return None

    node = _agent_graph["nodes"].setdefault(
        agent_state.agent_id,
        {
            "name": getattr(agent_state, "agent_name", "Unknown"),
            "task": getattr(agent_state, "task", ""),
            "status": "running",
        },
    )

    node["name"] = getattr(agent_state, "agent_name", node.get("name", "Unknown"))
    node["task"] = getattr(agent_state, "task", node.get("task", ""))
    return node


@register_tool(sandbox_execution=False)
def wait_for_message(agent_state: Any = None) -> dict[str, Any]:
    """Put current agent into waiting state until new input arrives."""
    node = _ensure_agent_node(agent_state)
    if node is not None:
        node["status"] = "waiting"

    if agent_state and hasattr(agent_state, "enter_waiting_state"):
        agent_state.enter_waiting_state()

    return {
        "success": True,
        "status": "waiting",
        "message": "Agent is now waiting for new messages",
    }


@register_tool(sandbox_execution=False)
def agent_finish(result: str, agent_state: Any = None) -> dict[str, Any]:
    """Finish a sub-agent and persist its final result."""
    node = _ensure_agent_node(agent_state)
    if node is not None:
        node["status"] = "finished"

    if agent_state and hasattr(agent_state, "set_completed"):
        agent_state.set_completed({"result": result.strip() if result else ""})

    return {
        "success": True,
        "agent_completed": True,
        "message": "Agent finished successfully",
        "result": result,
    }
