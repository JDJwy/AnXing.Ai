import hashlib
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

from core.foundation.logging import get_logger
from core.foundation.resource_paths import get_specter_resource_path
from core.skills import load_skills
from core.capability_hub import get_tools_prompt


logger = get_logger(__name__)


def _first_line(text: str) -> str:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped[:120]
    return ""


def _short_hash(text: str) -> str:
    if not text:
        return ""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def _anchor_preview(text: str, anchor: str, span: int = 80) -> str:
    idx = text.find(anchor)
    if idx == -1:
        return ""
    start = max(0, idx - span)
    end = min(len(text), idx + len(anchor) + span)
    return text[start:end].replace("\n", "\\n")


def _sample_sections(text: str, width: int = 120) -> tuple[str, str, str]:
    if not text:
        return ("", "", "")
    if len(text) <= width * 3:
        begin = text[:width]
        middle = text[width : width * 2]
        end = text[-width:]
        return (
            begin.replace("\n", "\\n"),
            middle.replace("\n", "\\n"),
            end.replace("\n", "\\n"),
        )
    mid = len(text) // 2
    begin = text[:width]
    middle = text[mid - width // 2 : mid + width // 2]
    end = text[-width:]
    return (
        begin.replace("\n", "\\n"),
        middle.replace("\n", "\\n"),
        end.replace("\n", "\\n"),
    )


def _dedupe_preserve_order(items: list[str]) -> list[str]:
    deduped: list[str] = []
    seen: set[str] = set()
    for item in items:
        if item in seen:
            continue
        deduped.append(item)
        seen.add(item)
    return deduped


def render_system_prompt(
    agent_name: str | None, llm_config: Any, skill_names_override: list[str] | None = None
) -> str:
    if not agent_name:
        return ""

    try:
        prompt_dir = get_specter_resource_path("agents", agent_name)
        skills_dir = get_specter_resource_path("skills")
        logger.debug(
            "事件=prompt_paths 说明=加载提示词路径 字段=prompt_dir=%s,skills_dir=%s",
            prompt_dir,
            skills_dir,
        )
        env = Environment(
            loader=FileSystemLoader([prompt_dir, skills_dir]),
            autoescape=select_autoescape(enabled_extensions=(), default_for_string=False),
        )

        tools_prompt = get_tools_prompt()

        base_skills = (
            list(skill_names_override)
            if skill_names_override is not None
            else list(llm_config.skills or [])
        )
        skills_to_load = _dedupe_preserve_order(
            [
                *base_skills,
                "techniques/code_rag",
                f"scan_modes/{llm_config.scan_mode}",
            ]
        )
        logger.debug(
            "事件=prompt_skills_request 说明=请求加载技能 字段=skills_to_load=%s,scan_mode=%s",
            skills_to_load,
            llm_config.scan_mode,
        )
        skill_content = load_skills(skills_to_load)
        loaded_skill_names = list(skill_content.keys())
        loaded_set = set(loaded_skill_names)
        missing = []
        for name in skills_to_load:
            key = name[:-3] if name.endswith(".md") else name
            key = key.replace("\\", "/")
            if key not in loaded_set:
                missing.append(key)

        skill_previews = {k: _first_line(v) for k, v in skill_content.items()}
        total_skill_chars = sum(len(v) for v in skill_content.values())
        logger.debug(
            "事件=prompt_skills_loaded 说明=技能加载结果 字段=loaded=%s,missing=%s,count=%s,total_chars=%s,skill_previews=%s",
            loaded_skill_names,
            missing,
            len(loaded_skill_names),
            total_skill_chars,
            skill_previews,
        )
        if loaded_skill_names:
            skills_parts = ["<specialized_knowledge>"]
            for name in loaded_skill_names:
                skills_parts.append(f"<{name}>")
                skills_parts.append(skill_content.get(name, ""))
                skills_parts.append(f"</{name}>")
            skills_parts.append("</specialized_knowledge>")
            skills_block = "\n".join(skills_parts)
        else:
            skills_block = ""

        skills_len = len(skills_block)
        skills_lines = skills_block.count("\n") + 1 if skills_block else 0
        tools_len = len(tools_prompt)
        tools_lines = tools_prompt.count("\n") + 1 if tools_prompt else 0
        tools_count = tools_prompt.count("<tool name=")
        tools_hash = _short_hash(tools_prompt)
        skills_hash = _short_hash(skills_block)
        env.globals["get_skill"] = lambda name: skill_content.get(name, "")

        result = env.get_template("system_prompt.jinja").render(
            get_tools_prompt=lambda: tools_prompt,
            loaded_skill_names=loaded_skill_names,
            skills=skill_content,
        )
        prompt_text = str(result)
        total_len = len(prompt_text)
        total_lines = prompt_text.count("\n") + 1 if prompt_text else 0
        prompt_hash = _short_hash(prompt_text)
        anchor_tool_start = _anchor_preview(prompt_text, "<tool_usage>")
        anchor_tool_end = _anchor_preview(prompt_text, "</tool_usage>")
        anchor_skills = _anchor_preview(prompt_text, "<specialized_knowledge>")
        sample_begin, sample_middle, sample_end = _sample_sections(prompt_text)
        logger.debug(
            "事件=prompt_render_stats 说明=系统提示词统计 字段=total_len=%s,total_lines=%s,tools_len=%s,tools_lines=%s,skills_len=%s,skills_lines=%s,tools_count=%s",
            total_len,
            total_lines,
            tools_len,
            tools_lines,
            skills_len,
            skills_lines,
            tools_count,
        )
        logger.debug(
            "事件=prompt_render_hash 说明=系统提示词指纹 字段=prompt=%s,tools=%s,skills=%s",
            prompt_hash,
            tools_hash,
            skills_hash,
        )
        logger.debug(
            "事件=prompt_render_anchors 说明=关键锚点预览 字段=tool_usage_start=%s,tool_usage_end=%s,skills_start=%s",
            anchor_tool_start,
            anchor_tool_end,
            anchor_skills,
        )
        logger.debug(
            "事件=prompt_render_sample 说明=系统提示词采样 字段=begin=%s,middle=%s,end=%s",
            sample_begin,
            sample_middle,
            sample_end,
        )
        return prompt_text
    except Exception as e:  # noqa: BLE001
        logger.error("事件=prompt_load 说明=加载 system prompt 失败 字段=error=%s", e)
        return ""
