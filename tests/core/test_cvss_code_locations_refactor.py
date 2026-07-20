"""测试 create_vulnerability_report 工具的 CVSS 拆分和 code_locations JSON 格式改造。

覆盖范围：
1. XML → JSON Schema 转换：验证 CVSS 参数有 enum 约束、code_locations 有嵌套结构
2. 新格式调用：使用 8 个独立 CVSS 字段 + JSON 数组 code_locations
3. 向后兼容：使用旧 XML 格式的 code_locations 仍能正常工作
4. arg_transformer 的 JSON 数组转换
5. 现有功能无回归
"""
from __future__ import annotations

import json
import os
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

# ---------------------------------------------------------------------------
# 在导入 capability_hub 之前，设置环境变量避免沙箱模式影响工具注册
# ---------------------------------------------------------------------------
os.environ.setdefault("SPECTER_SANDBOX_MODE", "false")


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _ensure_tools_registered():
    """确保工具已注册。由于模块 import 只执行一次，clear_registry 后需要重新注册。

    策略：不在每个测试前清空注册表，而是确保工具已注册即可。
    对于需要干净状态的测试，单独处理。
    """
    from core.capability_hub.capability_registry import get_tool_names, tools, _tools_by_name, _tool_param_schemas

    if "create_vulnerability_report" not in get_tool_names():
        # 重新导入以触发 register_tool 装饰器
        # 由于 Python 模块缓存，需要强制重新加载
        import importlib
        import core.capability_hub.delivery.finding_docs.finding_actions as fa_mod
        importlib.reload(fa_mod)

    yield


def _register_finding_actions():
    """确保 finding_actions 模块的工具已注册。"""
    from core.capability_hub.capability_registry import get_tool_names
    if "create_vulnerability_report" not in get_tool_names():
        import importlib
        import core.capability_hub.delivery.finding_docs.finding_actions as fa_mod
        importlib.reload(fa_mod)
    from core.capability_hub.delivery.finding_docs.finding_actions import create_vulnerability_report
    return create_vulnerability_report


# ---------------------------------------------------------------------------
# 1. XML → JSON Schema 转换测试
# ---------------------------------------------------------------------------

