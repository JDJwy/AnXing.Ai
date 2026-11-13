from __future__ import annotations

from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]


def test_skill_is_discoverable_and_loadable_in_scan_modes() -> None:
    from app.skills import get_all_skill_names, load_skills

    assert "hardcoded_credentials" in get_all_skill_names()

    for mode_name in ("c_project", "web"):
        loaded = load_skills(["hardcoded_credentials"], mode_name=mode_name)
        content = loaded["hardcoded_credentials"]
        assert "CWE-798" in content
        assert "scan_secrets" in content
        assert "search_files" in content
        assert not content.startswith("---")


def test_skill_and_tool_are_whitelisted_for_source_and_web_modes() -> None:
    from app.modes import get_mode

    for mode_name in ("c_project", "web"):
        mode = get_mode(mode_name)
        assert mode is not None
        assert "hardcoded_credentials" in mode.allowed_skills
        assert "scan_secrets" in mode.allowed_tools
        assert "search_files" in mode.allowed_tools

    for mode_name in ("pentest", "afl"):
        mode = get_mode(mode_name)
        assert mode is not None
        assert "hardcoded_credentials" not in mode.allowed_skills


@pytest.mark.parametrize("mode_name", ["c_project", "web"])
def test_skill_description_lists_credentials_skill(
    monkeypatch: pytest.MonkeyPatch, mode_name: str
) -> None:
    from app.skills import generate_skills_description

    monkeypatch.setenv("SPECTER_SCAN_MODE", mode_name)
    description = generate_skills_description()

    assert "hardcoded_credentials" in description


def test_prompts_route_static_exposure_checks() -> None:
    c_project_prompt = (
        REPO_ROOT / "app" / "prompts" / "modes" / "c_project" / "system_prompt.jinja"
    ).read_text(encoding="utf-8")
    web_prompt = (
        REPO_ROOT / "app" / "prompts" / "modes" / "web" / "system_prompt.jinja"
    ).read_text(encoding="utf-8")

    for prompt in (c_project_prompt, web_prompt):
        assert "硬编码凭证" in prompt
        assert "scan_secrets" in prompt
        assert "CWE-798" in prompt

    assert "gitleaks" not in web_prompt


def test_guides_mapping_lists_credentials_skill() -> None:
    c_project_guide = (
        REPO_ROOT / "app" / "skills" / "c_project" / "c_project_guide.md"
    ).read_text(encoding="utf-8")
    web_guide = (REPO_ROOT / "app" / "skills" / "web" / "web_guide.md").read_text(
        encoding="utf-8"
    )

    assert "hardcoded_credentials" in c_project_guide
    assert "hardcoded_credentials" in web_guide
