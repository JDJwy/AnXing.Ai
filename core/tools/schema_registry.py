import os
from pathlib import Path

from core.common.utils.resource_paths import get_specter_resource_path

from .manifest import TOOL_MODULE_SCHEMAS


LEGACY_MODULE_SCHEMAS: dict[str, str] = {
    "core.tools.agent_mesh.mesh_actions": "collab/agent_graph/graph_actions_schema.xml",
    "core.tools.task_queue.task_ops": "collab/work_queue/queue_actions_schema.xml",
    "core.tools.text_editor.edit_ops": "execution/filesystem/filesystem_actions_schema.xml",
    "core.tools.completion.completion_ops": "delivery/finalization/finalization_actions_schema.xml",
    "core.tools.notebook.notes_ops": "knowledge/journal/journal_actions_schema.xml",
    "core.tools.traffic_proxy.proxy_ops": "networking/traffic/traffic_actions_schema.xml",
    "core.tools.py_runtime.python_ops": "execution/script/script_actions_schema.xml",
    "core.tools.rag.rag_actions": "knowledge/retrieval/retrieval_actions_schema.xml",
    "core.tools.issue_report.report_ops": "delivery/finding_docs/finding_actions_schema.xml",
    "core.tools.shell_exec.terminal_ops": "execution/command/command_actions_schema.xml",
    "core.tools.reasoning.reasoning_ops": "knowledge/cognition/cognition_actions_schema.xml",
    "core.tools.web_client.browser_ops": "networking/browserkit/navigation_actions_schema.xml",
    "core.tools.net_search.search_ops": "networking/discovery/discovery_actions_schema.xml",
}


def _env_enabled(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _from_relative_path(relative_path: str) -> Path:
    return get_specter_resource_path("tools", *relative_path.split("/"))


def _infer_schema_path_by_filename(module_name: str) -> Path | None:
    if ".tools." not in module_name:
        return None

    tail = module_name.split(".tools.", 1)[1]
    parts = tail.split(".")
    if len(parts) < 2:
        return None

    folder_parts = parts[:-1]
    schema_file = f"{parts[-1]}_schema.xml"
    return get_specter_resource_path("tools", *folder_parts, schema_file)


def get_schema_path_for_module(module_name: str) -> Path | None:
    if relative := TOOL_MODULE_SCHEMAS.get(module_name):
        return _from_relative_path(relative)

    if _env_enabled("SPECTER_ENABLE_LEGACY_SCHEMA_MAPPING", True):
        if relative := LEGACY_MODULE_SCHEMAS.get(module_name):
            return _from_relative_path(relative)

    if _env_enabled("SPECTER_ENABLE_SCHEMA_FILENAME_FALLBACK", True):
        return _infer_schema_path_by_filename(module_name)

    return None
