from app.modes.base import ModeConfig
from app.modes.c_project import get_env_reasoning_effort


# AFL 模糊测试模式配置
AFL_CONFIG = ModeConfig(
    name="afl",
    description="AFL 模糊测试（支持源码编译 fuzz 和二进制直接 fuzz）",
    skill_dir="afl",
    base_skills=["root_agent", "afl"],
    # AFL fuzz 技能白名单
    allowed_skills={
        # intake 类
        "root_agent",
        "afl",
        "deep",
        "quick",
        "standard",
        # AFL fuzz 专用技能
        "fuzz_strategy",
        "crash_analysis",
        # 相关安全知识
        "buffer_overflow",
        "memory_safety",
        "format_string",
        "integer_overflow",
        "race_conditions",
    },
    # AFL fuzz 允许的工具（对齐系统中实际注册的 24 个工具名）
    allowed_tools={
        # 代码编辑类（编译 fuzz harness 需要）
        "str_replace_editor",
        "list_files",
        "search_files",
        # 命令执行类（AFL 运行）
        "terminal_execute",
        # 技能/agent 管理
        "load_skill",
        "create_agent",
        "agent_finish",
        "finish_scan",
        "wait_for_message",
        "think",
        "send_message_to_agent",
        # 分析记录类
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
    max_iterations=500,  # AFL fuzz 需要长时间运行
    create_agent_max_skills=2,
    # afl 接受源码、仓库、二进制文件
    accepted_target_types={"repository", "local_code"},
)