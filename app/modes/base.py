from dataclasses import dataclass, field
from typing import Optional


@dataclass
class ModeConfig:
    """模式配置基类，定义每个扫描模式的所有配置项。

    每个模式（c_project/web/pentest/afl）通过实例化本类来声明：
    - 系统提示词模板路径
    - 可用技能（skills）白名单
    - 可用工具（tools）白名单
    - 运行时参数（推理强度、迭代上限等）
    """

    # ---- 基础元数据 ----
    name: str  # 模式名称（唯一标识，如 "c_project"、"web"）
    description: str = ""  # 模式描述

    # ---- 系统提示词 ----
    system_prompt_path: str = "system_prompt.jinja"  # 相对于 prompts/modes/{name}/ 的模板路径

    # ---- 技能相关 ----
    skill_dir: str = ""  # 技能目录名（默认等于 name）
    base_skills: list[str] = field(default_factory=lambda: ["root_agent"])  # 自动加载的基础技能
    allowed_skills: set[str] | None = None  # 技能白名单（None=全部允许）

    # ---- 工具相关 ----
    allowed_tools: set[str] | None = None  # 工具白名单（None=全部允许）

    # ---- 运行时参数 ----
    reasoning_effort: str = "high"  # 推理努力度：low / medium / high / xhigh
    max_iterations: int = 200  # 最大迭代次数
    create_agent_max_skills: int = 3  # 创建子 agent 的最大技能数

    # ---- 目标类型校验 ----
    accepted_target_types: set[str] = field(
        default_factory=lambda: {"repository", "local_code"}
    )  # 该模式接受的目标类型

    def __post_init__(self):
        if not self.skill_dir:
            self.skill_dir = self.name

    # ---- 辅助方法 ----

    def allowed_tool_names(self) -> list[str]:
        """返回模式允许的工具名称列表，供 get_openai_tools_format() 过滤。

        Returns:
            工具名称列表；空列表表示允许全部。
        """
        if self.allowed_tools is None:
            return []
        return sorted(self.allowed_tools)

    def filter_skills(self, all_skills: set[str]) -> set[str]:
        """根据白名单过滤技能集合。

        Args:
            all_skills: 系统中所有可用的技能名称集合。

        Returns:
            过滤后的技能名称集合。
        """
        if self.allowed_skills is None:
            return all_skills
        return all_skills & self.allowed_skills

    def is_skill_allowed(self, skill_name: str) -> bool:
        """检查单个技能是否在白名单中。"""
        if self.allowed_skills is None:
            return True
        return skill_name in self.allowed_skills

    def is_tool_allowed(self, tool_name: str) -> bool:
        """检查单个工具是否在白名单中。"""
        if self.allowed_tools is None:
            return True
        return tool_name in self.allowed_tools

    def is_target_type_accepted(self, target_type: str) -> bool:
        """检查目标类型是否被该模式接受。"""
        return target_type in self.accepted_target_types