class TestOpenAIToolsFormat:
    """验证 get_openai_tools_format() 输出的 JSON Schema 结构。"""

    def test_cvss_params_have_enum_constraints(self):
        """CVSS 8 个参数在 JSON Schema 中必须有 enum 约束。"""
        _register_finding_actions()
        from core.capability_hub.capability_registry import get_openai_tools_format

        tools_spec = get_openai_tools_format()
        vuln_tool = next(t for t in tools_spec if t["function"]["name"] == "create_vulnerability_report")
        props = vuln_tool["function"]["parameters"]["properties"]

        # 验证 8 个 CVSS 参数都有 enum
        cvss_params = [
            "attack_vector", "attack_complexity", "privileges_required",
            "user_interaction", "scope", "confidentiality", "integrity", "availability",
        ]
        for param in cvss_params:
            assert param in props, f"CVSS 参数 {param} 不在 properties 中"
            assert "enum" in props[param], f"CVSS 参数 {param} 缺少 enum 约束"
            assert isinstance(props[param]["enum"], list)
            assert len(props[param]["enum"]) > 0

        # 验证具体的枚举值
        assert props["attack_vector"]["enum"] == ["N", "A", "L", "P"]
        assert props["attack_complexity"]["enum"] == ["L", "H"]
        assert props["privileges_required"]["enum"] == ["N", "L", "H"]
        assert props["user_interaction"]["enum"] == ["N", "R"]
        assert props["scope"]["enum"] == ["U", "C"]
        assert props["confidentiality"]["enum"] == ["N", "L", "H"]
        assert props["integrity"]["enum"] == ["N", "L", "H"]
        assert props["availability"]["enum"] == ["N", "L", "H"]

    def test_cvss_params_are_required(self):
        """CVSS 8 个参数必须在 required 列表中。"""
        _register_finding_actions()
        from core.capability_hub.capability_registry import get_openai_tools_format

        tools_spec = get_openai_tools_format()
        vuln_tool = next(t for t in tools_spec if t["function"]["name"] == "create_vulnerability_report")
        required = vuln_tool["function"]["parameters"]["required"]

        cvss_params = [
            "attack_vector", "attack_complexity", "privileges_required",
            "user_interaction", "scope", "confidentiality", "integrity", "availability",
        ]
        for param in cvss_params:
            assert param in required, f"CVSS 参数 {param} 不在 required 列表中"

    def test_cvss_breakdown_removed_from_schema(self):
        """旧的 cvss_breakdown 参数不应再出现在 JSON Schema 中。"""
        _register_finding_actions()
        from core.capability_hub.capability_registry import get_openai_tools_format

        tools_spec = get_openai_tools_format()
        vuln_tool = next(t for t in tools_spec if t["function"]["name"] == "create_vulnerability_report")
        props = vuln_tool["function"]["parameters"]["properties"]

        assert "cvss_breakdown" not in props, "cvss_breakdown 应已从 schema 中移除"

    def test_code_locations_has_nested_schema(self):
        """code_locations 必须有完整的嵌套 JSON Schema 定义。"""
        _register_finding_actions()
        from core.capability_hub.capability_registry import get_openai_tools_format

        tools_spec = get_openai_tools_format()
        vuln_tool = next(t for t in tools_spec if t["function"]["name"] == "create_vulnerability_report")
        props = vuln_tool["function"]["parameters"]["properties"]

        assert "code_locations" in props
        cl_schema = props["code_locations"]
        assert cl_schema["type"] == "array"
        assert "items" in cl_schema
        assert cl_schema["items"]["type"] == "object"

        # 验证 items 的 required 字段
        assert "required" in cl_schema["items"]
        assert set(cl_schema["items"]["required"]) == {"file", "start_line", "end_line"}

        # 验证 items 的 properties
        item_props = cl_schema["items"]["properties"]
        assert "file" in item_props
        assert item_props["file"]["type"] == "string"
        assert "start_line" in item_props
        assert item_props["start_line"]["type"] == "integer"
        assert "end_line" in item_props
        assert item_props["end_line"]["type"] == "integer"
        assert "snippet" in item_props
        assert "label" in item_props
        assert "fix_before" in item_props
        assert "fix_after" in item_props

    def test_code_locations_not_in_required(self):
        """code_locations 是可选参数，不应在 required 列表中。"""
        _register_finding_actions()
        from core.capability_hub.capability_registry import get_openai_tools_format

        tools_spec = get_openai_tools_format()
        vuln_tool = next(t for t in tools_spec if t["function"]["name"] == "create_vulnerability_report")
        required = vuln_tool["function"]["parameters"]["required"]

        assert "code_locations" not in required

    def test_full_schema_structure(self):
        """验证完整的 JSON Schema 结构（全量输出检查）。"""
        _register_finding_actions()
        from core.capability_hub.capability_registry import get_openai_tools_format

        tools_spec = get_openai_tools_format()
        vuln_tool = next(t for t in tools_spec if t["function"]["name"] == "create_vulnerability_report")

        # 验证基本结构
        assert vuln_tool["type"] == "function"
        assert vuln_tool["function"]["name"] == "create_vulnerability_report"
        assert "description" in vuln_tool["function"]
        assert "parameters" in vuln_tool["function"]

        params = vuln_tool["function"]["parameters"]
        assert params["type"] == "object"
        assert "properties" in params
        assert "required" in params

        # 验证所有必填参数
        expected_required = sorted([
            "title", "description", "impact", "target", "technical_analysis",
            "poc_description", "poc_script_code", "remediation_steps",
            "attack_vector", "attack_complexity", "privileges_required",
            "user_interaction", "scope", "confidentiality", "integrity", "availability",
        ])
        assert sorted(params["required"]) == expected_required

        # 验证可选参数
        optional_params = {"endpoint", "method", "cve", "cwe", "code_locations"}
        for opt in optional_params:
            assert opt in params["properties"]
            assert opt not in params["required"]


# ---------------------------------------------------------------------------
# 2. 新格式调用测试
# ---------------------------------------------------------------------------

