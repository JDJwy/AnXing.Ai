from __future__ import annotations

import importlib
import sys
import types
from types import SimpleNamespace


def _load_cli_main_module(monkeypatch):
    class FakeLogger:
        def __init__(self) -> None:
            self.records: list[tuple[str, str]] = []

        def info(self, message: str, *args) -> None:
            self.records.append(("info", message % args if args else message))

        def error(self, message: str, *args) -> None:
            self.records.append(("error", message % args if args else message))

        def debug(self, message: str, *args) -> None:
            self.records.append(("debug", message % args if args else message))

    fake_logger = FakeLogger()

    fake_litellm_module = types.ModuleType("litellm")
    fake_litellm_module.in_memory_llm_clients_cache = None

    fake_docker_module = types.ModuleType("docker")
    fake_docker_errors_module = types.ModuleType("docker.errors")

    class FakeDockerException(Exception):
        pass

    fake_docker_errors_module.DockerException = FakeDockerException
    fake_docker_module.errors = fake_docker_errors_module

    fake_app_package = types.ModuleType("app")
    fake_app_package.__path__ = []
    fake_app_config_module = types.ModuleType("app.config")

    class FakeConfig:
        values = {"specter_image": "specter-sandbox-ubuntu:latest"}

        @staticmethod
        def get(name: str) -> str | None:
            return FakeConfig.values.get(name)

    fake_app_config_module.Config = FakeConfig
    fake_app_config_module.apply_saved_config = lambda *args, **kwargs: None
    fake_app_config_module.save_current_config = lambda *args, **kwargs: None

    fake_engine_package = types.ModuleType("app.specter_sourcecode_engine")
    fake_engine_package.__path__ = []
    fake_execution_module = types.ModuleType("app.specter_sourcecode_engine.execution")
    fake_execution_module.build_scan_execution_request = lambda args: args
    fake_execution_module.execute_scan_request = lambda request, **kwargs: None

    fake_cli_utils_module = types.ModuleType("cli.utils")
    fake_cli_utils_module.assign_workspace_subdirs = lambda *args, **kwargs: None
    fake_cli_utils_module.check_docker_connection = lambda *args, **kwargs: None
    fake_cli_utils_module.clone_repository = lambda *args, **kwargs: None
    fake_cli_utils_module.collect_local_sources = lambda *args, **kwargs: []
    fake_cli_utils_module.generate_run_name = lambda *args, **kwargs: "run-1"
    fake_cli_utils_module.image_exists = lambda *args, **kwargs: False
    fake_cli_utils_module.infer_target_type = lambda *args, **kwargs: "repo"
    fake_cli_utils_module.rewrite_localhost_targets = lambda *args, **kwargs: None
    fake_cli_utils_module.validate_config_file = lambda *args, **kwargs: None
    fake_cli_utils_module.validate_llm_response = lambda *args, **kwargs: None

    fake_ai_gateway_client_module = types.ModuleType("core.ai_gateway.client")
    fake_ai_gateway_client_module.MODE_NON_STREAM = "non_stream"
    fake_ai_gateway_client_module.MODE_STREAM = "stream"
    fake_ai_gateway_client_module.call_llm_completion = lambda *args, **kwargs: None
    fake_ai_gateway_client_module.describe_exception_briefly = lambda exc: str(exc)
    fake_ai_gateway_client_module.set_completion_mode = lambda *args, **kwargs: None

    fake_docker_runtime_module = types.ModuleType("core.sandbox.docker_runtime")
    fake_docker_runtime_module.HOST_GATEWAY_HOSTNAME = "host.docker.internal"

    fake_ops_signal_module = types.ModuleType("core.ops_signal")
    fake_ops_signal_module.posthog = object()

    fake_scan_journal_module = types.ModuleType("core.ops_signal.scan_journal")
    fake_scan_journal_module.get_global_tracer = lambda: None

    fake_logging_module = types.ModuleType("core.foundation.logging")
    fake_logging_module.get_logger = lambda name: fake_logger
    fake_logging_module.setup_logging = lambda *args, **kwargs: None

    monkeypatch.setitem(sys.modules, "litellm", fake_litellm_module)
    monkeypatch.setitem(sys.modules, "docker", fake_docker_module)
    monkeypatch.setitem(sys.modules, "docker.errors", fake_docker_errors_module)
    monkeypatch.setitem(sys.modules, "app", fake_app_package)
    monkeypatch.setitem(sys.modules, "app.config", fake_app_config_module)
    monkeypatch.setitem(sys.modules, "app.specter_sourcecode_engine", fake_engine_package)
    monkeypatch.setitem(
        sys.modules,
        "app.specter_sourcecode_engine.execution",
        fake_execution_module,
    )
    monkeypatch.setitem(sys.modules, "cli.utils", fake_cli_utils_module)
    monkeypatch.setitem(sys.modules, "core.ai_gateway.client", fake_ai_gateway_client_module)
    monkeypatch.setitem(sys.modules, "core.sandbox.docker_runtime", fake_docker_runtime_module)
    monkeypatch.setitem(sys.modules, "core.ops_signal", fake_ops_signal_module)
    monkeypatch.setitem(sys.modules, "core.ops_signal.scan_journal", fake_scan_journal_module)
    monkeypatch.setitem(sys.modules, "core.foundation.logging", fake_logging_module)
    sys.modules.pop("cli.main", None)
    module = importlib.import_module("cli.main")
    return module, fake_logger


