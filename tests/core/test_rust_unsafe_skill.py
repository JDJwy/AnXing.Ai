from __future__ import annotations

from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]


def test_skill_is_discoverable_and_loadable_in_c_project_mode() -> None:
    from app.skills import get_all_skill_names, load_skills

    assert "rust_unsafe" in get_all_skill_names()

    loaded = load_skills(["rust_unsafe"], mode_name="c_project")
    content = loaded["rust_unsafe"]
    assert not content.startswith("---")
    for expected in ("CWE-125", "*.rs", "unsafe", "memory_read", "Cargo.toml"):
        assert expected in content


def test_skill_is_only_whitelisted_for_c_project() -> None:
    from app.modes import get_mode

    c_project = get_mode("c_project")
    assert c_project is not None
    assert "rust_unsafe" in c_project.allowed_skills
    assert "search_files" in c_project.allowed_tools

    for mode_name in ("web", "pentest", "afl"):
        mode = get_mode(mode_name)
        assert mode is not None
        assert "rust_unsafe" not in mode.allowed_skills


@pytest.mark.parametrize("scan_mode", ["c_project", "web"])
def test_skill_description_follows_mode_whitelist(
    monkeypatch: pytest.MonkeyPatch, scan_mode: str
) -> None:
    from app.skills import generate_skills_description

    monkeypatch.setenv("SPECTER_SCAN_MODE", scan_mode)
    description = generate_skills_description()

    if scan_mode == "c_project":
        assert "rust_unsafe" in description
    else:
        assert "rust_unsafe" not in description


def test_c_project_prompt_routes_rust_unsafe_checks() -> None:
    prompt = (
        REPO_ROOT / "app" / "prompts" / "modes" / "c_project" / "system_prompt.jinja"
    ).read_text(encoding="utf-8")

    for expected in (
        "rust_unsafe",
        "Cargo.toml",
        "*.rs",
        "CWE-125",
        "memory_read",
        "rustc",
    ):
        assert expected in prompt


def test_guides_mapping_lists_rust_skill() -> None:
    c_project_guide = (
        REPO_ROOT / "app" / "skills" / "c_project" / "c_project_guide.md"
    ).read_text(encoding="utf-8")
    build_guide = (
        REPO_ROOT / "app" / "skills" / "c_project" / "build_verification_guide.md"
    ).read_text(encoding="utf-8")

    assert "rust_unsafe" in c_project_guide
    assert "rustc" in build_guide


def test_report_schema_documents_memory_read_class() -> None:
    schema_xml = (
        REPO_ROOT
        / "core"
        / "capability_hub"
        / "delivery"
        / "finding_docs"
        / "finding_actions_schema.xml"
    ).read_text(encoding="utf-8")

    assert "memory_read" in schema_xml
    assert "CWE-125" in schema_xml
    assert "Rust" in schema_xml
