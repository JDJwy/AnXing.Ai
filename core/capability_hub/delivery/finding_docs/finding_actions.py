import contextlib
import re
from pathlib import PurePosixPath
from typing import Any

from core.capability_hub.capability_registry import register_tool


_CVSS_FIELDS = (
    "attack_vector",
    "attack_complexity",
    "privileges_required",
    "user_interaction",
    "scope",
    "confidentiality",
    "integrity",
    "availability",
)

_HTTP_METHOD_WHITELIST = frozenset(
    {
        "GET",
        "POST",
        "PUT",
        "PATCH",
        "DELETE",
        "HEAD",
        "OPTIONS",
        "TRACE",
        "CONNECT",
    }
)
_VULNERABILITY_METHOD_MAX_LENGTH = 16
_VULNERABILITY_METHOD_OTHER = "OTHER"
_REMEDIATION_PRIORITIES = frozenset({"P0", "P1", "P2", "P3", "P4"})
_REPORT_OBJECT_FIELDS: dict[str, dict[str, set[str]]] = {
    "affected_environment": {
        "strings": set(),
        "lists": {"platforms", "versions", "build_conditions", "runtime_conditions"},
    },
    "threat_model": {
        "strings": {
            "actor",
            "input_source",
            "attacker_control",
            "exploitability_constraints",
        },
        "lists": {"required_privileges", "prerequisites"},
    },
    "validation": {
        "strings": {"status", "confidence", "evidence", "limitations"},
        "lists": {"methods"},
    },
    "fix_verification": {
        "strings": {"status", "result"},
        "lists": {"steps"},
    },
}
_REPORT_OBJECT_ENUMS: dict[tuple[str, str], set[str]] = {
    ("validation", "status"): {"confirmed", "likely", "unconfirmed", "rejected"},
    ("validation", "confidence"): {"high", "medium", "low"},
    ("fix_verification", "status"): {"not_run", "proposed", "passed", "failed", "partial"},
}

# 静态暴露类发现的 CVSS 基线：AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:N/A:N = 7.5 High。
# 仅对硬编码凭证/密钥类 CWE 生效；未显式指定 finding_class 时，CWE-798/259/321
# 默认按 exposure 处理，避免模型自评把分值抬到 9.1+。
_EXPOSURE_BASELINE_CWES = frozenset({"CWE-798", "CWE-259", "CWE-321", "CWE-256", "CWE-916"})
_DEFAULT_EXPOSURE_CWES = frozenset({"CWE-798", "CWE-259", "CWE-321"})
_EXPOSURE_CVSS_BASELINE: dict[str, str] = {
    "attack_vector": "N",
    "attack_complexity": "L",
    "privileges_required": "N",
    "user_interaction": "N",
    "scope": "U",
    "confidentiality": "H",
    "integrity": "N",
    "availability": "N",
}

# 内存读取类发现的 CVSS 基线：AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:N/A:N = 7.5 High。
# 仅对 CWE-125（越界读取）生效；显式 finding_class="exploit" 时保留模型自评。
_MEMORY_READ_CWES = frozenset({"CWE-125"})
_MEMORY_READ_CVSS_BASELINE: dict[str, str] = {
    "attack_vector": "N",
    "attack_complexity": "L",
    "privileges_required": "N",
    "user_interaction": "N",
    "scope": "U",
    "confidentiality": "H",
    "integrity": "N",
    "availability": "N",
}


def parse_cvss_xml(xml_str: str) -> dict[str, str] | None:
    if not xml_str or not xml_str.strip():
        return None
    result = {}
    for field in _CVSS_FIELDS:
        match = re.search(rf"<{field}>(.*?)</{field}>", xml_str, re.DOTALL)
        if match:
            result[field] = match.group(1).strip()
    return result if result else None


def parse_code_locations_xml(xml_str: str) -> list[dict[str, Any]] | None:
    if not xml_str or not xml_str.strip():
        return None
    locations = []
    for loc_match in re.finditer(r"<location>(.*?)</location>", xml_str, re.DOTALL):
        loc: dict[str, Any] = {}
        loc_content = loc_match.group(1)
        for field in (
            "file",
            "start_line",
            "end_line",
            "snippet",
            "label",
            "fix_before",
            "fix_after",
        ):
            field_match = re.search(rf"<{field}>(.*?)</{field}>", loc_content, re.DOTALL)
            if field_match:
                raw = field_match.group(1)
                value = (
                    raw.strip("\n")
                    if field in ("snippet", "fix_before", "fix_after")
                    else raw.strip()
                )
                if field in ("start_line", "end_line"):
                    with contextlib.suppress(ValueError, TypeError):
                        loc[field] = int(value)
                elif value:
                    loc[field] = value
        if loc.get("file") and loc.get("start_line") is not None:
            locations.append(loc)
    return locations if locations else None


