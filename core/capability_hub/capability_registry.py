import inspect
import json
import logging
import os
import re
from collections.abc import Callable
from functools import wraps
from inspect import signature
from pathlib import Path
from typing import Any

try:
    import defusedxml.ElementTree as DefusedET
except ImportError:  # pragma: no cover
    import xml.etree.ElementTree as DefusedET

from core.capability_hub.schema_registry import get_schema_path_for_module


tools: list[dict[str, Any]] = []
_tools_by_name: dict[str, Callable[..., Any]] = {}
_tool_param_schemas: dict[str, dict[str, Any]] = {}
logger = logging.getLogger(__name__)


class ImplementedInClientSideOnlyError(Exception):
    def __init__(
        self,
        message: str = "此工具仅在客户端实现",
    ) -> None:
        self.message = message
        super().__init__(self.message)


def _process_dynamic_content(content: str) -> str:
    if "{{DYNAMIC_SKILLS_DESCRIPTION}}" in content:
        try:
            from core.skills import generate_skills_description

            skills_description = generate_skills_description()
            content = content.replace("{{DYNAMIC_SKILLS_DESCRIPTION}}", skills_description)
        except ImportError:
            logger.warning("Could not import skills utilities for dynamic schema generation")
            content = content.replace(
                "{{DYNAMIC_SKILLS_DESCRIPTION}}",
                "List of skills to load for this agent (max 5). Skill discovery failed.",
            )

    return content


def _load_xml_schema(path: Path) -> Any:
    if not path.exists():
        return None
    try:
        content = path.read_text(encoding="utf-8")

        content = _process_dynamic_content(content)

        start_tag = '<tool name="'
        end_tag = "</tool>"
        tools_dict = {}

        pos = 0
        while True:
            start_pos = content.find(start_tag, pos)
            if start_pos == -1:
                break

            name_start = start_pos + len(start_tag)
            name_end = content.find('"', name_start)
            if name_end == -1:
                break
            tool_name = content[name_start:name_end]

            end_pos = content.find(end_tag, name_end)
            if end_pos == -1:
                break
            end_pos += len(end_tag)

            tool_element = content[start_pos:end_pos]
            tools_dict[tool_name] = tool_element

            pos = end_pos

            if pos >= len(content):
                break
    except (IndexError, ValueError, UnicodeError) as e:
        logger.warning(f"Error loading schema file {path}: {e}")
        return None
    else:
        return tools_dict


def _parse_param_schema(tool_xml: str) -> dict[str, Any]:
    params: set[str] = set()
    required: set[str] = set()

    params_start = tool_xml.find("<parameters>")
    params_end = tool_xml.find("</parameters>")

    if params_start == -1 or params_end == -1:
        return {"params": set(), "required": set(), "has_params": False}

    params_section = tool_xml[params_start : params_end + len("</parameters>")]

    try:
        root = DefusedET.fromstring(params_section)
    except DefusedET.ParseError:
        # XML 解析失败（描述中可能包含 & 等特殊字符），回退到正则提取
        return _parse_param_schema_fallback(params_section)

    for param in root.findall(".//parameter"):
        name = param.attrib.get("name")
        if not name:
            continue
        params.add(name)
        if param.attrib.get("required", "false").lower() == "true":
            required.add(name)

    return {"params": params, "required": required, "has_params": bool(params or required)}


def _parse_param_schema_fallback(xml_section: str) -> dict[str, Any]:
    """当 XML 解析器因特殊字符失败时，使用正则表达式提取参数信息。"""
    params: set[str] = set()
    required: set[str] = set()

    for m in re.finditer(r'<parameter\s+name\s*=\s*["\']([^"\']+)["\']([^>]*?)/?>', xml_section):
        name = m.group(1)
        if not name:
            continue
        params.add(name)
        attrs = m.group(2)
        if re.search(r'required\s*=\s*["\']true["\']', attrs):
            required.add(name)

    return {"params": params, "required": required, "has_params": bool(params or required)}


def _get_module_name(func: Callable[..., Any]) -> str:
    module = inspect.getmodule(func)
    if not module:
        return "unknown"

    module_name = module.__name__
    if ".tools." in module_name:
        parts = module_name.split(".tools.")[-1].split(".")
        if len(parts) >= 1:
            return parts[0]
    return "unknown"


