from typing import Any

from core.capability_hub.capability_registry import register_tool


def _parse_skill_list(skills: str | None) -> list[str]:
    if not skills:
        return []
    deduped: list[str] = []
    seen: set[str] = set()
    for skill in (s.strip() for s in skills.split(",")):
        if not skill or skill in seen:
            continue
        deduped.append(skill)
        seen.add(skill)
    return deduped


@register_tool(sandbox_execution=False)
def load_skill(agent_state: Any, skills: str) -> dict[str, Any]:
    try:
        from core.capability_hub.collab.agent_graph.graph_actions import _agent_instances
        from core.skills import get_all_skill_names, validate_skill_names

        requested_skills = _parse_skill_list(skills)
        if not requested_skills:
            return {
                "success": False,
                "error": "No skills provided. Pass one or more comma-separated skill names.",
                "requested_skills": [],
                "loaded_skills": [],
            }

        if len(requested_skills) > 5:
            return {
                "success": False,
                "error": "一次最多指定 5 个技能（请使用逗号分隔格式）",
                "requested_skills": requested_skills,
                "loaded_skills": [],
            }

        validation = validate_skill_names(requested_skills)
        if validation["invalid"]:
            available_skills = list(get_all_skill_names())
            return {
                "success": False,
                "error": (
                    f"无效的技能: {validation['invalid']}。"
                    f"可用技能: {', '.join(available_skills)}"
                ),
                "requested_skills": requested_skills,
                "loaded_skills": [],
            }

        # 模式白名单校验：检查请求的技能是否在当前模式的 allowed_skills 中
        current_agent = _agent_instances.get(agent_state.agent_id)
        if current_agent is not None and hasattr(current_agent, "llm_config"):
            mode_config = getattr(current_agent.llm_config, "mode_config", None)
            if mode_config is not None and mode_config.allowed_skills is not None:
                disallowed: list[str] = []
                for skill in validation["valid"]:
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
                        "requested_skills": requested_skills,
                        "loaded_skills": [],
                    }

        if current_agent is None or not hasattr(current_agent, "llm"):
            return {
                "success": False,
                "error": (
                    "Could not find running agent instance for runtime skill loading. "
                    "Try again in the current active agent."
                ),
                "requested_skills": requested_skills,
                "loaded_skills": [],
            }

        llm = current_agent.llm
        if not hasattr(llm, "add_skills"):
            return {
                "success": False,
                "error": "Current LLM backend does not support runtime skill loading.",
                "requested_skills": requested_skills,
                "loaded_skills": [],
            }

        newly_loaded = llm.add_skills(requested_skills)
        already_loaded = [skill for skill in requested_skills if skill not in newly_loaded]

        prior = agent_state.context.get("loaded_skills", [])
        if not isinstance(prior, list):
            prior = []
        merged_skills = sorted(set(prior).union(requested_skills))
        agent_state.update_context("loaded_skills", merged_skills)

    except Exception as e:  # noqa: BLE001
        fallback_requested_skills = _parse_skill_list(skills)
        return {
            "success": False,
            "error": f"Failed to load skill(s): {e!s}",
            "requested_skills": fallback_requested_skills,
            "loaded_skills": [],
        }
    else:
        message = "Skills loaded into this agent prompt context."
        return {
            "success": True,
            "requested_skills": requested_skills,
            "loaded_skills": requested_skills,
            "newly_loaded_skills": newly_loaded,
            "already_loaded_skills": already_loaded,
            "message": message,
        }