def _validate_file_path(path: str) -> str | None:
    if not path or not path.strip():
        return "file path cannot be empty"
    p = PurePosixPath(path)
    if p.is_absolute():
        return f"file path must be relative, got absolute: '{path}'"
    if ".." in p.parts:
        return f"file path must not contain '..': '{path}'"
    return None


def _validate_code_locations(locations: list[dict[str, Any]]) -> list[str]:
    errors = []
    for i, loc in enumerate(locations):
        path_err = _validate_file_path(loc.get("file", ""))
        if path_err:
            errors.append(f"code_locations[{i}]: {path_err}")
        start = loc.get("start_line")
        if not isinstance(start, int) or start < 1:
            errors.append(f"code_locations[{i}]: start_line must be a positive integer")
        end = loc.get("end_line")
        if end is None:
            errors.append(f"code_locations[{i}]: end_line is required")
        elif not isinstance(end, int) or end < 1:
            errors.append(f"code_locations[{i}]: end_line must be a positive integer")
        elif isinstance(start, int) and end < start:
            errors.append(f"code_locations[{i}]: end_line ({end}) must be >= start_line ({start})")
    return errors


def _normalize_code_locations(code_locations: Any) -> list[dict[str, Any]] | None:
    # 同时兼容原生 JSON 数组和旧版 XML 字符串。
    if isinstance(code_locations, list):
        if code_locations and isinstance(code_locations[0], dict):
            return code_locations
        if code_locations and isinstance(code_locations[0], str):
            return parse_code_locations_xml(code_locations[0])
        return None
    if isinstance(code_locations, str):
        return parse_code_locations_xml(code_locations)
    return None


def _extract_cve(cve: str) -> str:
    match = re.search(r"CVE-\d{4}-\d{4,}", cve)
    return match.group(0) if match else cve.strip()


def _validate_cve(cve: str) -> str | None:
    if not re.match(r"^CVE-\d{4}-\d{4,}$", cve):
        return f"invalid CVE format: '{cve}' (expected 'CVE-YYYY-NNNNN')"
    return None


def _extract_cwe(cwe: str) -> str:
    match = re.search(r"CWE-\d+", cwe)
    return match.group(0) if match else cwe.strip()


def _validate_cwe(cwe: str) -> str | None:
    if not re.match(r"^CWE-\d+$", cwe):
        return f"invalid CWE format: '{cwe}' (expected 'CWE-NNN')"
    return None


def calculate_cvss_and_severity(
    attack_vector: str,
    attack_complexity: str,
    privileges_required: str,
    user_interaction: str,
    scope: str,
    confidentiality: str,
    integrity: str,
    availability: str,
) -> tuple[float, str, str]:
    try:
        from cvss import CVSS3

        vector = (
            f"CVSS:3.1/AV:{attack_vector}/AC:{attack_complexity}/"
            f"PR:{privileges_required}/UI:{user_interaction}/S:{scope}/"
            f"C:{confidentiality}/I:{integrity}/A:{availability}"
        )

        c = CVSS3(vector)
        scores = c.scores()
        severities = c.severities()

        base_score = scores[0]
        base_severity = severities[0]

        severity = base_severity.lower()

    except Exception:
        import logging

        logging.warning(
            "事件=cvss_calculation_failed 说明=CVSS计算失败，使用默认值5.0(Medium)。这表示报告参数可能有问题。"
        )
        return 5.0, "medium", ""
    else:
        return base_score, severity, vector


def _validate_required_fields(**kwargs: str | None) -> list[str]:
    validation_errors: list[str] = []

    required_fields = {
        "title": "Title cannot be empty",
        "description": "Description cannot be empty",
        "impact": "Impact cannot be empty",
        "target": "Target cannot be empty",
        "technical_analysis": "Technical analysis cannot be empty",
        "poc_description": "PoC description cannot be empty",
        "poc_script_code": "PoC script/code is REQUIRED - provide the actual exploit/payload",
        "remediation_steps": "Remediation steps cannot be empty",
    }

    for field_name, error_msg in required_fields.items():
        value = kwargs.get(field_name)
        if not value or not str(value).strip():
            validation_errors.append(error_msg)

    return validation_errors


