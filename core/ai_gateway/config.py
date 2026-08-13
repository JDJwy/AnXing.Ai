from typing import TYPE_CHECKING, Any, Optional

from app.config import Config

if TYPE_CHECKING:
    from app.modes.base import ModeConfig


class LLMConfig:
    def __init__(
        self,
        model_name: str | None = None,
        enable_prompt_caching: bool = True,
        skills: list[str] | None = None,
        inline_skill_contents: dict[str, str] | None = None,
        timeout: int | None = None,
        scan_mode: str = "c_project",
    ):
        self.model_name = model_name or Config.get("specter_llm")

        if not self.model_name:
            raise ValueError("SPECTER_LLM environment variable must be set and not empty")

        self.enable_prompt_caching = enable_prompt_caching
        self.skills = skills or []
        self.inline_skill_contents = dict(inline_skill_contents or {})

        self.timeout = timeout or int(Config.get("llm_timeout") or "300")

        # 校验 scan_mode，只接受新模式名称
        from app.modes import get_mode, validate_scan_mode, get_default_mode
        if validate_scan_mode(scan_mode):
            self.scan_mode = scan_mode
        else:
            self.scan_mode = get_default_mode()

        # 延迟加载模式配置
        mode_config = get_mode(self.scan_mode)
        if mode_config:
            self._mode_config = mode_config
        else:
            from app.modes.c_project import C_PROJECT_CONFIG
            self._mode_config = C_PROJECT_CONFIG

    @property
    def mode_config(self) -> "ModeConfig":
        """返回模式配置对象。"""
        return self._mode_config
