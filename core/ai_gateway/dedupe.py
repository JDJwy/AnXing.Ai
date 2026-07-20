import json
import logging
import re
from typing import Any

from app.config.config import resolve_llm_config
from core.ai_gateway.client import call_llm_completion, describe_exception_briefly
from core.ai_gateway.utils import resolve_specter_model


logger = logging.getLogger(__name__)

DEDUPE_SYSTEM_PROMPT = """你是一名专业的漏洞报告去重评审员。
你的任务是判断一个候选漏洞报告是否与已有报告描述的是同一个漏洞。

关键去重规则：

1. 同一漏洞是指：
   - 相同的根因（例如，"缺少输入验证"而不仅仅是"SQL 注入"）
   - 相同的受影响组件/端点/文件（完全匹配或明显重叠）
   - 相同的利用方法或攻击向量
   - 相同的代码更改/补丁可以修复

2. 不视为重复的条件：
   - 漏洞类型相同但端点不同（例如，/login 中的 SQL 注入 vs /search）
   - 同一端点的不同参数（例如，'name' 字段的 XSS vs 'comment' 字段）
   - 不同的根因（例如，同一字段的存储型 XSS vs 反射型 XSS）
   - 因不同影响导致的不同严重级别
   - 一个已认证，另一个未认证

3. 即使以下情况，仍然视为重复：
   - 标题措辞不同
   - 描述详细程度不同
   - PoC 使用不同载荷但利用的是同一问题
   - 一份报告比另一份更详细
   - 技术分析有细微差异

比较指南：
- 关注技术根因，而非表面相似性
- 相同的漏洞类型（SQLi, XSS）并不意味着重复 —— 位置很重要
- 考虑修复方式：修复一个是否也能修复另一个？
- 不确定时，倾向于不创建新报告 —— 需要明确的证据证明该发现是独特的且真正可利用的

需要分析的字段：
- title, description: 通用漏洞信息
- target, endpoint, method: 漏洞的精确位置
- technical_analysis: 根因详情
- poc_description: 利用方式
- impact: 可能造成的损害

你必须以如下 XML 格式回应，不包含任何其他内容：

<dedupe_result>
<is_duplicate>true</is_duplicate>
<duplicate_id>vuln-0001</duplicate_id>
<confidence>0.95</confidence>
<reason>两份报告都描述了 /api/login 中通过 username 参数的 SQL 注入</reason>
</dedupe_result>

如果不是重复的：

<dedupe_result>
<is_duplicate>false</is_duplicate>
<duplicate_id></duplicate_id>
<confidence>0.90</confidence>
<reason>端点不同：候选项是 /api/search，现有项是 /api/login</reason>
</dedupe_result>

规则：
- is_duplicate 必须是严格的 "true" 或 "false"（小写）
- duplicate_id 必须是已有报告中的确切 ID，如果不是重复的则为空
- confidence 必须是小数（你对此判断的信心程度）
- reason 必须是具体的解释，说明端点/参数/根因
- 不要在 <dedupe_result> 标签之外包含任何文本"""


def _prepare_report_for_comparison(report: dict[str, Any]) -> dict[str, Any]:
    relevant_fields = [
        "id",
        "title",
        "description",
        "impact",
        "target",
        "technical_analysis",
        "poc_description",
        "endpoint",
        "method",
    ]

    cleaned = {}
    for field in relevant_fields:
        if report.get(field):
            value = report[field]
            if isinstance(value, str) and len(value) > 8000:
                value = value[:8000] + "...[truncated]"
            cleaned[field] = value

    return cleaned


def _extract_xml_field(content: str, field: str) -> str:
    pattern = rf"<{field}>(.*?)</{field}>"
    match = re.search(pattern, content, re.DOTALL | re.IGNORECASE)
    if match:
        return match.group(1).strip()
    return ""


def _parse_dedupe_response(content: str) -> dict[str, Any]:
    result_match = re.search(
        r"<dedupe_result>(.*?)</dedupe_result>", content, re.DOTALL | re.IGNORECASE
    )

    if not result_match:
        logger.warning(f"No <dedupe_result> block found in response: {content[:500]}")
        raise ValueError("No <dedupe_result> block found in response")

    result_content = result_match.group(1)

    is_duplicate_str = _extract_xml_field(result_content, "is_duplicate")
    duplicate_id = _extract_xml_field(result_content, "duplicate_id")
    confidence_str = _extract_xml_field(result_content, "confidence")
    reason = _extract_xml_field(result_content, "reason")

    is_duplicate = is_duplicate_str.lower() == "true"

    try:
        confidence = float(confidence_str) if confidence_str else 0.0
    except ValueError:
        confidence = 0.0

    return {
        "is_duplicate": is_duplicate,
        "duplicate_id": duplicate_id[:64] if duplicate_id else "",
        "confidence": confidence,
        "reason": reason[:500] if reason else "",
    }


def check_duplicate(
    candidate: dict[str, Any], existing_reports: list[dict[str, Any]]
) -> dict[str, Any]:
    if not existing_reports:
        return {
            "is_duplicate": False,
            "duplicate_id": "",
            "confidence": 1.0,
            "reason": "No existing reports to compare against",
        }

    try:
        candidate_cleaned = _prepare_report_for_comparison(candidate)
        existing_cleaned = [_prepare_report_for_comparison(r) for r in existing_reports]

        comparison_data = {"candidate": candidate_cleaned, "existing_reports": existing_cleaned}

        model_name, api_key, api_base = resolve_llm_config()
        litellm_model, _ = resolve_specter_model(model_name)
        litellm_model = litellm_model or model_name

        messages = [
            {"role": "system", "content": DEDUPE_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": (
                    f"Compare this candidate vulnerability against existing reports:\n\n"
                    f"{json.dumps(comparison_data, indent=2)}\n\n"
                    f"Respond with ONLY the <dedupe_result> XML block."
                ),
            },
        ]

        completion_kwargs: dict[str, Any] = {
            "model": litellm_model,
            "messages": messages,
            "timeout": 120,
        }
        if api_key:
            completion_kwargs["api_key"] = api_key
        if api_base:
            completion_kwargs["api_base"] = api_base

        response = call_llm_completion(completion_kwargs)

        content = response.choices[0].message.content
        if not content:
            return {
                "is_duplicate": False,
                "duplicate_id": "",
                "confidence": 0.0,
                "reason": "Empty response from LLM",
            }

        result = _parse_dedupe_response(content)

        logger.info(
            f"Deduplication check: is_duplicate={result['is_duplicate']}, "
            f"confidence={result['confidence']}, reason={result['reason'][:100]}"
        )

    except Exception as e:
        error_summary = describe_exception_briefly(e)
        logger.error("Deduplication check failed: %s", error_summary)
        return {
            "is_duplicate": False,
            "duplicate_id": "",
            "confidence": 0.0,
            "reason": f"Deduplication check failed: {error_summary}",
            "error": error_summary,
        }
    else:
        return result
