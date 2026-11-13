from __future__ import annotations

from pathlib import Path


def _targets(root: Path) -> list[dict[str, object]]:
    return [
        {
            "type": "local_code",
            "details": {"target_path": str(root), "workspace_subdir": "source"},
            "original": str(root),
        }
    ]


def test_derive_root_skills_without_targets_is_backward_compatible() -> None:
    from app.agents.skill_policy import derive_root_skills

    skills = derive_root_skills(None, mode_name="c_project")

    assert skills[0] == "root_agent"
    assert "c_project" in skills
    assert "rust_unsafe" not in skills


def test_cargo_manifest_triggers_rust_skill(tmp_path: Path) -> None:
    from app.agents.skill_policy import derive_root_skills

    (tmp_path / "Cargo.toml").write_text("[package]\nname = \"demo\"\n", encoding="utf-8")

    skills = derive_root_skills(_targets(tmp_path), mode_name="c_project")

    assert "rust_unsafe" in skills


def test_nested_rust_source_triggers_rust_skill(tmp_path: Path) -> None:
    from app.agents.skill_policy import derive_root_skills

    src = tmp_path / "src"
    src.mkdir()
    (src / "lib.rs").write_text("pub fn f() {}\n", encoding="utf-8")

    skills = derive_root_skills(_targets(tmp_path), mode_name="c_project")

    assert "rust_unsafe" in skills


def test_c_only_target_keeps_skill_list_unchanged(tmp_path: Path) -> None:
    from app.agents.skill_policy import derive_root_skills

    src = tmp_path / "src"
    src.mkdir()
    (src / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")

    skills = derive_root_skills(_targets(tmp_path), mode_name="c_project")

    assert "rust_unsafe" not in skills


def test_ignored_build_directory_does_not_trigger_rust_skill(tmp_path: Path) -> None:
    from app.agents.skill_policy import derive_root_skills

    target_dir = tmp_path / "target" / "debug"
    target_dir.mkdir(parents=True)
    (target_dir / "generated.rs").write_text("fn main() {}\n", encoding="utf-8")

    skills = derive_root_skills(_targets(tmp_path), mode_name="c_project")

    assert "rust_unsafe" not in skills


def test_web_mode_does_not_receive_rust_skill(tmp_path: Path) -> None:
    from app.agents.skill_policy import derive_root_skills

    (tmp_path / "Cargo.toml").write_text("[package]\nname = \"demo\"\n", encoding="utf-8")

    skills = derive_root_skills(_targets(tmp_path), mode_name="web")

    assert "rust_unsafe" not in skills


def test_missing_target_path_is_ignored(tmp_path: Path) -> None:
    from app.agents.skill_policy import derive_root_skills

    skills = derive_root_skills(_targets(tmp_path / "does-not-exist"), mode_name="c_project")

    assert "rust_unsafe" not in skills
