from typing import Any

from core.tools.registry import register_tool


@register_tool(sandbox_execution=False)
def think(thought: str) -> dict[str, Any]:
    # 无论是本地执行还是沙箱执行，结果都是一样的，因为该大模型返回要执行该工具的时候，会把想法直接当做args来返回，所以再返回的时候就已经给出了答案，已经完成了执行
    try:
        if not thought or not thought.strip():
            return {"success": False, "message": "Thought cannot be empty"}

        return {
            "success": True,
            "message": f"Thought recorded successfully with {len(thought.strip())} characters",
        }

    except (ValueError, TypeError) as e:
        return {"success": False, "message": f"Failed to record thought: {e!s}"}