def test_execute_scan_request_accepts_external_tracer_and_max_iterations(monkeypatch) -> None:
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
    sys.modules.pop("app.specter_sourcecode_engine.execution", None)
    sys.modules.pop("app.specter_sourcecode_engine", None)
    execution_module = importlib.import_module("app.specter_sourcecode_engine.execution")

    monkeypatch.setattr(execution_module.atexit, "register", lambda func: None)
    monkeypatch.setattr(
        execution_module.signal,
        "signal",
        lambda sig, handler: signal_calls.append((sig, handler)),
    )

    tracer = FakeTracer("run-1")
    tracer.vulnerability_found_callback = callback_reports.append
    request = execution_module.ScanExecutionRequest(
        run_name="run-1",
        scan_mode="standard",
        targets_info=[],
        instruction="",
        max_iterations=123,
        disable_rag_progress=True,
    )

    execution_module.execute_scan_request(
        request,
        tracer=tracer,
        install_signal_handlers=False,
    )
    assert callable(tracer.vulnerability_found_callback)
    tracer.vulnerability_found_callback({"id": "vuln-1"})

    assert captured_agent_config["max_iterations"] == 123
    assert signal_calls == []
    assert tracer.scan_config["max_iterations"] == 123
    assert callback_reports == [{"id": "vuln-1"}]


def test_run_cli_delegates_to_shared_entrypoint(monkeypatch) -> None:
    fake_execution_module = types.ModuleType("app.specter_sourcecode_engine.execution")
    captured: dict[str, object] = {}

    def fake_build_scan_execution_request(args):
        captured["args"] = args
        return "request-object"

    def fake_execute_scan_request(request, *, tracer, install_signal_handlers):
        captured["request"] = request
        captured["tracer"] = tracer
        captured["install_signal_handlers"] = install_signal_handlers

    fake_execution_module.build_scan_execution_request = fake_build_scan_execution_request
    fake_execution_module.execute_scan_request = fake_execute_scan_request

    fake_scan_journal_module = types.ModuleType("core.ops_signal.scan_journal")
    fake_scan_journal_module.Tracer = object

    monkeypatch.setitem(
        sys.modules,
        "app.specter_sourcecode_engine.execution",
        fake_execution_module,
    )
    monkeypatch.setitem(sys.modules, "core.ops_signal.scan_journal", fake_scan_journal_module)
    sys.modules.pop("cli.cli", None)
    cli_module = importlib.import_module("cli.cli")

    args = SimpleNamespace(run_name="run-1")
    tracer = object()
    cli_module.run_cli(args, tracer=tracer, install_signal_handlers=False)

    assert captured["args"] is args
    assert captured["request"] == "request-object"
    assert captured["tracer"] is tracer
    assert captured["install_signal_handlers"] is False


def test_prepare_docker_image_logs_failed_go_install_output(monkeypatch, tmp_path) -> None:
    cli_main_module, fake_logger = _load_cli_main_module(monkeypatch)

    docker_dir = tmp_path / "docker"
    docker_dir.mkdir()
    (docker_dir / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")

    class FakeAPI:
        @staticmethod
        def build(**kwargs):
            yield {"stream": "Step 15/59 : RUN go install github.com/projectdiscovery/httpx/cmd/httpx@latest"}
            yield {"stream": "go: downloading github.com/projectdiscovery/httpx v1.7.1"}
            yield {"stream": "internal/buildcfg: undefined: slices.Sort"}
            yield {
                "error": "The command '/bin/sh -c go install github.com/projectdiscovery/httpx/cmd/httpx@latest' returned a non-zero code: 1"
            }

    class FakeClient:
        api = FakeAPI()

    monkeypatch.setattr(cli_main_module, "ROOT_DIR", tmp_path)
    monkeypatch.setattr(cli_main_module, "check_docker_connection", lambda: FakeClient())
    monkeypatch.setattr(cli_main_module, "image_exists", lambda client, image_name: False)

    try:
        cli_main_module.prepare_docker_image()
    except SystemExit as exc:
        assert exc.code == 1
    else:
        raise AssertionError("prepare_docker_image 应在镜像构建失败时退出")

    error_messages = [message for level, message in fake_logger.records if level == "error"]
    assert error_messages
    assert "失败步骤=15/59 RUN go install github.com/projectdiscovery/httpx/cmd/httpx@latest" in error_messages[-1]
    assert "步骤输出=go: downloading github.com/projectdiscovery/httpx v1.7.1 || internal/buildcfg: undefined: slices.Sort" in error_messages[-1]
