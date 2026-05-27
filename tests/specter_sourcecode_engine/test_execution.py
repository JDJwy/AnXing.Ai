from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.specter_sourcecode_engine.execution import ScanExecutionFailedError, execute_scan_request
from app.specter_sourcecode_engine.models import ScanExecutionRequest


class RecordingTracer:
    def __init__(self) -> None:
        self.scan_config: dict | None = None
        self.vulnerability_found_callback = None
        self.final_scan_result = "# done"
        self.last_llm_tool_calls = None
        self.last_tool_results = None
        self.stages: list[tuple[str, dict]] = []
        self.progress_logs: list[dict] = []
        self.cleaned = False
        self.saved_mark_complete: list[bool] = []

    def set_scan_config(self, config: dict) -> None:
        self.scan_config = config

    def notify_stage(self, stage: str, payload: dict) -> None:
        self.stages.append((stage, payload))

    def emit_progress_log(self, **payload) -> None:
        self.progress_logs.append(payload)

    def cleanup(self) -> None:
        self.cleaned = True

    def save_run_data(self, mark_complete: bool = False) -> None:
        self.saved_mark_complete.append(mark_complete)


def test_execute_scan_request_runs_agent_and_builds_rag(monkeypatch) -> None:
    request = ScanExecutionRequest(
        run_name="exec-1",
        targets_info=[
            {
                "type": "local_code",
                "details": {
                    "target_path": "/tmp/source",
                    "workspace_subdir": "source",
                },
                "original": "/tmp/source",
            }
        ],
        scan_mode="standard",
        instruction="Focus on auth",
        local_sources=[
            {
                "source_path": "/tmp/source",
                "workspace_subdir": "source",
            }
        ],
        root_skills=["root_agent", "owasp_router"],
        max_iterations=42,
        non_interactive=True,
    )
    tracer = RecordingTracer()
    captured: dict[str, object] = {}

    def fake_config_get(name: str) -> str | None:
        values = {
            "specter_preserve_sandbox_container": "true",
            "rag_auto_index": "true",
            "rag_build_mode": "force",
        }
        return values.get(name)

    async def fake_build_scan_rag(**kwargs):
        captured["rag_kwargs"] = kwargs
        progress_callback = kwargs.get("progress_callback")
        if callable(progress_callback):
            progress_callback(
                SimpleNamespace(
                    processed_files=1,
                    total_files=2,
                    current_file="src/main.py",
                    total_chunks=12,
                )
            )
        embedding_progress_callback = kwargs.get("embedding_progress_callback")
        if callable(embedding_progress_callback):
            embedding_progress_callback(6, 12)
        storage_progress_callback = kwargs.get("storage_progress_callback")
        if callable(storage_progress_callback):
            storage_progress_callback(12, 12)
        return {
            "enabled": True,
            "indexed_files": 3,
            "indexed_chunks": 7,
            "collection_name": "scan_exec_1",
            "embedding_provider": "openai",
            "embedding_model": "text-embedding-3-large",
            "embedding_mode": "remote",
            "rag_health_status": "healthy",
            "rag_policy": "rag_first",
            "workspace_roots": ["/workspace/source"],
        }

    class FakeLLMConfig:
        def __init__(self, *, scan_mode: str, skills: list[str]) -> None:
            captured["scan_mode"] = scan_mode
            captured["root_skills"] = skills

    class FakeSpecterAgent:
        def __init__(self, config: dict) -> None:
            captured["agent_config"] = config

        async def execute_scan(self, scan_config: dict) -> dict:
            captured["scan_config"] = scan_config
            return {"success": True}

    monkeypatch.setattr("app.specter_sourcecode_engine.execution.Config.get", fake_config_get)
    monkeypatch.setattr("app.specter_sourcecode_engine.execution.LLMConfig", FakeLLMConfig)
    monkeypatch.setattr("app.specter_sourcecode_engine.execution.SpecterAgent", FakeSpecterAgent)
    monkeypatch.setattr("app.specter_sourcecode_engine.execution.build_scan_rag", fake_build_scan_rag)
    monkeypatch.setattr(
        "app.specter_sourcecode_engine.execution.set_global_tracer",
        lambda current: captured.setdefault("global_tracer", current),
    )
    monkeypatch.setattr(
        "app.specter_sourcecode_engine.execution.cleanup_runtime",
        lambda: captured.setdefault("cleanup_runtime", True),
    )

    execute_scan_request(request, tracer=tracer)

    assert captured["scan_mode"] == "standard"
    assert captured["root_skills"] == ["root_agent", "owasp_router"]
    assert captured["agent_config"]["max_iterations"] == 42
    assert captured["agent_config"]["local_sources"] == request.local_sources
    assert captured["scan_config"]["scan_id"] == "exec-1"
    assert captured["scan_config"]["rag_summary"]["enabled"] is True
    assert captured["rag_kwargs"]["build_mode"] == "force"
    assert callable(captured["rag_kwargs"]["progress_callback"])
    assert callable(captured["rag_kwargs"]["embedding_progress_callback"])
    assert callable(captured["rag_kwargs"]["storage_progress_callback"])
    progress_codes = {item.get("code") for item in tracer.progress_logs}
    assert "rag_indexing_progress" in progress_codes
    assert "rag_embedding_progress" in progress_codes
    assert "rag_storage_progress" in progress_codes
    assert tracer.scan_config["rag_summary"]["collection_name"] == "scan_exec_1"
    assert ("building_rag", {"message": "开始构建 AST RAG 知识库", "source_count": 1, "build_mode": "force"}) in tracer.stages
    assert ("running_scan", {"message": "开始执行扫描任务"}) in tracer.stages
    assert tracer.cleaned is True
    assert captured["cleanup_runtime"] is True


