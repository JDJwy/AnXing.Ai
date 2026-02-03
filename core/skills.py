from __future__ import annotations

from pathlib import Path
from typing import Iterable


_SKILLS_DIR = Path(__file__).resolve().parents[1] / "app" / "skills"


def _normalize_skill_name(name: str) -> str:
    normalized = Path(name)
    if normalized.suffix == ".md":
        normalized = normalized.with_suffix("")
    return normalized.as_posix()


def _skill_path(name: str) -> Path:
    normalized = Path(name)
    if normalized.suffix != ".md":
        normalized = normalized.with_suffix(".md")
    return _SKILLS_DIR / normalized


def load_skills(skill_names: Iterable[str]) -> dict[str, str]:
    skills: dict[str, str] = {}
    for name in skill_names:
        path = _skill_path(name)
        if not path.exists():
            continue
        try:
            content = path.read_text()
        except OSError:
            continue
        skills[_normalize_skill_name(name)] = content
    return skills


def get_all_skill_names() -> set[str]:
    if not _SKILLS_DIR.exists():
        return set()

    skills: set[str] = set()
    for path in _SKILLS_DIR.rglob("*.md"):
        if path.name.lower() == "readme.md":
            continue
        rel = path.relative_to(_SKILLS_DIR).with_suffix("")
        skills.add(rel.as_posix())
    return skills


def validate_skill_names(skill_names: Iterable[str]) -> dict[str, list[str]]:
    available = get_all_skill_names()
    valid: list[str] = []
    invalid: list[str] = []

    for name in skill_names:
        normalized = _normalize_skill_name(name)
        if normalized in available:
            valid.append(normalized)
        else:
            invalid.append(normalized)

    return {"valid": valid, "invalid": invalid}


def _first_line_or_empty(path: Path) -> str:
    try:
        for line in path.read_text().splitlines():
            stripped = line.strip()
            if stripped:
                return stripped.lstrip("# ")
    except OSError:
        return ""
    return ""


def generate_skills_description() -> str:
    lines: list[str] = []
    for name in sorted(get_all_skill_names()):
        path = _skill_path(name)
        description = _first_line_or_empty(path)
        if description:
            lines.append(f"- {name}: {description}")
        else:
            lines.append(f"- {name}")
    return "\n".join(lines)
