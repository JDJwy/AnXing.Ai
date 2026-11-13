import os
from collections.abc import Sequence
from pathlib import Path


ROOT_AGENT_SKILL = "root_agent"
RUST_SKILL = "rust_unsafe"

# 语言探测只做轻量遍历：跳过构建产物与依赖目录，最多检查 5000 个文件。
_MAX_LANGUAGE_SCAN_ENTRIES = 5000
_IGNORED_SOURCE_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "__pycache__",
        ".venv",
        "node_modules",
        "target",
        "vendor",
        "dist",
        "build",
    }
)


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


def _iter_target_paths(
    targets: Sequence[dict[str, object]] | None,
) -> list[str]:
    """提取本地源码目标路径；网络目标与缺失路径直接跳过。"""
    paths: list[str] = []
    for target in targets or []:
        if not isinstance(target, dict):
            continue
        details = target.get("details")
        if not isinstance(details, dict):
            details = {}
        raw_path = details.get("target_path") or target.get("original")
        if isinstance(raw_path, str) and raw_path.strip():
            paths.append(raw_path.strip())
    return paths


def _target_contains_rust(root: Path) -> bool:
    """判断目标目录是否包含 Rust 工程（Cargo 清单或 *.rs 文件）。"""
    try:
        if (root / "Cargo.toml").is_file() or (root / "Cargo.lock").is_file():
            return True
    except (OSError, ValueError):
        return False

    visited = 0
    try:
        for _, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames[:] = [
                name
                for name in dirnames
                if name not in _IGNORED_SOURCE_DIRS and not name.startswith(".")
            ]
            for filename in filenames:
                visited += 1
                if filename.endswith(".rs"):
                    return True
                if visited >= _MAX_LANGUAGE_SCAN_ENTRIES:
                    return False
    except OSError:
        return False
    return False


def detect_target_languages(
    targets: Sequence[dict[str, object]] | None,
) -> set[str]:
    """根据本地源码目录的文件构成探测语言；无法访问的目标静默跳过。"""
    languages: set[str] = set()
    for raw_path in _iter_target_paths(targets):
        root = Path(raw_path)
        try:
            if not root.is_dir():
                continue
        except (OSError, ValueError):
            continue
        if "rust" not in languages and _target_contains_rust(root):
            languages.add("rust")
    return languages


def _mode_allows_skill(mode_name: str, skill_name: str) -> bool:
    """检查技能是否属于该模式白名单，避免给 web/pentest 派生无效技能。"""
    try:
        from app.modes import get_mode

        mode_config = get_mode(mode_name)
        return bool(mode_config and mode_config.is_skill_allowed(skill_name))
    except Exception:
        return False


def derive_root_skills(
    targets: Sequence[dict[str, object]] | None = None,
    mode_name: str = "c_project",
) -> list[str]:
    """根据模式与目标语言推导 Root Agent 的初始技能。

    Args:
        targets: 扫描目标列表；本地源码目标会用于语言探测。
        mode_name: 当前模式名称。

    Returns:
        去重后的技能名称列表，至少包含 ROOT_AGENT_SKILL。
    """
    skills = [ROOT_AGENT_SKILL]
    skills.extend(_get_mode_base_skills(mode_name))
    if (
        "rust" in detect_target_languages(targets)
        and _mode_allows_skill(mode_name, RUST_SKILL)
    ):
        skills.append(RUST_SKILL)
    return _stable_dedupe(skills)