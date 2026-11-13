import os

from app.modes.base import ModeConfig


def get_env_reasoning_effort(default: str = "high") -> str:
    """从环境变量获取 reasoning_effort。

    SPECTER_REASONING_EFFORT 可覆盖此设置；未设置则用 default。
    """
    val = os.getenv("SPECTER_REASONING_EFFORT")
    if val and val.strip():
        return val.strip()
    return default


# C 项目审计模式配置
C_PROJECT_CONFIG = ModeConfig(
    name="c_project",
    description="C/C++ 项目源代码安全审计，专注于内存安全漏洞",
    skill_dir="c_project",
    base_skills=["root_agent", "c_project"],
    # C 项目审计专用技能白名单
    allowed_skills={
        # 通用核心技能
        "root_agent",
        "c_project",
        # C 项目核心专用
        "buffer_overflow",
        "memory_safety",
        "format_string",
        "integer_overflow",
        "c_crypto_audit",
        "resource_exhaustion",
        "false_positive_elimination",
        "build_verification",
        "adversarial_verification",
        # C 项目新增专用
        "path_traversal",
        "command_injection",
        "file_operations",
        # 通用适用
        "race_conditions",
        "information_disclosure",
        # Rust unsafe/裸指针内存安全（按目标语言自动派生）
        "rust_unsafe",
        # 跨语言静态暴露类（硬编码凭证/密钥）
        "hardcoded_credentials",
    },
    # C 项目审计允许的工具
    allowed_tools={
        # 代码编辑类
        "str_replace_editor",
        "list_files",
        "search_files",
        "scan_secrets",
        # 命令执行类
        "terminal_execute",
        # 技能/agent 管理
        "load_skill",
        "create_agent",
        "agent_finish",
        "finish_scan",
        "wait_for_message",
        "think",
        "send_message_to_agent",
        # 漏洞报告类
        "create_vulnerability_report",
        "create_note",
        "update_note",
        # 任务跟踪类
        "create_todo",
        "list_todos",
        "update_todo",
        "mark_todo_done",
        "mark_todo_pending",
        "delete_todo",
        # 其他
        "python_action",
        "view_agent_graph",
    },
    reasoning_effort=get_env_reasoning_effort("high"),
    max_iterations=200,
    create_agent_max_skills=3,
    accepted_target_types={"repository", "local_code"},
)
