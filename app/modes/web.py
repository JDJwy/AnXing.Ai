from app.modes.base import ModeConfig
from app.modes.c_project import get_env_reasoning_effort


# Web 白盒审计模式配置
WEB_CONFIG = ModeConfig(
    name="web",
    description="Web 应用源码安全审计，专注于 Web 漏洞检测",
    skill_dir="web",
    base_skills=["root_agent", "web"],
    # Web 白盒审计技能白名单（含 mapping 和 tooling 分类）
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
        "hardcoded_credentials",
        "websocket_attack_surface",
        "cross_origin_policy_abuse",
        "multi_factor_evasion",
        "subdomain_takeover",
        "ui_redress_attacks",
        "dependency_rules",
        "config_rules",
        "code_quality_rules",
        # mapping 类：框架和技术栈
        "fastapi",
        "graphql",
        "nextjs",
        "kubernetes",
        "supabase",
        "firebase_firestore",
        # tooling 类：工具使用指南
        "ffuf",
        "sqlmap",
        "nuclei",
        "httpx",
        "katana",
        "naabu",
        "nmap",
        "subfinder",
        "agent_browser",
        "python",
    },
    # Web 白盒审计允许的工具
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
        "list_notes",
        "delete_note",
        # 任务跟踪类
        "create_todo",
        "list_todos",
        "update_todo",
        "mark_todo_done",
        "mark_todo_pending",
        "delete_todo",
        # 代理流量工具
        "list_requests",
        "view_request",
        "send_request",
        "repeat_request",
        "scope_rules",
        "list_sitemap",
        "view_sitemap_entry",
        # 浏览器和搜索
        "browser_action",
        "web_search",
        # 其他
        "python_action",
        "view_agent_graph",
    },
    reasoning_effort=get_env_reasoning_effort("high"),
    max_iterations=200,
    create_agent_max_skills=3,
    accepted_target_types={"repository", "local_code"},
)
