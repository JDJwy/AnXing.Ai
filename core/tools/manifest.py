from __future__ import annotations

from typing import Final


FULL_MODE_MODULES: Final[list[str]] = [
    "core.tools.collab.agent_graph.graph_actions",
    "core.tools.collab.work_queue.queue_actions",
    "core.tools.execution.filesystem.filesystem_actions",
    "core.tools.delivery.finalization.finalization_actions",
    "core.tools.knowledge.journal.journal_actions",
    "core.tools.networking.traffic.traffic_actions",
    "core.tools.execution.script.script_actions",
    "core.tools.knowledge.retrieval.retrieval_actions",
    "core.tools.delivery.finding_docs.finding_actions",
    "core.tools.execution.command.command_actions",
    "core.tools.knowledge.cognition.cognition_actions",
]


SANDBOX_MODE_MODULES: Final[list[str]] = [
    "core.tools.execution.filesystem.filesystem_actions",
    "core.tools.networking.traffic.traffic_actions",
    "core.tools.execution.script.script_actions",
    "core.tools.execution.command.command_actions",
]


BROWSER_MODULE: Final[str] = "core.tools.networking.browserkit.navigation_actions"
DISCOVERY_MODULE: Final[str] = "core.tools.networking.discovery.discovery_actions"

TOOL_MODULE_SCHEMAS: Final[dict[str, str]] = {
    "core.tools.collab.agent_graph.graph_actions": "collab/agent_graph/graph_actions_schema.xml",
    "core.tools.collab.work_queue.queue_actions": "collab/work_queue/queue_actions_schema.xml",
    "core.tools.execution.filesystem.filesystem_actions": "execution/filesystem/filesystem_actions_schema.xml",
    "core.tools.delivery.finalization.finalization_actions": "delivery/finalization/finalization_actions_schema.xml",
    "core.tools.knowledge.journal.journal_actions": "knowledge/journal/journal_actions_schema.xml",
    "core.tools.networking.traffic.traffic_actions": "networking/traffic/traffic_actions_schema.xml",
    "core.tools.execution.script.script_actions": "execution/script/script_actions_schema.xml",
    "core.tools.knowledge.retrieval.retrieval_actions": "knowledge/retrieval/retrieval_actions_schema.xml",
    "core.tools.delivery.finding_docs.finding_actions": "delivery/finding_docs/finding_actions_schema.xml",
    "core.tools.execution.command.command_actions": "execution/command/command_actions_schema.xml",
    "core.tools.knowledge.cognition.cognition_actions": "knowledge/cognition/cognition_actions_schema.xml",
    "core.tools.networking.browserkit.navigation_actions": "networking/browserkit/navigation_actions_schema.xml",
    "core.tools.networking.discovery.discovery_actions": "networking/discovery/discovery_actions_schema.xml",
}


def resolve_tool_module_manifest(
    *,
    sandbox_mode: bool,
    disable_browser: bool,
    has_perplexity_api: bool,
) -> list[str]:
    modules = list(SANDBOX_MODE_MODULES if sandbox_mode else FULL_MODE_MODULES)

    if not disable_browser:
        modules.append(BROWSER_MODULE)
    if has_perplexity_api:
        modules.append(DISCOVERY_MODULE)

    return modules
