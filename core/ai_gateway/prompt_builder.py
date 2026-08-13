import hashlib
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

from core.foundation.logging import get_logger
from core.foundation.resource_paths import get_specter_resource_path
from core.skills import load_skills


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


def _get_mode_prompt_dir(mode_name: str) -> str | None:
    """获取模式专属提示词目录路径。

    目录存在时返回绝对路径字符串，不存在时返回 None。
    """
    prompts_root = get_specter_resource_path("prompts")
    mode_prompt_dir = prompts_root / "modes" / mode_name
    if mode_prompt_dir.exists():
        return str(mode_prompt_dir)
    return None


def _resolve_scan_mode(llm_config: Any) -> str:
    """从 llm_config 解析 scan_mode，优先从 mode_config 读取。"""
    if hasattr(llm_config, "mode_config") and llm_config.mode_config is not None:
        return llm_config.mode_config.name
    return getattr(llm_config, "scan_mode", "c_project")


def render_system_prompt(
    agent_name: str | None, llm_config: Any, skill_names_override: list[str] | None = None
) -> str:
    if not agent_name:
        return ""

    try:
        scan_mode = _resolve_scan_mode(llm_config)

        # 模式专属提示词路径（优先）
        mode_prompt_dir = _get_mode_prompt_dir(scan_mode)

        # 技能目录
        skills_dir = get_specter_resource_path("skills")

        logger.debug(
            "事件=prompt_paths 说明=加载提示词路径 字段=skills_dir=%s,mode_prompt_dir=%s,scan_mode=%s",
            skills_dir,
            mode_prompt_dir,
            scan_mode,
        )

        # Jinja2 加载器：优先模式专属目录，过滤 None 防止 FileSystemLoader 崩溃
        loader_paths = [p for p in [mode_prompt_dir, skills_dir] if p is not None]
        env = Environment(
            loader=FileSystemLoader(loader_paths),
            autoescape=select_autoescape(enabled_extensions=(), default_for_string=False),
        )

        base_skills = (
            list(skill_names_override)
            if skill_names_override is not None
            else list(llm_config.skills or [])
        )

        skills_to_load = _dedupe_preserve_order(base_skills)
        logger.debug(
            "事件=prompt_skills_request 说明=请求加载技能 字段=skills_to_load=%s,scan_mode=%s",
            skills_to_load,
            scan_mode,
        )

        inline_skill_contents = getattr(llm_config, "inline_skill_contents", {})
        if not isinstance(inline_skill_contents, dict):
            inline_skill_contents = {}
        injected_skill_content = {
            name: content
            for name, content in inline_skill_contents.items()
            if name in skills_to_load and isinstance(content, str) and content.strip()
        }
        builtin_skill_names = [name for name in skills_to_load if name not in injected_skill_content]

        # 任务级技能快照优先，未命中的名称继续按模式读取引擎内置技能。
        skill_content = dict(injected_skill_content)
        skill_content.update(load_skills(builtin_skill_names, mode_name=scan_mode))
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
            loaded_skills_count = len(loaded_skill_names)
            total_skill_chars = sum(len(v) for v in skill_content.values())
            logger.debug(
                "事件=prompt_skills_summary 说明=技能已加载待注入模板 字段=count=%s,total_chars=%s",
                loaded_skills_count,
                total_skill_chars,
            )
        else:
            logger.debug("事件=prompt_skills_summary 说明=无技能加载")

        env.globals["get_skill"] = lambda name: skill_content.get(name, "")

        result = env.get_template("system_prompt.jinja").render(
            loaded_skill_names=loaded_skill_names,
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
            "事件=prompt_render_stats 说明=系统提示词统计 字段=total_len=%s,total_lines=%s",
            total_len,
            total_lines,
        )
        logger.debug(
            "事件=prompt_render_hash 说明=系统提示词指纹 字段=prompt=%s",
            prompt_hash,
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