def _get_schema_path(func: Callable[..., Any]) -> Path | None:
    module = inspect.getmodule(func)
    if not module or not module.__name__:
        return None

    return get_schema_path_for_module(module.__name__)


def register_tool(
    func: Callable[..., Any] | None = None, *, sandbox_execution: bool = True
) -> Callable[..., Any]:
    def decorator(f: Callable[..., Any]) -> Callable[..., Any]:
        func_dict = {
            "name": f.__name__,
            "function": f,
            "module": _get_module_name(f),
            "sandbox_execution": sandbox_execution,
        }

        sandbox_mode = os.getenv("SPECTER_SANDBOX_MODE", "false").lower() == "true"
        if not sandbox_mode:
            try:
                schema_path = _get_schema_path(f)
                xml_tools = _load_xml_schema(schema_path) if schema_path else None

                if xml_tools is not None and f.__name__ in xml_tools:
                    func_dict["xml_schema"] = xml_tools[f.__name__]
                else:
                    func_dict["xml_schema"] = (
                        f'<tool name="{f.__name__}">'
                        "<description>Schema not found for tool.</description>"
                        "</tool>"
                    )
            except (TypeError, FileNotFoundError) as e:
                logger.warning(f"Error loading schema for {f.__name__}: {e}")
                func_dict["xml_schema"] = (
                    f'<tool name="{f.__name__}">'
                    "<description>Error loading schema.</description>"
                    "</tool>"
                )

        if not sandbox_mode:
            xml_schema = func_dict.get("xml_schema")
            param_schema = _parse_param_schema(xml_schema if isinstance(xml_schema, str) else "")
            _tool_param_schemas[str(func_dict["name"])] = param_schema

        tools.append(func_dict)
        _tools_by_name[str(func_dict["name"])] = f

        @wraps(f)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            return f(*args, **kwargs)

        return wrapper

    if func is None:
        return decorator
    return decorator(func)


def get_tool_by_name(name: str) -> Callable[..., Any] | None:
    return _tools_by_name.get(name)


def get_tool_names() -> list[str]:
    return list(_tools_by_name.keys())


def get_tool_param_schema(name: str) -> dict[str, Any] | None:
    return _tool_param_schemas.get(name)


def build_tool_json_example(tool_name: str) -> dict[str, Any] | None:
    """从 XML Schema 构建 JSON 格式的工具调用示例。

    返回格式：
    {
        "toolName": "xxx",
        "args": {
            "param1": {
                "type": "string",
                "required": true,
                "description": "..."
            },
            ...
        }
    }

    对于复杂字段（如 cvss_breakdown、code_locations），description
    中会包含嵌套格式说明和示例。
    """
    for tool in tools:
        if tool.get("name") == tool_name:
            xml_schema = tool.get("xml_schema")
            if not isinstance(xml_schema, str) or not xml_schema:
                return None

            param_schema = _tool_param_schemas.get(tool_name, {})
            params: set[str] = param_schema.get("params", set())
            required: set[str] = param_schema.get("required", set())

            args: dict[str, Any] = {}
            for pname in sorted(params):
                info = _extract_param_info(xml_schema, pname)
                desc = info.get("description", "")

                args[pname] = {
                    "type": info.get("type", "string"),
                    "required": pname in required,
                    "description": desc,
                }

            return {"toolName": tool_name, "args": args}

    return None


def needs_agent_state(tool_name: str) -> bool:
    tool_func = get_tool_by_name(tool_name)
    if not tool_func:
        return False
    sig = signature(tool_func)
    return "agent_state" in sig.parameters


def should_execute_in_sandbox(tool_name: str) -> bool:
    for tool in tools:
        if tool.get("name") == tool_name:
            return bool(tool.get("sandbox_execution", True))
    return True


def clear_registry() -> None:
    tools.clear()
    _tools_by_name.clear()
    _tool_param_schemas.clear()


# ---------------------------------------------------------------------------
# OpenAI / Chat Completions 原生 tools 格式（JSON Schema）生成
# ---------------------------------------------------------------------------

