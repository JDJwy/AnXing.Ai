from typing import Optional

from app.modes.base import ModeConfig
from app.modes.c_project import C_PROJECT_CONFIG
from app.modes.web import WEB_CONFIG
from app.modes.pentest import PENTEST_CONFIG
from app.modes.afl import AFL_CONFIG

# 模式注册表
_MODES: dict[str, ModeConfig] = {}

# 支持的 scan_mode 可选值列表（供 CLI 参数校验使用）
VALID_SCAN_MODES = ["c_project", "web", "pentest", "afl"]

# 旧模式名称到新模式名称的映射表（向后兼容）
_LEGACY_MODE_MAP = {
    "quick": "c_project",
    "standard": "c_project",
    "deep": "c_project",
}


def register_mode(config: ModeConfig) -> None:
    """注册一个模式到注册表。

    Args:
        config: 模式配置实例。
    """
    _MODES[config.name] = config


# 自动注册所有模式
for _cfg in [C_PROJECT_CONFIG, WEB_CONFIG, PENTEST_CONFIG, AFL_CONFIG]:
    register_mode(_cfg)


def get_mode(name: str) -> Optional[ModeConfig]:
    """根据名称获取模式配置。

    Args:
        name: 模式名称，支持旧名称向后兼容映射。

    Returns:
        ModeConfig 实例，未找到返回 None。
    """
    # 尝试直接查找
    config = _MODES.get(name)
    if config is not None:
        return config

    # 向后兼容：映射旧名称
    mapped = _LEGACY_MODE_MAP.get(name)
    if mapped:
        return _MODES.get(mapped)

    return None


def get_all_modes() -> dict[str, ModeConfig]:
    """获取所有已注册的模式配置。"""
    return dict(_MODES)


def get_default_mode() -> str:
    """返回默认模式名称。"""
    return "c_project"


def validate_scan_mode(name: str) -> bool:
    """校验模式名称是否有效。"""
    if name in _MODES:
        return True
    return name in _LEGACY_MODE_MAP