class TestNewFormatInvocation:
    """使用新的独立 CVSS 字段 + JSON 数组 code_locations 调用工具。"""

    @pytest.fixture
    def _mock_tracer(self, monkeypatch, tmp_path):
        """Mock 全局 tracer，避免依赖真实 tracer。"""
        monkeypatch.chdir(tmp_path)
        from core.ops_signal import scan_journal
        tracer = scan_journal.Tracer("test-run")
        monkeypatch.setattr(scan_journal, "_global_tracer", tracer)
        return tracer

    def test_new_format_basic_call(self, _mock_tracer):
        """使用 8 个独立 CVSS 字段调用，应返回 success=True。"""
        _register_finding_actions()
        from core.capability_hub.delivery.finding_docs.finding_actions import create_vulnerability_report

        result = create_vulnerability_report(
            title="Buffer Overflow in parse_input()",
            description="A stack-based buffer overflow exists in the parse_input function.",
            impact="Remote code execution possible",
            target="https://example.com/repo",
            technical_analysis="The function uses strcpy without bounds checking.",
            poc_description="Send oversized input to trigger overflow",
            poc_script_code='char buf[64]; strcpy(buf, user_input);',
            remediation_steps="Replace strcpy with strncpy or snprintf",
            attack_vector="N",
            attack_complexity="L",
            privileges_required="N",
            user_interaction="N",
            scope="U",
            confidentiality="H",
            integrity="H",
            availability="H",
        )

        assert result["success"] is True
        assert "report_id" in result
        assert result["severity"] in ("critical", "high", "medium", "low")

    def test_new_format_with_code_locations_json(self, _mock_tracer):
        """使用 JSON 数组格式的 code_locations 调用。"""
        _register_finding_actions()
        from core.capability_hub.delivery.finding_docs.finding_actions import create_vulnerability_report

        code_locs = [
            {
                "file": "src/parser.c",
                "start_line": 42,
                "end_line": 45,
                "snippet": "char buf[64];\nstrcpy(buf, input);",
                "label": "Buffer overflow sink",
                "fix_before": "char buf[64];\nstrcpy(buf, input);",
                "fix_after": "char buf[64];\nstrncpy(buf, input, sizeof(buf) - 1);\nbuf[sizeof(buf) - 1] = '\\0';",
            },
            {
                "file": "src/main.c",
                "start_line": 10,
                "end_line": 10,
                "snippet": "parse_input(user_data);",
                "label": "User input source",
            },
        ]

        result = create_vulnerability_report(
            title="Buffer Overflow in parse_input()",
            description="Stack-based buffer overflow via strcpy.",
            impact="Remote code execution",
            target="https://example.com/repo",
            technical_analysis="strcpy without bounds checking",
            poc_description="Send oversized input",
            poc_script_code='char buf[64]; strcpy(buf, user_input);',
            remediation_steps="Use strncpy",
            attack_vector="N",
            attack_complexity="L",
            privileges_required="N",
            user_interaction="N",
            scope="U",
            confidentiality="H",
            integrity="H",
            availability="H",
            code_locations=code_locs,
        )

        assert result["success"] is True
        # 验证 code_locations 被正确存储
        from core.ops_signal.scan_journal import get_global_tracer
        tracer = get_global_tracer()
        reports = tracer.get_existing_vulnerabilities()
        assert len(reports) == 1
        assert len(reports[0]["code_locations"]) == 2
        assert reports[0]["code_locations"][0]["file"] == "src/parser.c"
        assert reports[0]["code_locations"][0]["start_line"] == 42

    def test_invalid_cvss_value_returns_error(self):
        """无效的 CVSS 枚举值应返回验证错误。"""
        _register_finding_actions()
        from core.capability_hub.delivery.finding_docs.finding_actions import create_vulnerability_report

        result = create_vulnerability_report(
            title="Test",
            description="Test",
            impact="Test",
            target="Test",
            technical_analysis="Test",
            poc_description="Test",
            poc_script_code="print('test')",
            remediation_steps="Test",
            attack_vector="X",  # 无效值
            attack_complexity="L",
            privileges_required="N",
            user_interaction="N",
            scope="U",
            confidentiality="H",
            integrity="H",
            availability="H",
        )

        assert result["success"] is False
        assert "Validation failed" in result["message"]
        # 验证错误中包含 attack_vector 的无效值信息
        assert any("attack_vector" in str(e) for e in result["errors"])

    def test_missing_cvss_param_returns_error(self):
        """缺少 CVSS 参数时，Python 函数签名会抛 TypeError。"""
        _register_finding_actions()
        from core.capability_hub.delivery.finding_docs.finding_actions import create_vulnerability_report

        # 缺少 attack_vector 参数
        with pytest.raises(TypeError):
            create_vulnerability_report(
                title="Test",
                description="Test",
                impact="Test",
                target="Test",
                technical_analysis="Test",
                poc_description="Test",
                poc_script_code="print('test')",
                remediation_steps="Test",
                # attack_vector 缺失
                attack_complexity="L",
                privileges_required="N",
                user_interaction="N",
                scope="U",
                confidentiality="H",
                integrity="H",
                availability="H",
            )


# ---------------------------------------------------------------------------
# 3. 向后兼容测试
# ---------------------------------------------------------------------------