_XML_TYPE_MAP: dict[str, str] = {
    "string": "string",
    "number": "number",
    "integer": "integer",
    "boolean": "boolean",
    "bool": "boolean",
    "int": "integer",
    "float": "number",
    "object": "object",
    "array": "array",
}

# CVSS 参数的合法枚举值映射
_CVSS_ENUM_MAP: dict[str, list[str]] = {
    "attack_vector": ["N", "A", "L", "P"],
    "attack_complexity": ["L", "H"],
    "privileges_required": ["N", "L", "H"],
    "user_interaction": ["N", "R"],
    "scope": ["U", "C"],
    "confidentiality": ["N", "L", "H"],
    "integrity": ["N", "L", "H"],
    "availability": ["N", "L", "H"],
}

# code_locations 的完整 JSON Schema 嵌套定义
_CODE_LOCATIONS_SCHEMA: dict[str, Any] = {
    "type": "array",
    "description": "漏洞存在的代码位置的 JSON 数组。白盒测试时必填。",
    "items": {
        "type": "object",
        "required": ["file", "start_line", "end_line"],
        "properties": {
            "file": {
                "type": "string",
                "description": "相对于仓库根目录的源文件路径，无前导斜杠",
            },
            "start_line": {
                "type": "integer",
                "description": "漏洞代码起始行号（1-based）",
            },
            "end_line": {
                "type": "integer",
                "description": "漏洞代码结束行号，必须 >= start_line",
            },
            "snippet": {
                "type": "string",
                "description": "该位置的源代码片段（从实际文件中逐字复制）",
            },
            "label": {
                "type": "string",
                "description": "此位置在修复中的角色说明",
            },
            "fix_before": {
                "type": "string",
                "description": "待替换的漏洞代码（必须与 start_line~end_line 字符完全匹配）",
            },
            "fix_after": {
                "type": "string",
                "description": "修复后的代码，完整替换 fix_before 对应的行",
            },
        },
    },
}

_VULNERABILITY_REPORT_FIELD_SCHEMAS: dict[str, dict[str, Any]] = {
    "affected_environment": {
        "type": "object",
        "description": "漏洞适用的平台、版本、构建条件和运行时条件。",
        "additionalProperties": False,
        "properties": {
            "platforms": {"type": "array", "items": {"type": "string"}},
            "versions": {"type": "array", "items": {"type": "string"}},
            "build_conditions": {"type": "array", "items": {"type": "string"}},
            "runtime_conditions": {"type": "array", "items": {"type": "string"}},
        },
    },
    "threat_model": {
        "type": "object",
        "description": "攻击者能力、输入来源、前置条件和现实利用限制。",
        "additionalProperties": False,
        "properties": {
            "actor": {"type": "string"},
            "input_source": {"type": "string"},
            "required_privileges": {"type": "array", "items": {"type": "string"}},
            "attacker_control": {"type": "string"},
            "prerequisites": {"type": "array", "items": {"type": "string"}},
            "exploitability_constraints": {"type": "string"},
        },
    },
    "trigger_conditions": {
        "type": "array",
        "description": "触发漏洞所需满足的条件列表。",
        "items": {"type": "string"},
    },
    "validation": {
        "type": "object",
        "description": "漏洞验证状态、置信度、验证方法、证据和限制。",
        "additionalProperties": False,
        "properties": {
            "status": {
                "type": "string",
                "enum": ["confirmed", "likely", "unconfirmed", "rejected"],
            },
            "confidence": {
                "type": "string",
                "enum": ["high", "medium", "low"],
            },
            "methods": {"type": "array", "items": {"type": "string"}},
            "evidence": {"type": "string"},
            "limitations": {"type": "string"},
        },
    },
    "remediation_priority": {
        "type": "string",
        "description": "独立于技术严重性的修复优先级。",
        "enum": ["P0", "P1", "P2", "P3", "P4"],
    },
    "fix_verification": {
        "type": "object",
        "description": "修复验证状态、步骤和结果。",
        "additionalProperties": False,
        "properties": {
            "status": {
                "type": "string",
                "enum": ["not_run", "proposed", "passed", "failed", "partial"],
            },
            "steps": {"type": "array", "items": {"type": "string"}},
            "result": {"type": "string"},
        },
    },
    "finding_class": {
        "type": "string",
        "description": (
            "发现类型：exploit（可利用漏洞）、exposure"
            "（静态暴露类发现，如硬编码凭证）或 memory_read"
            "（越界读取类发现，CWE-125）。"
        ),
        "enum": ["exploit", "exposure", "memory_read"],
    },
}


