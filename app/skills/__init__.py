import os
import re

from core.foundation.resource_paths import get_specter_resource_path


_SKILL_SUFFIX = "_guide"
_FRONTMATTER_PATTERN = re.compile(r"^---\s*\n.*?\n---\s*\n", re.DOTALL)

# Workflow-first structure（保留向后兼容）
WORKFLOW_CATEGORIES = {
    "intake",
    "mapping",
    "validation",
    "reporting",
    "remediation",
    "overrides",
    "tooling",
}

# 模式专属技能目录（新架构）
MODE_SKILL_DIRS = {
    "c_project",
    "web",
    "pentest",
    "afl",
    "common",
}

# Backward compatibility for legacy category names and historical storage names.
_CATEGORY_ALIASES = {
    "protocols": "mapping",
    "vulnerabilities": "validation",
    "techniques": "mapping",
    "frameworks": "mapping",
    "cloud": "mapping",
    "reconnaissance": "mapping",
    "scan_modes": "intake",
    "source_audit": "validation",
    "technologies": "mapping",
    "coordination": "intake",
    "custom": "overrides",
    "wire_protocols": "mapping",
    "risk_patterns": "validation",
    "tactics": "mapping",
    "app_frameworks": "mapping",
    "cloud_platforms": "mapping",
    "surface_mapping": "mapping",
    "analysis_modes": "intake",
    "code_checks": "validation",
    "tech_stacks": "mapping",
    "agent_coordination": "intake",
    "user_defined": "overrides",
    "tooling": "tooling",
}


def _normalize_category(category_name: str) -> str:
    normalized = _CATEGORY_ALIASES.get(category_name, category_name)
    return normalized


def _to_storage_skill(skill_name: str) -> str:
    if skill_name.endswith(_SKILL_SUFFIX):
        return skill_name
    return f"{skill_name}{_SKILL_SUFFIX}"


def _to_legacy_skill(skill_name: str) -> str:
    if skill_name.endswith(_SKILL_SUFFIX):
        return skill_name[: -len(_SKILL_SUFFIX)]
    return skill_name


def _get_all_categories() -> dict[str, list[str]]:
    skills_dir = get_specter_resource_path("skills")
    all_categories: dict[str, list[str]] = {}

    if not skills_dir.exists():
        return all_categories

    for category_dir in skills_dir.iterdir():
        if not category_dir.is_dir() or category_dir.name.startswith("__"):
            continue

        category_name = _normalize_category(category_dir.name)
        skills = []
        for file_path in category_dir.glob("*.md"):
            skills.append(_to_legacy_skill(file_path.stem))

        if skills:
            all_categories[category_name] = sorted(set(skills))

    return all_categories


def get_available_skills() -> dict[str, list[str]]:
    return _get_all_categories()


def get_all_skill_names() -> set[str]:
    all_skills = set()
    for category_skills in get_available_skills().values():
        all_skills.update(category_skills)
    return all_skills


def validate_skill_names(skill_names: list[str]) -> dict[str, list[str]]:
    available_skills = get_all_skill_names()
    valid_skills = []
    invalid_skills = []

    for skill_name in skill_names:
        if skill_name in available_skills:
            valid_skills.append(skill_name)
        else:
            invalid_skills.append(skill_name)

    return {"valid": valid_skills, "invalid": invalid_skills}


def get_mode_name_from_env() -> str:
    """从环境变量获取当前模式名称。"""
    return os.environ.get("SPECTER_SCAN_MODE", "c_project")