def _validate_cvss_parameters(**kwargs: str) -> list[str]:
    validation_errors: list[str] = []

    cvss_validations = {
        "attack_vector": ["N", "A", "L", "P"],
        "attack_complexity": ["L", "H"],
        "privileges_required": ["N", "L", "H"],
        "user_interaction": ["N", "R"],
        "scope": ["U", "C"],
        "confidentiality": ["N", "L", "H"],
        "integrity": ["N", "L", "H"],
        "availability": ["N", "L", "H"],
    }

    for param_name, valid_values in cvss_validations.items():
        value = kwargs.get(param_name)
        if value not in valid_values:
            validation_errors.append(
                f"Invalid {param_name}: {value}. Must be one of: {valid_values}"
            )

    return validation_errors


def _resolve_finding_class(
    finding_class: str | None, normalized_cwe: str | None
) -> tuple[str, str | None]:
    """解析发现类型，返回 (有效类型, 错误信息)。

    - 显式传入 exploit/exposure/memory_read 时以传入值为准；
    - 未传入时，硬编码凭证/密钥类 CWE 默认按 exposure 处理；
    - 未传入时，CWE-125 越界读取默认按 memory_read 处理；
    - 其他情况保持原行为（exploit）。
    """
    if finding_class is not None and str(finding_class).strip():
        normalized = str(finding_class).strip().lower()
        if normalized not in {"exploit", "exposure", "memory_read"}:
            return "exploit", (
                f"Invalid finding_class: {finding_class}. "
                "Must be one of: ['exploit', 'exposure', 'memory_read']"
            )
        return normalized, None
    if normalized_cwe in _DEFAULT_EXPOSURE_CWES:
        return "exposure", None
    if normalized_cwe in _MEMORY_READ_CWES:
        return "memory_read", None
    return "exploit", None


def _normalize_vulnerability_method(method: str | None) -> str | None:
    if method is None:
        return None
    normalized = str(method).strip().upper()
    if not normalized:
        return None
    if len(normalized) <= _VULNERABILITY_METHOD_MAX_LENGTH and normalized in _HTTP_METHOD_WHITELIST:
        return normalized
    return _VULNERABILITY_METHOD_OTHER


def _normalize_vulnerability_endpoint(
    *,
    endpoint: str | None,
    raw_method: str | None,
    normalized_method: str | None,
) -> str | None:
    normalized_endpoint = str(endpoint).strip() if endpoint is not None else ""
    if normalized_endpoint:
        return normalized_endpoint
    if normalized_method != _VULNERABILITY_METHOD_OTHER:
        return None
    protocol_detail = str(raw_method).strip() if raw_method is not None else ""
    if not protocol_detail:
        return None
    max_detail_length = 255 - len("protocol=")
    return f"protocol={protocol_detail[:max_detail_length]}"


def _normalize_string_list(*, field_name: str, value: Any) -> tuple[list[str] | None, str | None]:
    if value is None:
        return None, None
    if not isinstance(value, list):
        return None, f"{field_name} must be an array of strings"
    normalized = [str(item).strip() for item in value if str(item).strip()]
    if any(not isinstance(item, str) for item in value):
        return None, f"{field_name} must contain only strings"
    return normalized or None, None


def _normalize_report_object(
    *, field_name: str, value: Any
) -> tuple[dict[str, Any] | None, list[str]]:
    if value is None:
        return None, []
    if not isinstance(value, dict):
        return None, [f"{field_name} must be an object"]

    schema = _REPORT_OBJECT_FIELDS[field_name]
    allowed_fields = schema["strings"] | schema["lists"]
    unknown_fields = sorted(str(key) for key in value if key not in allowed_fields)
    errors = [f"{field_name} contains unsupported field: {key}" for key in unknown_fields]
    normalized: dict[str, Any] = {}

    for key in schema["strings"]:
        raw_value = value.get(key)
        if raw_value is None:
            continue
        if not isinstance(raw_value, str):
            errors.append(f"{field_name}.{key} must be a string")
            continue
        text = raw_value.strip()
        if not text:
            continue
        allowed_values = _REPORT_OBJECT_ENUMS.get((field_name, key))
        if allowed_values is not None:
            text = text.lower()
            if text not in allowed_values:
                errors.append(f"{field_name}.{key} must be one of: {sorted(allowed_values)}")
                continue
        normalized[key] = text

    for key in schema["lists"]:
        normalized_list, list_error = _normalize_string_list(
            field_name=f"{field_name}.{key}",
            value=value.get(key),
        )
        if list_error:
            errors.append(list_error)
        elif normalized_list:
            normalized[key] = normalized_list

    return normalized or None, errors