def test_emit_rag_summary_log_uses_lexical_fallback_message(monkeypatch) -> None:
    from app.specter_sourcecode_engine import execution as execution_module

    class ProgressTracer:
        def __init__(self) -> None:
            self.logs: list[dict] = []

        def emit_progress_log(self, **payload) -> None:
            self.logs.append(payload)

    monkeypatch.setattr(
        "app.specter_sourcecode_engine.execution.Config.get",
        lambda name: "0.25" if name == "rag_embed_fail_threshold" else None,
    )

    tracer = ProgressTracer()
    execution_module._emit_rag_summary_log(
        tracer=tracer,
        rag_summary={
            "enabled": True,
            "rag_backend": "lexical",
            "rag_health_status": "pending_smoke",
            "rag_policy": "prefer_non_rag_after_cross_check",
            "indexed_files": 0,
            "indexed_chunks": 1934,
            "embedding_failure_rate": 0.259,
            "embedding_failed_chunks": 500,
        },
    )

    assert tracer.logs
    assert tracer.logs[-1]["code"] == "rag_degraded"


def test_execute_scan_request_can_preserve_runtime_after_success(monkeypatch) -> None:
    request = ScanExecutionRequest(
        run_name="exec-preserve",
        targets_info=[],
        scan_mode="standard",
        max_iterations=5,
        non_interactive=True,
    )
    tracer = RecordingTracer()
    captured: dict[str, object] = {}

    class FakeLLMConfig:
        def __init__(self, *, scan_mode: str, skills: list[str]) -> None:
            captured["scan_mode"] = scan_mode
            captured["root_skills"] = skills

    class FakeSpecterAgent:
        def __init__(self, config: dict) -> None:
            captured["agent_config"] = config

        async def execute_scan(self, scan_config: dict) -> dict:
            captured["scan_config"] = scan_config
            return {"success": True}

    monkeypatch.setattr("app.specter_sourcecode_engine.execution.Config.get", lambda _name: None)
    monkeypatch.setattr("app.specter_sourcecode_engine.execution.LLMConfig", FakeLLMConfig)
    monkeypatch.setattr("app.specter_sourcecode_engine.execution.SpecterAgent", FakeSpecterAgent)
    monkeypatch.setattr(
        "app.specter_sourcecode_engine.execution.set_global_tracer",
        lambda current: captured.setdefault("global_tracer", current),
    )
    monkeypatch.setattr(
        "app.specter_sourcecode_engine.execution.cleanup_runtime",
        lambda: captured.setdefault("cleanup_runtime", True),
    )

    execute_scan_request(request, tracer=tracer, preserve_runtime=True)

    assert tracer.saved_mark_complete == [True]
    assert tracer.cleaned is False
    assert "cleanup_runtime" not in captured


def test_execute_scan_request_rejects_success_without_finish_scan(monkeypatch) -> None:
    request = ScanExecutionRequest(
        run_name="exec-no-finish",
        targets_info=[],
        scan_mode="standard",
        max_iterations=5,
        non_interactive=True,
    )
    tracer = RecordingTracer()
    tracer.final_scan_result = None
    captured: dict[str, object] = {}

    class FakeLLMConfig:
        def __init__(self, *, scan_mode: str, skills: list[str]) -> None:
            captured["scan_mode"] = scan_mode
            captured["root_skills"] = skills

    class FakeSpecterAgent:
        def __init__(self, config: dict) -> None:
            captured["agent_config"] = config

        async def execute_scan(self, scan_config: dict) -> dict:
            captured["scan_config"] = scan_config
            return {"success": True}

    monkeypatch.setattr("app.specter_sourcecode_engine.execution.Config.get", lambda _name: None)
    monkeypatch.setattr("app.specter_sourcecode_engine.execution.LLMConfig", FakeLLMConfig)
    monkeypatch.setattr("app.specter_sourcecode_engine.execution.SpecterAgent", FakeSpecterAgent)
    monkeypatch.setattr(
        "app.specter_sourcecode_engine.execution.set_global_tracer",
        lambda current: captured.setdefault("global_tracer", current),
    )
    monkeypatch.setattr(
        "app.specter_sourcecode_engine.execution.cleanup_runtime",
        lambda: captured.setdefault("cleanup_runtime", True),
    )

    with pytest.raises(ScanExecutionFailedError, match="finish_scan"):
        execute_scan_request(request, tracer=tracer, preserve_runtime=True)

    assert tracer.saved_mark_complete == []
    assert tracer.cleaned is True
    assert captured["cleanup_runtime"] is True


