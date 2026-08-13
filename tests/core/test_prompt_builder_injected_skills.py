from app.specter_sourcecode_engine.models import InjectedSkill, ScanExecutionRequest
from app.specter_sourcecode_engine import execution
from core.ai_gateway.config import LLMConfig
from core.ai_gateway.prompt_builder import render_system_prompt


def test_source_prompt_includes_injected_skill_content() -> None:
    config = LLMConfig(
        model_name="openai/gpt-5",
        scan_mode="c_project",
        skills=["cp_source_auth"],
        inline_skill_contents={"cp_source_auth": "检查鉴权中间件和越权风险。"},
    )

    prompt = render_system_prompt("Root Agent", config)

    assert "cp_source_auth" in prompt
    assert "检查鉴权中间件和越权风险。" in prompt


def test_pentest_prompt_includes_injected_skill_content() -> None:
    config = LLMConfig(
        model_name="openai/gpt-5",
        scan_mode="pentest",
        skills=["cp_pentest_auth"],
        inline_skill_contents={"cp_pentest_auth": "验证会话固定和访问控制绕过。"},
    )

    prompt = render_system_prompt("Root Agent", config)

    assert "cp_pentest_auth" in prompt
    assert "验证会话固定和访问控制绕过。" in prompt


def test_execution_merges_injected_skill_aliases_into_root_agent(monkeypatch, caplog) -> None:
    captured: dict[str, object] = {}

    class FakeAgent:
        def __init__(self, config):
            captured["config"] = config

        async def execute_scan(self, _scan_config):
            return {"success": True}

    monkeypatch.setattr(execution, "SpecterAgent", FakeAgent)
    monkeypatch.setattr(execution, "cleanup_runtime", lambda: None)
    monkeypatch.setattr(execution, "set_global_tracer", lambda _tracer: None)
    monkeypatch.setenv("SPECTER_LLM", "openai/gpt-5")
    caplog.set_level(logging.INFO)
    request = ScanExecutionRequest(
        run_name="skill-injection-test",
        targets_info=[],
        root_skills=["root_agent"],
        injected_skills=[
            InjectedSkill(
                id="SK-SOURCE-001",
                alias="cp_source_auth",
                name="认证授权审计",
                engine_type="source",
                content="检查鉴权中间件和越权风险。",
            )
        ],
    )

    execution.execute_scan_request(request)

    llm_config = captured["config"]["llm_config"]
    assert "cp_source_auth" in llm_config.skills
    assert llm_config.inline_skill_contents == {"cp_source_auth": "检查鉴权中间件和越权风险。"}
    assert "检查鉴权中间件和越权风险。" in caplog.text
import logging
