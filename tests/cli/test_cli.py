from __future__ import annotations

import importlib
import sys
import types
from types import SimpleNamespace


def test_run_cli_accepts_external_tracer_and_max_iterations(monkeypatch) -> None:
    captured_agent_config: dict[str, object] = {}
    signal_calls: list[tuple[int, object]] = []
    callback_reports: list[dict] = []
    global_tracer_holder: dict[str, object] = {}

    class FakeTracer:
        def __init__(self, run_name: str | None = None) -> None:
            self.run_name = run_name
            self.scan_config = None
            self.vulnerability_found_callback = None
            self.final_scan_result = None
            self.last_llm_tool_calls = None
            self.last_tool_results = None

        def set_scan_config(self, config: dict[str, object]) -> None:
            self.scan_config = config

        def cleanup(self) -> None:
            return None

    class FakeSpecterAgent:
        def __init__(self, config: dict[str, object]) -> None:
            captured_agent_config.update(config)

        async def execute_scan(self, scan_config: dict[str, object]) -> dict[str, object]:
            return {"success": True, "scan_config": scan_config}

    class FakeLLMConfig:
        def __init__(self, scan_mode: str) -> None:
            self.scan_mode = scan_mode
            self.model_name = "fake-model"

    fake_console_module = types.ModuleType("rich.console")
    fake_console_module.Console = type("Console", (), {})
    fake_progress_module = types.ModuleType("rich.progress")
    fake_progress_module.BarColumn = type("BarColumn", (), {})
    fake_progress_module.SpinnerColumn = type("SpinnerColumn", (), {})
    fake_progress_module.TaskProgressColumn = type("TaskProgressColumn", (), {})
    fake_progress_module.TextColumn = type("TextColumn", (), {})

    class FakeProgress:
        def __init__(self, *args, **kwargs) -> None:
            self._next_task_id = 1

        def start(self) -> None:
            return None

        def stop(self) -> None:
            return None

        def add_task(self, description: str, total: int) -> int:
            task_id = self._next_task_id
            self._next_task_id += 1
            return task_id

        def update(self, task_id: int, **kwargs) -> None:
            return None

    fake_progress_module.Progress = FakeProgress

    fake_agents_module = types.ModuleType("app.agents")
    fake_agents_module.SpecterAgent = FakeSpecterAgent

    fake_app_config_module = types.ModuleType("app.config")

    class FakeConfig:
        @staticmethod
        def get(name: str) -> str | None:
            return None

    fake_app_config_module.Config = FakeConfig

    fake_llm_config_module = types.ModuleType("core.ai_gateway.config")
    fake_llm_config_module.LLMConfig = FakeLLMConfig

    fake_rag_module = types.ModuleType("core.rag")

    async def fake_build_scan_rag(**kwargs) -> dict[str, object]:
        return {"enabled": True}

    fake_rag_module.build_scan_rag = fake_build_scan_rag

    fake_scan_journal_module = types.ModuleType("core.ops_signal.scan_journal")
    fake_scan_journal_module.Tracer = FakeTracer
    fake_scan_journal_module.get_global_tracer = lambda: global_tracer_holder.get("tracer")
    fake_scan_journal_module.set_global_tracer = lambda tracer: global_tracer_holder.update(
        {"tracer": tracer}
    )

    monkeypatch.setitem(sys.modules, "rich.console", fake_console_module)
    monkeypatch.setitem(sys.modules, "rich.progress", fake_progress_module)
    monkeypatch.setitem(sys.modules, "app.agents", fake_agents_module)
    monkeypatch.setitem(sys.modules, "app.config", fake_app_config_module)
    monkeypatch.setitem(sys.modules, "core.ai_gateway.config", fake_llm_config_module)
    monkeypatch.setitem(sys.modules, "core.rag", fake_rag_module)
    monkeypatch.setitem(sys.modules, "core.ops_signal.scan_journal", fake_scan_journal_module)
    sys.modules.pop("cli.cli", None)
    cli_module = importlib.import_module("cli.cli")

    monkeypatch.setattr(cli_module.atexit, "register", lambda func: None)
    monkeypatch.setattr(cli_module.signal, "signal", lambda sig, handler: signal_calls.append((sig, handler)))

    tracer = FakeTracer("run-1")
    tracer.vulnerability_found_callback = callback_reports.append
    args = SimpleNamespace(
        run_name="run-1",
        scan_mode="standard",
        targets_info=[],
        instruction="",
        max_iterations=123,
        disable_rag_progress=True,
    )

    cli_module.run_cli(args, tracer=tracer, install_signal_handlers=False)
    assert callable(tracer.vulnerability_found_callback)
    tracer.vulnerability_found_callback({"id": "vuln-1"})

    assert captured_agent_config["max_iterations"] == 123
    assert signal_calls == []
    assert tracer.scan_config["max_iterations"] == 123
    assert callback_reports == [{"id": "vuln-1"}]