def _normalize_report_enrichment(
    *,
    finding_key: str | None,
    affected_environment: dict[str, Any] | None,
    threat_model: dict[str, Any] | None,
    trigger_conditions: list[str] | None,
    validation: dict[str, Any] | None,
    remediation_priority: str | None,
    priority_rationale: str | None,
    fix_verification: dict[str, Any] | None,
) -> tuple[dict[str, Any], list[str]]:
    normalized: dict[str, Any] = {}
    errors: list[str] = []
    for field_name, raw_value in (
        ("affected_environment", affected_environment),
        ("threat_model", threat_model),
        ("validation", validation),
        ("fix_verification", fix_verification),
    ):
        normalized_object, object_errors = _normalize_report_object(
            field_name=field_name,
            value=raw_value,
        )
        errors.extend(object_errors)
        if normalized_object:
            normalized[field_name] = normalized_object

    normalized_triggers, trigger_error = _normalize_string_list(
        field_name="trigger_conditions",
        value=trigger_conditions,
    )
    if trigger_error:
        errors.append(trigger_error)
    elif normalized_triggers:
        normalized["trigger_conditions"] = normalized_triggers

    if finding_key and finding_key.strip():
        normalized["finding_key"] = finding_key.strip()
    if priority_rationale and priority_rationale.strip():
        normalized["priority_rationale"] = priority_rationale.strip()

    if remediation_priority and remediation_priority.strip():
        normalized_priority = remediation_priority.strip().upper()
        if normalized_priority not in _REMEDIATION_PRIORITIES:
            errors.append(f"remediation_priority must be one of: {sorted(_REMEDIATION_PRIORITIES)}")
        else:
            normalized["remediation_priority"] = normalized_priority

    return normalized, errors


