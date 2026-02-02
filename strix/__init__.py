from __future__ import annotations

import importlib
import sys
from pathlib import Path


_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.append(str(_ROOT))


_PACKAGE_ALIASES = {
    "config": "app.config",
    "runtime": "core.sandbox",
    "utils": "core.utils",
    "tools": "core.tools",
    "llm": "core.llm",
    "agents": "app.agents",
    "interface": "cli",
}

for alias, target in _PACKAGE_ALIASES.items():
    module_key = f"{__name__}.{alias}"
    if module_key not in sys.modules:
        sys.modules[module_key] = importlib.import_module(target)
