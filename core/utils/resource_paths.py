from pathlib import Path


def get_specter_resource_path(*parts: str) -> Path:
    root = Path(__file__).resolve().parents[2]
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
        if prompt_root.exists():
            return prompt_root

    if head == "skills":
        return (root / "app" / "skills").joinpath(*tail)

    if head == "tools":
        return (root / "core" / "tools").joinpath(*tail)
    return root.joinpath(*parts)
