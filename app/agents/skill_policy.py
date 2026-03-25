from collections.abc import Mapping, Sequence
from typing import Any


ROOT_AGENT_SKILL = "root_agent"
OWASP_ROUTER_SKILL = "owasp_router"
_CODE_TARGET_TYPES = {"repository", "local_code"}


def _stable_dedupe(skills: Sequence[str]) -> list[str]:
    deduped: list[str] = []
    seen: set[str] = set()
    for skill in skills:
        if not skill or skill in seen:
            continue
        deduped.append(skill)
        seen.add(skill)
    return deduped


def _has_code_targets(targets: Sequence[Mapping[str, Any]] | None) -> bool:
    if not targets:
        return False

    for target in targets:
        target_type = target.get("type")
        if isinstance(target_type, str) and target_type in _CODE_TARGET_TYPES:
            return True

    return False


def derive_root_skills(targets: Sequence[Mapping[str, Any]] | None = None) -> list[str]:
    skills = [ROOT_AGENT_SKILL]
    if _has_code_targets(targets):
        skills.append(OWASP_ROUTER_SKILL)
    return _stable_dedupe(skills)

