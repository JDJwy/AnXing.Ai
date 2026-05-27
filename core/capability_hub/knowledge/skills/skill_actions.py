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
        from app.agents.rag_capability import (
            filter_rag_related_skills,
            resolve_scan_rag_capability,
        )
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
                "error": "Cannot specify more than 5 skills at once (use comma-separated format)",
                "requested_skills": requested_skills,
                "loaded_skills": [],
            }

        rag_gate = resolve_scan_rag_capability()
        rag_available = bool(rag_gate.get("rag_available"))
        requested_skills, blocked_rag_skills = filter_rag_related_skills(
            requested_skills,
            rag_available=rag_available,
        )
        if blocked_rag_skills and not requested_skills:
            return {
                "success": False,
                "error": (
                    "RAG 相关技能已被阻止，因为当前 RAG 不可用 "
                    f"(status={rag_gate.get('rag_health_status')})."
                ),
                "requested_skills": blocked_rag_skills,
                "blocked_skills": blocked_rag_skills,
                "loaded_skills": [],
            }
        if not requested_skills:
            return {
                "success": False,
                "error": "过滤被阻止技能后，没有可加载的有效技能。",
                "requested_skills": [],
                "loaded_skills": [],
            }

        validation = validate_skill_names(requested_skills)
        if validation["invalid"]:
            available_skills = list(get_all_skill_names())
            return {
                "success": False,
                "error": (
                    f"Invalid skills: {validation['invalid']}. "
                    f"Available skills: {', '.join(available_skills)}"
                ),
                "requested_skills": requested_skills,
                "loaded_skills": [],
            }

        current_agent = _agent_instances.get(agent_state.agent_id)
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
        if blocked_rag_skills:
            message = (
                f"{message} 已阻止 RAG 技能 {blocked_rag_skills}，因为当前 RAG 不可用 "
                f"(status={rag_gate.get('rag_health_status')})."
            )
        return {
            "success": True,
            "requested_skills": requested_skills,
            "loaded_skills": requested_skills,
            "newly_loaded_skills": newly_loaded,
            "already_loaded_skills": already_loaded,
            "blocked_skills": blocked_rag_skills,
            "message": message,
        }