def _extract_tool_description(xml_schema: str) -> str:
    """从工具 XML 片段中提取 <description> 文本。"""
    m = re.search(r"<description>(.*?)</description>", xml_schema, re.DOTALL)
    if m:
        return m.group(1).strip()
    return ""


def _extract_param_info(xml_schema: str, param_name: str) -> dict[str, Any]:
    """从工具 XML 中提取单个参数的 JSON Schema 信息。"""
    # 匹配 <parameter name="param_name" ...>...</parameter>
    pattern = re.escape(f'<parameter name="{param_name}"') + r"(.*?)/?>"
    m = re.search(pattern, xml_schema, re.DOTALL)
    if not m:
        return {"type": "string", "description": ""}

    attr_section = m.group(1)

    # 提取 type 属性
    type_m = re.search(r'type\s*=\s*["\']([^"\']+)["\']', attr_section)
    xml_type = type_m.group(1) if type_m else "string"
    js_type = _XML_TYPE_MAP.get(xml_type, "string")

    # 提取参数级 description
    # 从 <parameter ...>...<description>...</description>...</parameter> 中提取
    body_start = m.end()
    close_tag = f"</parameter>"
    body_end = xml_schema.find(close_tag, body_start)
    if body_end == -1:
        return {"type": js_type, "description": ""}

    body = xml_schema[body_start:body_end]
    desc_m = re.search(r"<description>(.*?)</description>", body, re.DOTALL)
    description = desc_m.group(1).strip() if desc_m else ""

    return {"type": js_type, "description": description}


def get_openai_tools_format(
    allowed_tools: set[str] | None = None,
) -> list[dict[str, Any]]:
    """从已注册的工具生成 OpenAI Chat Completions 原生 tools 格式。

    每个工具对应一个 ``{type: "function", function: {name, description, parameters}}``
    对象，供 ``tools`` API 参数使用。模型收到后会优先以原生 JSON ``tool_calls``
    响应，无需 XML 解析。

    Args:
        allowed_tools: 可选，模式工具白名单。如果为 None，返回所有工具；
                       如果提供且非空，只返回白名单中的工具。
    """
    openai_tools: list[dict[str, Any]] = []

    for tool in tools:
        name = tool.get("name")
        xml_schema = tool.get("xml_schema")
        if not name or not isinstance(xml_schema, str) or not xml_schema:
            continue

        # 模式工具白名单过滤
        if allowed_tools is not None and name not in allowed_tools:
            continue

        description = _extract_tool_description(xml_schema)
        param_schema = _tool_param_schemas.get(name, {})
        params: set[str] = param_schema.get("params", set())

        properties: dict[str, Any] = {}
        required: list[str] = []

        for pname in sorted(params):
            # code_locations: 使用预定义的完整嵌套 JSON Schema
            if pname == "code_locations":
                properties[pname] = _CODE_LOCATIONS_SCHEMA
                continue
            if pname in _VULNERABILITY_REPORT_FIELD_SCHEMAS:
                properties[pname] = _VULNERABILITY_REPORT_FIELD_SCHEMAS[pname]
                continue

            info = _extract_param_info(xml_schema, pname)
            prop: dict[str, Any] = {
                "type": info.get("type", "string"),
                "description": info.get("description", ""),
            }

            # CVSS 参数: 添加 enum 约束
            if pname in _CVSS_ENUM_MAP:
                prop["enum"] = _CVSS_ENUM_MAP[pname]

            properties[pname] = prop
            if pname in param_schema.get("required", set()):
                required.append(pname)

        function_def: dict[str, Any] = {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
            },
        }
        if required:
            function_def["parameters"]["required"] = required

        openai_tools.append(
            {
                "type": "function",
                "function": function_def,
            }
        )

    return openai_tools
