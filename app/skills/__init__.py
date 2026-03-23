import re

from core.common.utils.resource_paths import get_specter_resource_path


_SKILL_SUFFIX = "_guide"
_FRONTMATTER_PATTERN = re.compile(r"^---\s*\n.*?\n---\s*\n", re.DOTALL)

# Workflow-first structure
WORKFLOW_CATEGORIES = {
    "intake",
    "mapping",
    "validation",
    "reporting",
    "remediation",
    "overrides",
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


def generate_skills_description() -> str:
    all_skill_names = get_all_skill_names()

    if not all_skill_names:
        return "No skills available"

    sorted_skills = sorted(all_skill_names)
    skills_str = ", ".join(sorted_skills)

    description = f"List of skills to load for this agent (max 5). Available skills: {skills_str}. "

    example_skills = sorted_skills[:2]
    if example_skills:
        example = f"Example: {', '.join(example_skills)} for specialized agent"
        description += example

    return description


def load_skills(skill_names: list[str]) -> dict[str, str]:
    import logging

    logger = logging.getLogger(__name__)
    skill_content: dict[str, str] = {}
    skills_dir = get_specter_resource_path("skills")
    all_categories = _get_all_categories()

    for skill_name in skill_names:
        try:
            skill_path = None
            skill_path_candidates: list[str] = []

            if "/" in skill_name:
                category_name, leaf_name = skill_name.split("/", 1)
                storage_category = _normalize_category(category_name)
                skill_path_candidates.append(
                    f"{storage_category}/{_to_storage_skill(leaf_name)}.md"
                )
                skill_path_candidates.append(f"{storage_category}/{leaf_name}.md")
            else:
                for category, skills in all_categories.items():
                    if skill_name in skills:
                        skill_path_candidates.append(
                            f"{category}/{_to_storage_skill(skill_name)}.md"
                        )
                        break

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
                logger.info("Loaded skill: %s -> %s", skill_name, var_name)
            else:
                logger.warning("Skill not found: %s", skill_name)

        except (FileNotFoundError, OSError, ValueError) as e:
            logger.warning("Failed to load skill %s: %s", skill_name, e)

    return skill_content