def generate_skills_description() -> str:
    """生成 load_skill 工具参数的技能列表描述。

    根据当前模式（SPECTER_SCAN_MODE）过滤技能列表：
    - 从 ModeRegistry 获取模式的 allowed_skills 白名单
    - 只展示该模式允许的技能
    """
    from app.modes import get_mode, get_default_mode

    all_skill_names = get_all_skill_names()

    if not all_skill_names:
        return "No skills available"

    # 从环境变量获取当前模式
    scan_mode = get_mode_name_from_env()
    mode_config = get_mode(scan_mode)

    # 如果模式配置存在且有白名单，过滤技能
    if mode_config and mode_config.allowed_skills is not None:
        filtered = all_skill_names & mode_config.allowed_skills
        if filtered:
            all_skill_names = filtered

    sorted_skills = sorted(all_skill_names)
    skills_str = ", ".join(sorted_skills)

    # 生成描述
    mode_label = scan_mode if scan_mode in ["c_project", "web", "pentest", "afl"] else get_default_mode()
    description = (
        f"List of skills to load for this agent (max 5). "
        f"{mode_label} mode — only relevant skills are listed. "
        f"Available skills: {skills_str}. "
    )

    example_skills = sorted_skills[:2]
    if example_skills:
        example = f"Example: {', '.join(example_skills)} for specialized agent"
        description += example

    return description


def load_skills(skill_names: list[str], mode_name: str | None = None) -> dict[str, str]:
    """按模式优先加载技能。

    查找优先级：
    1. app/skills/{mode_name}/{skill_name}_guide.md  # 模式专属目录
    2. app/skills/common/{skill_name}_guide.md       # 通用目录
    3. app/skills/{legacy_category}/{skill_name}_guide.md  # 旧目录（向后兼容）

    Args:
        skill_names: 要加载的技能名称列表
        mode_name: 当前模式名称（可选，默认从环境变量读取）

    Returns:
        技能名称到内容的映射字典
    """
    import logging

    logger = logging.getLogger(__name__)
    skill_content: dict[str, str] = {}
    skills_dir = get_specter_resource_path("skills")
    all_categories = _get_all_categories()

    # 如果没有传入 mode_name，从环境变量读取
    if mode_name is None:
        mode_name = get_mode_name_from_env()

    for skill_name in skill_names:
        try:
            skill_path = None
            skill_path_candidates: list[str] = []

            if "/" in skill_name:
                # 显式指定了路径（如 "c_project/buffer_overflow"）
                category_name, leaf_name = skill_name.split("/", 1)
                storage_category = _normalize_category(category_name)
                skill_path_candidates.append(
                    f"{storage_category}/{_to_storage_skill(leaf_name)}.md"
                )
                skill_path_candidates.append(f"{storage_category}/{leaf_name}.md")
            else:
                # 模式优先查找策略
                # 1. 模式专属目录
                if mode_name and mode_name in MODE_SKILL_DIRS:
                    skill_path_candidates.append(
                        f"{mode_name}/{_to_storage_skill(skill_name)}.md"
                    )
                    skill_path_candidates.append(f"{mode_name}/{skill_name}.md")

                # 2. 通用目录
                skill_path_candidates.append(
                    f"common/{_to_storage_skill(skill_name)}.md"
                )
                skill_path_candidates.append(f"common/{skill_name}.md")

                # 3. 旧目录（向后兼容）
                for category, skills in all_categories.items():
                    if skill_name in skills:
                        skill_path_candidates.append(
                            f"{category}/{_to_storage_skill(skill_name)}.md"
                        )
                        break

                # 4. 最后尝试根目录（极端情况）
                if not skill_path_candidates:
                    skill_path_candidates.append(f"{_to_storage_skill(skill_name)}.md")
                    skill_path_candidates.append(f"{skill_name}.md")

            for candidate in skill_path_candidates:
                if (skills_dir / candidate).exists():
                    skill_path = candidate
                    break

            if skill_path and (skills_dir / skill_path).exists():
                full_path = skills_dir / skill_path
                var_name = skill_name.split("/")[-1]
                content = full_path.read_text(encoding="utf-8")
                content = _FRONTMATTER_PATTERN.sub("", content).lstrip()
                skill_content[var_name] = content
                logger.info("Loaded skill: %s -> %s (mode=%s)", skill_name, var_name, mode_name)
            else:
                logger.warning("Skill not found: %s (mode=%s, candidates=%s)", skill_name, mode_name, skill_path_candidates[:3])

        except (FileNotFoundError, OSError, ValueError) as e:
            logger.warning("Failed to load skill %s: %s", skill_name, e)

    return skill_content
