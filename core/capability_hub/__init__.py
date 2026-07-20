import os
from importlib import import_module

from app.config import Config

from .manifest import resolve_tool_module_manifest
from .invocation_runner import (
    execute_tool,
    execute_tool_invocation,
    execute_tool_with_validation,
    extract_screenshot_from_result,
    process_tool_invocations,
    remove_screenshot_from_result,
    validate_tool_availability,
)
from .capability_registry import (
    ImplementedInClientSideOnlyError,
    get_openai_tools_format,
    get_tool_by_name,
    get_tool_names,
    needs_agent_state,
    register_tool,
    tools,
)


SANDBOX_MODE = os.getenv("SPECTER_SANDBOX_MODE", "false").lower() == "true"

HAS_PERPLEXITY_API = bool(Config.get("perplexity_api_key"))

DISABLE_BROWSER = (Config.get("specter_disable_browser") or "false").lower() == "true"

LOADED_TOOL_MODULES = resolve_tool_module_manifest(
    sandbox_mode=SANDBOX_MODE,
    disable_browser=DISABLE_BROWSER,
    has_perplexity_api=HAS_PERPLEXITY_API,
)
_loaded_exports: list[str] = []

for module_path in LOADED_TOOL_MODULES:
    module = import_module(module_path)
    module_exports = getattr(module, "__all__", None)
    if not module_exports:
        continue
    for export_name in module_exports:
        globals()[export_name] = getattr(module, export_name)
    _loaded_exports.extend(module_exports)

__all__ = [
    "ImplementedInClientSideOnlyError",
    "LOADED_TOOL_MODULES",
    "execute_tool",
    "execute_tool_invocation",
    "execute_tool_with_validation",
    "extract_screenshot_from_result",
    "get_openai_tools_format",
    "get_tool_by_name",
    "get_tool_names",
    "needs_agent_state",
    "process_tool_invocations",
    "register_tool",
    "remove_screenshot_from_result",
    "tools",
    "validate_tool_availability",
]
__all__.extend(name for name in _loaded_exports if name not in __all__)