@register_tool(sandbox_execution=False)
def create_vulnerability_report(  # noqa: PLR0912
    title: str,
    description: str,
    impact: str,
    target: str,
    technical_analysis: str,
    poc_description: str,
    poc_script_code: str,
    remediation_steps: str,
    attack_vector: str,
    attack_complexity: str,
    privileges_required: str,
    user_interaction: str,
    scope: str,
    confidentiality: str,
    integrity: str,
    availability: str,
    endpoint: str | None = None,
    method: str | None = None,
    cve: str | None = None,
    cwe: str | None = None,
    code_locations: Any = None,
    finding_key: str | None = None,
    affected_environment: dict[str, Any] | None = None,
    threat_model: dict[str, Any] | None = None,
    trigger_conditions: list[str] | None = None,
    validation: dict[str, Any] | None = None,
    remediation_priority: str | None = None,
    priority_rationale: str | None = None,
    fix_verification: dict[str, Any] | None = None,
    finding_class: str | None = None,
) -> dict[str, Any]:
    validation_errors = _validate_required_fields(
        title=title,
        description=description,
        impact=impact,
        target=target,
        technical_analysis=technical_analysis,
        poc_description=poc_description,
        poc_script_code=poc_script_code,
        remediation_steps=remediation_steps,
    )

    # CVSS: 直接使用 8 个独立参数构建 parsed_cvss
    parsed_cvss = {
        "attack_vector": attack_vector,
        "attack_complexity": attack_complexity,
        "privileges_required": privileges_required,
        "user_interaction": user_interaction,
        "scope": scope,
        "confidentiality": confidentiality,
        "integrity": integrity,
        "availability": availability,
    }

    # 先归一化 CWE，再判定发现类型；静态暴露类发现使用 7.5 基线，
    # 且基线覆盖必须发生在 _validate_cvss_parameters 之前。
    normalized_cwe = _extract_cwe(cwe) if cwe else None
    effective_finding_class, finding_class_error = _resolve_finding_class(
        finding_class, normalized_cwe
    )
    if finding_class_error:
        validation_errors.append(finding_class_error)
    if (
        effective_finding_class == "exposure"
        and normalized_cwe in _EXPOSURE_BASELINE_CWES
    ):
        parsed_cvss = dict(_EXPOSURE_CVSS_BASELINE)
    elif (
        effective_finding_class == "memory_read"
        and normalized_cwe in _MEMORY_READ_CWES
    ):
        parsed_cvss = dict(_MEMORY_READ_CVSS_BASELINE)

    validation_errors.extend(_validate_cvss_parameters(**parsed_cvss))

    parsed_locations = _normalize_code_locations(code_locations)

    if parsed_locations:
        validation_errors.extend(_validate_code_locations(parsed_locations))
    if cve:
        cve = _extract_cve(cve)
        cve_err = _validate_cve(cve)
        if cve_err:
            validation_errors.append(cve_err)
    if normalized_cwe:
        cwe_err = _validate_cwe(normalized_cwe)
        if cwe_err:
            validation_errors.append(cwe_err)
        cwe = normalized_cwe

    normalized_enrichment, enrichment_errors = _normalize_report_enrichment(
        finding_key=finding_key,
        affected_environment=affected_environment,
        threat_model=threat_model,
        trigger_conditions=trigger_conditions,
        validation=validation,
        remediation_priority=remediation_priority,
        priority_rationale=priority_rationale,
        fix_verification=fix_verification,
    )
    validation_errors.extend(enrichment_errors)

    if validation_errors:
        return {"success": False, "message": "Validation failed", "errors": validation_errors}

    cvss_score, severity, cvss_vector = calculate_cvss_and_severity(**parsed_cvss)
    raw_method = str(method).strip() if method is not None else None
    normalized_method = _normalize_vulnerability_method(raw_method)
    normalized_endpoint = _normalize_vulnerability_endpoint(
        endpoint=endpoint,
        raw_method=raw_method,
        normalized_method=normalized_method,
    )

    try:
        from core.ops_signal.scan_journal import get_global_tracer

        tracer = get_global_tracer()
        if tracer:
            from core.ai_gateway.dedupe import check_duplicate

            existing_reports = tracer.get_existing_vulnerabilities()

            candidate = {
                "title": title,
                "description": description,
                "impact": impact,
                "target": target,
                "technical_analysis": technical_analysis,
                "poc_description": poc_description,
                "poc_script_code": poc_script_code,
                "endpoint": normalized_endpoint,
                "method": normalized_method,
            }

            dedupe_result = check_duplicate(candidate, existing_reports)

            if dedupe_result.get("is_duplicate"):
                duplicate_id = dedupe_result.get("duplicate_id", "")

                duplicate_title = ""
                for report in existing_reports:
                    if report.get("id") == duplicate_id:
                        duplicate_title = report.get("title", "Unknown")
                        break

                return {
                    "success": False,
                    "message": (
                        f"Potential duplicate of '{duplicate_title}' "
                        f"(id={duplicate_id[:8]}...). Do not re-report the same vulnerability."
                    ),
                    "duplicate_of": duplicate_id,
                    "duplicate_title": duplicate_title,
                    "confidence": dedupe_result.get("confidence", 0.0),
                    "reason": dedupe_result.get("reason", ""),
                }

            report_id = tracer.add_vulnerability_report(
                title=title,
                description=description,
                severity=severity,
                impact=impact,
                target=target,
                technical_analysis=technical_analysis,
                poc_description=poc_description,
                poc_script_code=poc_script_code,
                remediation_steps=remediation_steps,
                cvss=cvss_score,
                cvss_breakdown=parsed_cvss,
                endpoint=normalized_endpoint,
                method=normalized_method,
                cve=cve,
                cwe=cwe,
                code_locations=parsed_locations,
                **normalized_enrichment,
            )

            return {
                "success": True,
                "message": f"Vulnerability report '{title}' created successfully",
                "report_id": report_id,
                "severity": severity,
                "cvss_score": cvss_score,
            }

        import logging

        logging.warning("Current tracer not available - vulnerability report not stored")

    except (ImportError, AttributeError) as e:
        return {"success": False, "message": f"Failed to create vulnerability report: {e!s}"}
    else:
        return {
            "success": True,
            "message": f"Vulnerability report '{title}' created (not persisted)",
            "warning": "Report could not be persisted - tracer unavailable",
        }
