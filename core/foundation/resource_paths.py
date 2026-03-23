import sys
from pathlib import Path


def _project_root() -> Path:
    frozen_base = getattr(sys, "_MEIPASS", None)
    if frozen_base:
        frozen_root = Path(frozen_base)
        if frozen_root.exists():
            return frozen_root

    current = Path(__file__).resolve()
    for candidate in [current, *current.parents]:
        if (
            (candidate / "pyproject.toml").exists()
            and (candidate / "app").exists()
            and (candidate / "core").exists()
        ):
            return candidate

    return current.parents[3]


def get_specter_resource_path(*parts: str) -> Path:
    root = _project_root()
    if not parts:
        return root

    head = parts[0]
    tail = parts[1:]

    if head == "agents":
        prompt_root = root / "app" / "prompts"
        agent_dir = prompt_root / "agents" / Path(*tail)
        if agent_dir.exists():
            return agent_dir
        direct_agent_dir = prompt_root / Path(*tail)
        if direct_agent_dir.exists():
            return direct_agent_dir
        return prompt_root

    if head == "skills":
        return (root / "app" / "skills").joinpath(*tail)

    if head == "tools":
        return (root / "core" / "capability_hub").joinpath(*tail)

    return root.joinpath(*parts)