class TestBackwardCompatibility:
    """验证旧的 XML 格式 code_locations 仍能正常工作。"""

    @pytest.fixture
    def _mock_tracer(self, monkeypatch, tmp_path):
        monkeypatch.chdir(tmp_path)
        from core.ops_signal import scan_journal
        tracer = scan_journal.Tracer("test-compat-run")
        monkeypatch.setattr(scan_journal, "_global_tracer", tracer)
        return tracer

    def test_xml_code_locations_still_works(self, _mock_tracer):
        """使用旧 XML 字符串格式的 code_locations 仍能正常解析。"""
        _register_finding_actions()
        from core.capability_hub.delivery.finding_docs.finding_actions import create_vulnerability_report

        xml_code_locations = """<location>
  <file>src/parser.c</file>
  <start_line>42</start_line>
  <end_line>45</end_line>
  <snippet>char buf[64];\nstrcpy(buf, input);</snippet>
  <label>Buffer overflow sink</label>
</location>"""

        result = create_vulnerability_report(
            title="Buffer Overflow",
            description="Stack-based buffer overflow",
            impact="RCE",
            target="https://example.com/repo",
            technical_analysis="strcpy without bounds",
            poc_description="Send oversized input",
            poc_script_code='char buf[64]; strcpy(buf, user_input);',
            remediation_steps="Use strncpy",
            attack_vector="N",
            attack_complexity="L",
            privileges_required="N",
            user_interaction="N",
            scope="U",
            confidentiality="H",
            integrity="H",
            availability="H",
            code_locations=xml_code_locations,  # 旧 XML 格式
        )

        assert result["success"] is True
        # 验证 XML 被正确解析为 list[dict]
        from core.ops_signal.scan_journal import get_global_tracer
        tracer = get_global_tracer()
        reports = tracer.get_existing_vulnerabilities()
        assert len(reports) == 1
        assert len(reports[0]["code_locations"]) == 1
        assert reports[0]["code_locations"][0]["file"] == "src/parser.c"
        assert reports[0]["code_locations"][0]["start_line"] == 42

    def test_none_code_locations_works(self):
        """code_locations=None 应正常工作。"""
        _register_finding_actions()
        from core.capability_hub.delivery.finding_docs.finding_actions import create_vulnerability_report

        result = create_vulnerability_report(
            title="Test Vuln",
            description="Test description",
            impact="Test impact",
            target="https://example.com",
            technical_analysis="Test analysis",
            poc_description="Test poc",
            poc_script_code="print('test')",
            remediation_steps="Test remediation",
            attack_vector="N",
            attack_complexity="L",
            privileges_required="N",
            user_interaction="N",
            scope="U",
            confidentiality="L",
            integrity="L",
            availability="N",
            code_locations=None,
        )

        # 即使没有 tracer 也会返回成功（not persisted 模式）
        assert result["success"] is True


# ---------------------------------------------------------------------------
# 4. arg_transformer JSON 数组转换测试
# ---------------------------------------------------------------------------

class TestArgTransformer:
    """验证 arg_transformer 能正确将 JSON 数组转为 Python list。"""

    def test_convert_json_array_to_list(self):
        """JSON 数组字符串应被正确转换为 Python list。"""
        from core.capability_hub.arg_transformer import convert_arguments

        def dummy_func(code_locations: list[dict[str, Any]] | None = None) -> None:
            pass

        json_str = json.dumps([
            {"file": "src/test.c", "start_line": 10, "end_line": 12},
        ])

        result = convert_arguments(dummy_func, {"code_locations": json_str})
        assert isinstance(result["code_locations"], list)
        assert len(result["code_locations"]) == 1
        assert result["code_locations"][0]["file"] == "src/test.c"

    def test_convert_already_list(self):
        """已经是 list 的值应保持不变。"""
        from core.capability_hub.arg_transformer import convert_arguments

        def dummy_func(code_locations: list[dict[str, Any]] | None = None) -> None:
            pass

        original = [{"file": "src/test.c", "start_line": 10, "end_line": 12}]
        result = convert_arguments(dummy_func, {"code_locations": original})
        assert result["code_locations"] is original  # 同一对象

    def test_convert_none_value(self):
        """None 值应保持不变。"""
        from core.capability_hub.arg_transformer import convert_arguments

        def dummy_func(code_locations: list[dict[str, Any]] | None = None) -> None:
            pass

        result = convert_arguments(dummy_func, {"code_locations": None})
        assert result["code_locations"] is None


# ---------------------------------------------------------------------------
# 5. 端到端工具调用测试（通过 invocation_runner）
# ---------------------------------------------------------------------------

