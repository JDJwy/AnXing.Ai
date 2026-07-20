from app.modes.base import ModeConfig
from app.modes.c_project import get_env_reasoning_effort


# Web 白盒审计模式配置
WEB_CONFIG = ModeConfig(
    name="web",
    description="Web 应用源码安全审计，专注于 Web 漏洞检测",
    skill_dir="web",
    base_skills=["root_agent", "web"],
    # Web 白盒审计技能白名单
    allowed_skills={
        # intake 类
        "root_agent",
        "web",
        "deep",
        "quick",
        "standard",
        # validation 类：Web 安全漏洞
        "sql_injection",
        "xss",
        "ssrf",
        "xxe",
        "csrf",
        "ssti",
        "rce",
        "path_traversal_lfi_rfi",
        "idor",
        "open_redirect",
        "insecure_file_uploads",
        "header_injection",
        "http_request_smuggling",
        "authentication_jwt",
        "broken_function_level_authorization",
        "business_logic",
        "boundary_condition_bypass",
        "mass_assignment",
        "nosql_injection",
        "js_prototype_chain_abuse",
        "race_conditions",
        "information_disclosure",
        "websocket_attack_surface",
        "cross_origin_policy_abuse",
        "multi_factor_evasion",
        "subdomain_takeover",
        "ui_redress_attacks",
        "dependency_rules",
        "config_rules",
        "code_quality_rules",
    },
    # Web 白盒审计允许的工具（对齐系统中实际注册的 24 个工具名）
    allowed_tools={
        # 代码编辑类
        "str_replace_editor",
        "list_files",
        "search_files",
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