def test_emit_rag_file_progress_only_emits_first_and_last_file() -> None:
    from app.specter_sourcecode_engine import execution as execution_module

    class ProgressTracer:
        def __init__(self) -> None:
            self.logs: list[dict] = []

        def emit_progress_log(self, **payload) -> None:
            self.logs.append(payload)

    tracer = ProgressTracer()
    state: dict[str, int] = {}
    total_files = 133

    execution_module._emit_rag_file_progress(
        tracer=tracer,
        progress=SimpleNamespace(
            processed_files=1,
            total_files=total_files,
            current_file="/workspace/source/first.py",
            total_chunks=10,
        ),
        state=state,
    )
    execution_module._emit_rag_file_progress(
        tracer=tracer,
        progress=SimpleNamespace(
            processed_files=6,
            total_files=total_files,
            current_file="/workspace/source/middle.py",
            total_chunks=20,
        ),
        state=state,
    )
    execution_module._emit_rag_file_progress(
        tracer=tracer,
        progress=SimpleNamespace(
            processed_files=133,
            total_files=total_files,
            current_file="/workspace/source/last.py",
            total_chunks=30,
        ),
        state=state,
    )

    assert len(tracer.logs) == 2
    assert tracer.logs[0]["message"] == "RAG 索引进度：已处理源码文件 1/133，当前文件 /workspace/source/first.py"
    assert tracer.logs[1]["message"] == "RAG 索引进度：已处理源码文件 133/133，当前文件 /workspace/source/last.py"
    assert tracer.logs[0]["meta"]["processed_files"] == 1
    assert tracer.logs[1]["meta"]["processed_files"] == 133


def test_emit_rag_summary_log_uses_updated_degraded_copy_for_vector_mode() -> None:
    from app.specter_sourcecode_engine import execution as execution_module

    class ProgressTracer:
        def __init__(self) -> None:
            self.logs: list[dict] = []

        def emit_progress_log(self, **payload) -> None:
            self.logs.append(payload)

    tracer = ProgressTracer()
    execution_module._emit_rag_summary_log(
        tracer=tracer,
        rag_summary={
            "enabled": True,
            "rag_backend": "vector",
            "rag_health_status": "degraded",
            "rag_policy": "prefer_cross_check",
            "indexed_files": 133,
            "indexed_chunks": 0,
            "embedding_failure_rate": 0.0,
            "embedding_failed_chunks": 0,
        },
    )

    assert tracer.logs[-1]["code"] == "rag_degraded"
    assert (
        tracer.logs[-1]["message"]
        == "RAG 可用质量需要模型调用工具验证：本次将使用 RAG+源码直查交叉验证。已索引 133 个文件 / 0 个片段。"
    )


def test_emit_scan_mode_log_for_vector_degraded() -> None:
    from app.specter_sourcecode_engine import execution as execution_module

    class ProgressTracer:
        def __init__(self) -> None:
            self.logs: list[dict] = []

        def emit_progress_log(self, **payload) -> None:
            self.logs.append(payload)

    tracer = ProgressTracer()
    execution_module._emit_scan_retrieval_mode_log(
        tracer=tracer,
        rag_summary={
            "enabled": True,
            "rag_health_status": "degraded",
            "rag_backend": "vector",
        },
        has_local_sources=True,
    )

    assert tracer.logs[-1]["message"] == "本次扫描模式：RAG+源码直查（交叉验证）"
    assert tracer.logs[-1]["code"] == "scan_mode_hybrid_cross_check"


def test_emit_scan_mode_log_for_lexical_degraded() -> None:
    from app.specter_sourcecode_engine import execution as execution_module

    class ProgressTracer:
        def __init__(self) -> None:
            self.logs: list[dict] = []

        def emit_progress_log(self, **payload) -> None:
            self.logs.append(payload)

    tracer = ProgressTracer()
    execution_module._emit_scan_retrieval_mode_log(
        tracer=tracer,
        rag_summary={
            "enabled": True,
            "rag_health_status": "pending_smoke",
            "rag_backend": "lexical",
        },
        has_local_sources=True,
    )

    assert tracer.logs[-1]["message"] == "本次扫描模式：词法检索（BM25-like）+源码直查（交叉验证）"
    assert tracer.logs[-1]["code"] == "scan_mode_lexical_cross_check"


def test_emit_scan_mode_log_for_disabled() -> None:
    from app.specter_sourcecode_engine import execution as execution_module

    class ProgressTracer:
        def __init__(self) -> None:
            self.logs: list[dict] = []

        def emit_progress_log(self, **payload) -> None:
            self.logs.append(payload)

    tracer = ProgressTracer()
    execution_module._emit_scan_retrieval_mode_log(
        tracer=tracer,
        rag_summary={
            "enabled": False,
            "reason": "vector_or_smoke_failed",
        },
        has_local_sources=True,
    )

    assert tracer.logs[-1]["message"] == "本次扫描模式：源码直查（RAG不可用）"
    assert tracer.logs[-1]["code"] == "scan_mode_source_only_vector_or_smoke_failed"