class TestEndToEndToolInvocation:
    """通过 invocation_runner 的完整工具调用链路测试。"""

    @pytest.fixture
    def _mock_tracer(self, monkeypatch, tmp_path):
        monkeypatch.chdir(tmp_path)
        from core.ops_signal import scan_journal
        tracer = scan_journal.Tracer("test-e2e-run")
        monkeypatch.setattr(scan_journal, "_global_tracer", tracer)
        return tracer

    @pytest.mark.asyncio
    async def test_json_format_tool_invocation(self, _mock_tracer):
        """模拟模型以原生 JSON 格式调用 create_vulnerability_report。"""
        _register_finding_actions()
        from core.capability_hub.invocation_runner import execute_tool_invocation

        tool_inv = {
            "toolName": "create_vulnerability_report",
            "args": {
                "title": "Format String Vulnerability",
                "description": "User input passed directly to printf",
                "impact": "Information disclosure and code execution",
                "target": "https://example.com/repo",
                "technical_analysis": "printf(user_input) allows format specifiers",
                "poc_description": "Pass %s%s%s%s as input",
                "poc_script_code": 'printf("%s", user_input);',
                "remediation_steps": "Use printf(\"%s\", user_input) instead",
                "attack_vector": "N",
                "attack_complexity": "L",
                "privileges_required": "N",
                "user_interaction": "N",
                "scope": "U",
                "confidentiality": "H",
                "integrity": "L",
                "availability": "N",
                "code_locations": [
                    {
                        "file": "src/output.c",
                        "start_line": 23,
                        "end_line": 23,
                        "snippet": "printf(user_input);",
                        "label": "Format string sink",
                        "fix_before": "printf(user_input);",
                        "fix_after": 'printf("%s", user_input);',
                    },
                ],
            },
        }

        result = await execute_tool_invocation(tool_inv, agent_state=None)
        # execute_tool_invocation 返回的是工具的返回值
        assert isinstance(result, dict)
        assert result.get("success") is True

    @pytest.mark.asyncio
    async def test_tool_invocation_with_string_code_locations(self, _mock_tracer):
        """模拟旧格式（XML 字符串 code_locations）的工具调用。"""
        _register_finding_actions()
        from core.capability_hub.invocation_runner import execute_tool_invocation

        tool_inv = {
            "toolName": "create_vulnerability_report",
            "args": {
                "title": "Integer Overflow",
                "description": "Integer overflow in size calculation",
                "impact": "Heap corruption",
                "target": "https://example.com/repo",
                "technical_analysis": "size_t overflow in malloc argument",
                "poc_description": "Pass large size value",
                "poc_script_code": "malloc(count * sizeof(int));",
                "remediation_steps": "Use overflow-checked multiplication",
                "attack_vector": "N",
                "attack_complexity": "H",
                "privileges_required": "N",
                "user_interaction": "N",
                "scope": "U",
                "confidentiality": "L",
                "integrity": "H",
                "availability": "H",
                # 旧 XML 格式
                "code_locations": "<location><file>src/alloc.c</file><start_line>15</start_line><end_line>15</end_line><label>Integer overflow</label></location>",
            },
        }

        result = await execute_tool_invocation(tool_inv, agent_state=None)
        assert isinstance(result, dict)
        assert result.get("success") is True


# ---------------------------------------------------------------------------
# 6. parse_cvss_xml 和 parse_code_locations_xml 保留测试
# ---------------------------------------------------------------------------

class TestLegacyParsers:
    """验证旧的 XML 解析函数仍然可用（向后兼容）。"""

    def test_parse_cvss_xml(self):
        from core.capability_hub.delivery.finding_docs.finding_actions import parse_cvss_xml

        xml = "<attack_vector>N</attack_vector><attack_complexity>L</attack_complexity>"
        result = parse_cvss_xml(xml)
        assert result is not None
        assert result["attack_vector"] == "N"
        assert result["attack_complexity"] == "L"

    def test_parse_cvss_xml_empty(self):
        from core.capability_hub.delivery.finding_docs.finding_actions import parse_cvss_xml

        assert parse_cvss_xml("") is None
        assert parse_cvss_xml(None) is None  # type: ignore

    def test_parse_code_locations_xml(self):
        from core.capability_hub.delivery.finding_docs.finding_actions import parse_code_locations_xml

        xml = """<location>
<file>src/test.c</file>
<start_line>10</start_line>
<end_line>12</end_line>
<label>Test location</label>
</location>"""
        result = parse_code_locations_xml(xml)
        assert result is not None
        assert len(result) == 1
        assert result[0]["file"] == "src/test.c"
        assert result[0]["start_line"] == 10
        assert result[0]["end_line"] == 12

    def test_parse_code_locations_xml_empty(self):
        from core.capability_hub.delivery.finding_docs.finding_actions import parse_code_locations_xml

        assert parse_code_locations_xml("") is None
