from collections.abc import Sequence


ROOT_AGENT_SKILL = "root_agent"


def _stable_dedupe(skills: Sequence[str]) -> list[str]:
    deduped: list[str] = []
    seen: set[str] = set()
    for skill in skills:
        if not skill or skill in seen:
            continue
        deduped.append(skill)
        seen.add(skill)
    return deduped


def _get_mode_base_skills(mode_name: str) -> list[str]:
    """获取模式的 base_skills，懒加载避免循环导入。"""
    try:
        from app.modes import get_mode

        mode_config = get_mode(mode_name)
        if mode_config and mode_config.base_skills:
            return list(mode_config.base_skills)
    except Exception:
        pass
    return []


def derive_root_skills(
    targets: Sequence[dict[str, object]] | None = None,
    mode_name: str = "c_project",
) -> list[str]:
    """根据模式推导 Root Agent 的初始技能。

    Args:
        targets: 扫描目标列表（暂未使用，预留扩展）。
        mode_name: 当前模式名称。

    Returns:
        去重后的技能名称列表，至少包含 ROOT_AGENT_SKILL。
    """
    skills = [ROOT_AGENT_SKILL]
    skills.extend(_get_mode_base_skills(mode_name))
    return _stable_dedupe(skills)