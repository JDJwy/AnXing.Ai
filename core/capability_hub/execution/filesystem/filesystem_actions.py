import contextlib
import json
import re
from pathlib import Path
from typing import Any, cast

from core.capability_hub.capability_registry import register_tool


# ============================================================================
# 文件系统过滤配置 - 源头控制
# ============================================================================
# 默认排除的目录和文件模式，避免无关数据占用小模型上下文窗口
DEFAULT_EXCLUDE_PATTERNS = [
    # VCS 版本控制系统目录
    "-not -path '*/.git/*'",
    "-not -path '*/.svn/*'",
    "-not -path '*/.hg/*'",
    "-not -path '*/.bzr/*'",

    # IDE 和编辑器配置目录
    "-not -path '*/.idea/*'",
    "-not -path '*/.vscode/*'",
    "-not -path '*/.history/*'",
    "-not -path '*/.eclipse/*'",
    "-not -path '*/.settings/*'",

    # 依赖管理目录
    "-not -path '*/node_modules/*'",
    "-not -path '*/vendor/*'",         # PHP Composer
    "-not -path '*/Pods/*'",           # iOS CocoaPods
    "-not -path '*/Carthage/*'",       # iOS Carthage
    "-not -path '*/Packages/*'",       # Swift Packages

    # Python 相关
    "-not -path '*/__pycache__/*'",
    "-not -path '*/.pytest_cache/*'",
    "-not -path '*/.mypy_cache/*'",
    "-not -path '*/.ruff_cache/*'",
    "-not -path '*/.pyre/*'",
    "-not -path '*/.pytype/*'",
    "-not -path '*/.tox/*'",
    "-not -path '*/.nox/*'",
    "-not -path '*/.venv/*'",
    "-not -path '*/venv/*'",
    "-not -path '*/env/*'",
    "-not -path '*/.conda/*'",

    # 构建产物目录
    "-not -path '*/target/*'",        # Rust、Java、Scala
    "-not -path '*/build/*'",
    "-not -path '*/dist/*'",
    "-not -path '*/out/*'",
    "-not -path '*/bin/*'",
    "-not -path '*/obj/*'",
    "-not -path '*/.gradle/*'",
    "-not -path '*/.mvn/*'",

    # 测试覆盖率报告
    "-not -path '*/coverage/*'",
    "-not -path '*/htmlcov/*'",
    "-not -path '*/.coverage/*'",

    # 缓存和临时目录
    "-not -path '*/.cache/*'",
    "-not -path '*/tmp/*'",
    "-not -path '*/temp/*'",

    # 日志目录
    "-not -path '*/logs/*'",
    "-not -path '*/log/*'",

    # Python 包和编译产物（文件级别）
    "-not -name '*.egg-info'",
    "-not -name '*.whl'",
    "-not -name '*.pyc'",
    "-not -name '*.pyo'",

    # 系统文件
    "-not -name '.DS_Store'",
    "-not -name 'Thumbs.db'",
    "-not -name '*.swp'",
    "-not -name '*.swo'",
    "-not -name '*~'",
]

# ============================================================================
# 结果优化配置 - 智能截断
# ============================================================================
# 优先保留的文件模式（源代码、配置文件、项目文件）
HIGH_PRIORITY_PATTERNS = re.compile(
    r'(Makefile|CMakeLists|\.c$|\.h$|\.cpp$|\.hpp$|\.cc$|\.cxx$|'
    r'\.py$|\.pyi$|\.js$|\.ts$|\.jsx$|\.tsx$|\.mjs$|\.cjs$|'
    r'\.java$|\.kt$|\.kts$|\.scala$|\.go$|\.rs$|\.rb$|\.php$|'
    r'\.json$|\.yaml$|\.yml$|\.toml$|\.ini$|\.conf$|\.cfg$|\.env$|'
    r'README|LICENSE|CHANGELOG|NOTICE|AUTHORS|'
    r'setup\.py|setup\.cfg|pyproject\.toml|requirements\.txt|package\.json|Cargo\.toml|go\.mod|pom\.xml|build\.gradle)'
)

# 低优先级文件模式（应该被排除或截断的）
LOW_PRIORITY_PATTERNS = re.compile(
    r'(\.git/|\.svn/|\.hg/|node_modules/|vendor/|Pods/|__pycache__/|'
    r'\.pytest_cache/|\.mypy_cache/|\.tox/|\.venv/|venv/|env/|'
    r'target/|build/|dist/|bin/|obj/|coverage/|htmlcov/|'
    r'\.cache/|\.idea/|\.vscode/|\.history/|'
    r'\.pyc$|\.pyo$|\.o$|\.obj$|\.a$|\.so$|\.dylib$|\.dll$|\.lib$|'
    r'\.log$|\.tmp$|\.bak$|\.swp$|\.swo$|\.DS_Store|Thumbs\.db|'
    r'\.egg-info$|\.whl$)'
)


def _parse_file_editor_output(output: str) -> dict[str, Any]:
    try:
        pattern = r"<oh_aci_output_[^>]+>\n(.*?)\n</oh_aci_output_[^>]+>"
        match = re.search(pattern, output, re.DOTALL)

        if match:
            json_str = match.group(1)
            data = json.loads(json_str)
            return cast("dict[str, Any]", data)
        return {"output": output, "error": None}
    except (json.JSONDecodeError, AttributeError):
        return {"output": output, "error": None}


@register_tool
def str_replace_editor(
    command: str,
    path: str,
    file_text: str | None = None,
    view_range: list[int] | None = None,
    old_str: str | None = None,
    new_str: str | None = None,
    insert_line: int | None = None,
) -> dict[str, Any]:
    from openhands_aci import file_editor

    try:
        path_obj = Path(path)
        if not path_obj.is_absolute():
            path = str(Path("/workspace") / path_obj)

        result = file_editor(
            command=command,
            path=path,
            file_text=file_text,
            view_range=view_range,
            old_str=old_str,
            new_str=new_str,
            insert_line=insert_line,
        )

        parsed = _parse_file_editor_output(result)

        if parsed.get("error"):
            return {"error": parsed["error"]}

        return {"content": parsed.get("output", result)}

    except (OSError, ValueError) as e:
        return {"error": f"Error in {command} operation: {e!s}"}


def _prioritize_file_list(items: list[str], max_count: int = 500) -> tuple[list[str], list[str]]:
    """智能截断文件列表，优先保留源代码和配置文件。

    当文件列表过长时，按优先级分类：
    1. 高优先级：源代码、配置文件、项目文件（如 Makefile、*.c、*.py）
    2. 普通优先级：其他文件
    3. 低优先级：缓存、编译产物、IDE 配置等（应被排除）

    注意：此函数作为第二道防线，用于处理那些没有被源头过滤掉的边界情况。
    例如：用户自定义排除模式时可能遗漏，或者文件名符合低优先级模式但不在排除规则中。

    Args:
        items: 原始文件列表
        max_count: 最大保留数量

    Returns:
        (保留列表, 排除列表)
    """
    if len(items) <= max_count:
        return items, []

    high_priority: list[str] = []
    normal_priority: list[str] = []
    low_priority: list[str] = []

    for item in items:
        # 低优先级（缓存、编译产物等）- 作为兜底过滤
        if LOW_PRIORITY_PATTERNS.search(item):
            low_priority.append(item)
        # 高优先级（源代码、配置、项目文件）
        elif HIGH_PRIORITY_PATTERNS.search(item):
            high_priority.append(item)
        # 普通优先级
        else:
            normal_priority.append(item)

    # 组装结果：优先高优先级，其次普通优先级
    result: list[str] = []
    result.extend(high_priority[:max_count])
    remaining = max_count - len(result)
    if remaining > 0:
        result.extend(normal_priority[:remaining])

    # 计算被排除的文件
    excluded = (
        low_priority +
        normal_priority[len(result) - len(high_priority):] +
        high_priority[max_count:]
    )

    return result, excluded


@register_tool
def list_files(
    path: str,
    recursive: bool = False,
    exclude_patterns: list[str] | None = None,
    max_results: int = 500,
    smart_truncate: bool = True,
) -> dict[str, Any]:
    """列出指定目录中的文件和目录。

    默认会排除 VCS 目录、IDE 配置、依赖目录、构建产物、缓存等无关文件，
    以减少输出量并保护小模型上下文窗口。

    Args:
        path: 要列出的目录路径
        recursive: 是否递归列出文件
        exclude_patterns: 自定义排除模式列表（如 ["-not -path '*/.git/*'"]），
                          None 则使用 DEFAULT_EXCLUDE_PATTERNS
        max_results: 最大返回结果数，默认 500
        smart_truncate: 是否启用智能截断（优先保留源代码、配置文件），默认 True

    Returns:
        包含 files、directories、统计信息及截断信息的字典
    """
    from openhands_aci.utils.shell import run_shell_cmd

    try:
        path_obj = Path(path)
        if not path_obj.is_absolute():
            path = str(Path("/workspace") / path_obj)
            path_obj = Path(path)

        if not path_obj.exists():
            return {"error": f"Directory not found: {path}"}

        if not path_obj.is_dir():
            return {"error": f"Path is not a directory: {path}"}

        # 构建命令
        if recursive:
            # 使用排除模式过滤无关目录和文件（方案一：源头控制）
            exclude = exclude_patterns if exclude_patterns is not None else DEFAULT_EXCLUDE_PATTERNS
            exclude_str = " ".join(exclude)
            # 先获取足够多的结果，后续再做智能截断
            # max_results 用于限制 find 的输出，避免超大项目耗尽内存
            cmd = f"find '{path}' {exclude_str} -type f -o -type d | head -{max_results}"
        else:
            # 非递归时直接 ls，但过滤掉明显的无关文件
            cmd = f"ls -1a '{path}' | grep -v -E '(^\\.git$|^\\.svn$|^\\.hg$|^\\.idea$|^\\.vscode$|^\\.DS_Store$|^node_modules$|^__pycache__$|^\\.venv$|^venv$|^env$|^\\.pyc$|^\\.pyo$)'"

        exit_code, stdout, stderr = run_shell_cmd(cmd)

        if exit_code != 0:
            return {"error": f"Error listing directory: {stderr}"}

        items = stdout.strip().split("\n") if stdout.strip() else []

        # 方案三：智能截断（仅在 recursive 且启用 smart_truncate 时）
        # 关键改进：从 find 返回的全部结果中智能筛选，而不是简单截断
        truncated = False
        excluded_count = 0
        original_count = len(items)
        final_max_count = 500  # 最终返回的最大文件数

        if recursive and smart_truncate and len(items) > final_max_count:
            prioritized, excluded = _prioritize_file_list(items, max_count=final_max_count)
            items = prioritized
            excluded_count = len(excluded)
            truncated = True
            # 日志记录截断信息
            import logging
            logging.getLogger(__name__).info(
                "list_files 智能截断: 原始 %d 项 -> 保留 %d 项, 排除 %d 项 (低优先级文件)",
                original_count, len(items), excluded_count
            )

        files = []
        dirs = []

        for item in items:
            item_path = item if recursive else str(Path(path) / item)
            item_path_obj = Path(item_path)

            if item_path_obj.is_file():
                files.append(item)
            elif item_path_obj.is_dir():
                dirs.append(item)

        return {
            "files": sorted(files),
            "directories": sorted(dirs),
            "total_files": len(files),
            "total_dirs": len(dirs),
            "path": path,
            "recursive": recursive,
            "truncated": truncated,
            "original_count": original_count if truncated else len(items),
            "excluded_count": excluded_count if truncated else 0,
        }

    except (OSError, ValueError) as e:
        return {"error": f"Error listing directory: {e!s}"}


@register_tool
def search_files(
    path: str,
    regex: str,
    file_pattern: str = "*",
) -> dict[str, Any]:
    from openhands_aci.utils.shell import run_shell_cmd

    try:
        path_obj = Path(path)
        if not path_obj.is_absolute():
            path = str(Path("/workspace") / path_obj)

        if not Path(path).exists():
            return {"error": f"Directory not found: {path}"}

        escaped_regex = regex.replace("'", "'\"'\"'")

        cmd = f"rg --line-number --glob '{file_pattern}' '{escaped_regex}' '{path}'"

        exit_code, stdout, stderr = run_shell_cmd(cmd)

        if exit_code not in {0, 1}:
            return {"error": f"Error searching files: {stderr}"}
        return {"output": stdout if stdout else "No matches found"}

    except (OSError, ValueError) as e:
        return {"error": f"Error searching files: {e!s}"}


# ============================================================================
# 密钥/凭证确定性预扫 - 静态暴露类发现的补充通道
# ============================================================================
# 该工具只返回“候选”而不是结论：命中行会脱敏，且不返回完整值；
# 模型需要按 hardcoded_credentials 技能逐条读取原始行进行判定。
_SECRET_SCAN_EXCLUDE_GLOBS = (
    "!**/.git/**",
    "!**/.svn/**",
    "!**/.hg/**",
    "!**/node_modules/**",
    "!**/vendor/**",
    "!**/Pods/**",
    "!**/build/**",
    "!**/dist/**",
    "!**/target/**",
    "!**/__pycache__/**",
    "!**/.venv/**",
    "!**/venv/**",
    "!**/env/**",
    "!**/coverage/**",
    "!**/htmlcov/**",
    "!**/*.min.js",
    "!**/*.map",
)

_SECRET_SCAN_RULES: tuple[dict[str, str], ...] = (
    {
        "id": "php_define_secret",
        "regex": (
            r"define\s*\(\s*['\"][A-Za-z0-9_]*"
            r"(?:PASS|PWD|SECRET|KEY|TOKEN|CREDENTIAL)[A-Za-z0-9_]*['\"]"
            r"\s*,\s*['\"][^'\"]{6,}['\"]"
        ),
        "confidence": "high",
    },
    {
        "id": "php_array_secret",
        "regex": (
            r"['\"][A-Za-z0-9_]*"
            r"(?:pass|pwd|secret|key|token|credential)[A-Za-z0-9_]*['\"]"
            r"\s*=>\s*['\"][^'\"]{6,}['\"]"
        ),
        "confidence": "high",
    },
    {
        "id": "provider_api_key",
        "regex": (
            r"(?i)\b(?:AKIA|ASIA|ghp_|gho_|github_pat_|glpat-|xox[baprs]-|sk-|AIza)"
            r"[-_A-Za-z0-9]{12,}\b"
        ),
        "confidence": "high",
    },
    {
        "id": "private_key_block",
        "regex": (
            r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |ENCRYPTED |OPENPGP )?"
            r"PRIVATE KEY-----"
        ),
        "confidence": "high",
    },
    {
        "id": "connection_string",
        "regex": (
            r"(?i)(?:mysql|postgres(?:ql)?|mongodb(?:\+srv)?|redis|rediss|"
            r"amqp|mssql|jdbc:[a-z0-9]+)://[^:\s/'\"]+:[^@\s/'\"]+@[^\s'\"]+"
        ),
        "confidence": "high",
    },
    {
        "id": "quoted_secret_assignment",
        "regex": (
            r"(?i)\b[A-Za-z0-9_]*(?:pass|pwd|secret|key|token|credential)"
            r"[A-Za-z0-9_]*\s*[:=]\s*['\"][^'\"]{6,}['\"]"
        ),
        "confidence": "medium",
    },
    {
        "id": "config_secret_assignment",
        "regex": (
            r"(?i)^\s*(?:export\s+)?[A-Za-z0-9_.-]*"
            r"(?:pass|pwd|secret|key|token|credential)[A-Za-z0-9_.-]*"
            r"\s*[:=]\s*[^\s#'\"]{6,}\s*$"
        ),
        "confidence": "medium",
    },
)

_SECRET_RULES_BY_ID = {rule["id"]: rule for rule in _SECRET_SCAN_RULES}
_SECRET_ASSIGNMENT_RULES = frozenset(
    {
        "php_define_secret",
        "php_array_secret",
        "quoted_secret_assignment",
        "config_secret_assignment",
    }
)

_SECRET_PLACEHOLDER_VALUES = frozenset(
    {
        "changeme",
        "change_me",
        "change-me",
        "password",
        "passwd",
        "pwd",
        "secret",
        "your_password_here",
        "yourpassword",
        "your_secret",
        "your_secret_here",
        "example",
        "dummy",
        "test",
        "sample",
        "placeholder",
        "todo",
        "none",
        "null",
        "true",
        "false",
        "utf8",
        "utf-8",
        "localhost",
        "127.0.0.1",
        "default",
        "undefined",
    }
)

_SECRET_ENV_REF_PATTERN = re.compile(
    r"(?i)(?:getenv\s*\(|\$_ENV|\$_SERVER|\$[A-Za-z_][A-Za-z0-9_]*\b|"
    r"os\.environ|process\.env|env\s*\(|\$\{[^}]+\}|\{\{.*?\}\}|"
    r"%[A-Za-z_][A-Za-z0-9_]*%)"
)

_SECRET_TEST_PATH_PATTERN = re.compile(
    r"(?i)(?:^|/)(?:tests?|spec|specs|fixtures?|examples?|samples?|docs?|mocks?)(?:/|$)"
)


def _is_placeholder_secret(value: str) -> bool:  # noqa: PLR0911
    """判断值是否为占位符、环境变量引用或明显非机密内容。"""
    if not value:
        return True
    cleaned = value.strip().strip("'\"")
    if len(cleaned) < 6:
        return True
    lowered = cleaned.lower()
    if lowered in _SECRET_PLACEHOLDER_VALUES:
        return True
    if cleaned.startswith(("<", "${", "{{", "%(")) or cleaned.endswith(">"):
        return True
    if re.fullmatch(r"[xX*.\-_]+", cleaned):
        return True
    if len(set(cleaned)) == 1:
        return True
    if _SECRET_ENV_REF_PATTERN.search(cleaned):
        return True
    return bool(re.match(r"^(?:https?://|/|\./|\.\./|[A-Za-z]:\\)", cleaned))


def _mask_secret_value(value: str, rule_id: str) -> str:
    """脱敏返回值；绝不返回完整密钥。"""
    cleaned = value.strip()
    if rule_id == "connection_string":
        # 贪婪匹配到最后一个 @，兼容口令本身含 @ 的连接串，避免只遮住前半段。
        return re.sub(r"(://[^:/@\s]+:)(.*)(@)", r"\1***\3", cleaned)
    if rule_id == "private_key_block":
        return cleaned
    if len(cleaned) < 10:
        return "*" * len(cleaned)
    return f"{cleaned[:3]}***{cleaned[-2:]}"


def _extract_secret_name_value(  # noqa: PLR0911
    rule_id: str, matched_text: str
) -> tuple[str, str]:
    """从命中片段中提取名称与值。"""
    if rule_id == "php_define_secret":
        match = re.search(
            r"define\s*\(\s*['\"]([A-Za-z0-9_]+)['\"]\s*,\s*['\"]([^'\"]+)['\"]",
            matched_text,
        )
        if match:
            return match.group(1), match.group(2)
    elif rule_id == "php_array_secret":
        match = re.search(
            r"['\"]([A-Za-z0-9_]+)['\"]\s*=>\s*['\"]([^'\"]+)['\"]",
            matched_text,
        )
        if match:
            return match.group(1), match.group(2)
    elif rule_id in {"quoted_secret_assignment", "config_secret_assignment"}:
        match = re.search(
            r"([A-Za-z0-9_.-]+)\s*[:=]\s*['\"]?([^'\"\s#]+)",
            matched_text,
        )
        if match:
            return match.group(1), match.group(2)
    elif rule_id == "connection_string":
        return "connection_string", re.sub(r"[),;]+$", "", matched_text)
    elif rule_id == "private_key_block":
        return "private_key", matched_text
    elif rule_id == "provider_api_key":
        return "provider_api_key", matched_text
    return "secret", matched_text


def _classify_secret_match(line_text: str) -> tuple[str, str, str] | None:
    """按规则顺序识别一行中的密钥候选，返回 (rule, name, value)。"""
    for rule in _SECRET_SCAN_RULES:
        match = re.search(rule["regex"], line_text)
        if match:
            name, value = _extract_secret_name_value(rule["id"], match.group(0))
            return rule["id"], name, value
    return None


def _parse_rg_json_matches(stdout: str) -> tuple[list[dict[str, Any]], bool]:
    """解析 `rg --json` 输出，返回 (匹配列表, 是否被截断)。

    使用 JSON 格式是为了正确处理带冒号的路径（`path:line:content` 无法可靠拆分）。
    对截断标记、非法 JSON 行做跳过处理，避免沙箱输出裁剪导致整个工具失败。
    """
    matches: list[dict[str, Any]] = []
    clipped = False
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if "<response clipped>" in line or line.startswith("<response"):
            clipped = True
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue
        if payload.get("type") != "match":
            continue
        data = payload.get("data")
        if not isinstance(data, dict):
            continue
        path_info = data.get("path")
        if not isinstance(path_info, dict):
            path_info = {}
        file_path = path_info.get("text") or ""
        if not file_path and path_info.get("bytes"):
            with contextlib.suppress(Exception):
                import base64

                file_path = base64.b64decode(path_info["bytes"]).decode("utf-8", "replace")
        lines_info = data.get("lines")
        if not isinstance(lines_info, dict):
            lines_info = {}
        line_text = lines_info.get("text") or ""
        if not line_text and lines_info.get("bytes"):
            with contextlib.suppress(Exception):
                import base64

                line_text = base64.b64decode(lines_info["bytes"]).decode("utf-8", "replace")
        line_number = data.get("line_number")
        if not file_path or not line_number:
            continue
        try:
            parsed_line_number = int(line_number)
        except (TypeError, ValueError):
            continue
        matches.append(
            {
                "file": file_path,
                "line": parsed_line_number,
                "text": line_text.rstrip("\r\n"),
            }
        )
    return matches, clipped


def _build_secret_scan_command(path: str) -> str:
    """构建单次 rg 扫描命令；路径和正则都经过 shell 转义。"""
    import shlex

    parts = [
        "rg",
        "--json",
        "--line-number",
        "--no-heading",
        "--color",
        "never",
        "--hidden",
        "--no-ignore",
        "--max-count",
        "20",
        "--max-columns",
        "500",
        "--max-filesize",
        "2M",
    ]
    for glob in _SECRET_SCAN_EXCLUDE_GLOBS:
        parts.extend(["--glob", glob])
    for rule in _SECRET_SCAN_RULES:
        parts.extend(["-e", rule["regex"]])
    parts.append("--")
    parts.append(path)
    return " ".join(shlex.quote(part) for part in parts)


def _relative_to_workspace(file_path: str) -> str:
    with contextlib.suppress(ValueError, OSError):
        return str(Path(file_path).resolve().relative_to(Path("/workspace"))).replace("\\", "/")
    return file_path.replace("\\", "/")


@register_tool
def scan_secrets(path: str, max_results: int = 40) -> dict[str, Any]:
    """确定性预扫源码/配置中的硬编码凭证候选。

    该工具只做规则匹配和脱敏，不代表漏洞已确认。候选需要模型用
    `search_files`/`str_replace_editor` 读取原始行后，按
    hardcoded_credentials 技能判定，再通过 create_vulnerability_report 的
    finding_class="exposure" 提交。
    """
    from openhands_aci.utils.shell import run_shell_cmd

    try:
        path_obj = Path(path)
        if not path_obj.is_absolute():
            path = str(Path("/workspace") / path_obj)

        if not Path(path).exists():
            return {"error": f"Directory not found: {path}"}
        if not Path(path).is_dir():
            return {"error": f"Path is not a directory: {path}"}

        if max_results is None or max_results <= 0:
            max_results = 40
        max_results = min(int(max_results), 100)

        cmd = _build_secret_scan_command(path)
        exit_code, stdout, stderr = run_shell_cmd(cmd)

        warnings: list[str] = []
        if exit_code not in {0, 1, 2}:
            return {
                "error": f"Error scanning secrets: {stderr or f'rg exited with {exit_code}'}"
            }
        if exit_code == 2:
            warnings.append("rg 返回码为 2，结果可能不完整，请检查目标路径权限或正则兼容性。")

        raw_matches, clipped = _parse_rg_json_matches(stdout or "")
        if clipped:
            warnings.append("工具输出被截断，结果可能不完整；可缩小路径或使用 search_files 补充。")

        candidates: list[dict[str, Any]] = []
        filtered_placeholders = 0
        filtered_duplicates = 0
        seen: set[tuple[str, int]] = set()

        for match in raw_matches:
            classified = _classify_secret_match(match["text"])
            if not classified:
                continue
            rule_id, name, value = classified
            if rule_id in _SECRET_ASSIGNMENT_RULES and _is_placeholder_secret(value):
                filtered_placeholders += 1
                continue

            dedupe_key = (match["file"], match["line"])
            if dedupe_key in seen:
                filtered_duplicates += 1
                continue
            seen.add(dedupe_key)

            is_test_path = bool(_SECRET_TEST_PATH_PATTERN.search(match["file"]))
            confidence = "low" if is_test_path else _SECRET_RULES_BY_ID[rule_id]["confidence"]
            candidates.append(
                {
                    "rule": rule_id,
                    "file": match["file"],
                    "relative_path": _relative_to_workspace(match["file"]),
                    "line": match["line"],
                    "name": name,
                    "value_preview": _mask_secret_value(value, rule_id),
                    "confidence": confidence,
                    "path_class": "test" if is_test_path else "production",
                }
            )

        confidence_rank = {"high": 0, "medium": 1, "low": 2}
        candidates.sort(
            key=lambda item: (
                confidence_rank.get(item["confidence"], 3),
                item["relative_path"],
                item["line"],
            )
        )

        total_matches = len(candidates)
        truncated = total_matches > max_results
        results = candidates[:max_results]

        return {
            "path": path,
            "results": results,
            "total_matches": total_matches,
            "returned": len(results),
            "truncated": truncated,
            "warnings": warnings,
            "note": (
                "静态候选，不代表已确认漏洞。请逐条读取原始行并按 hardcoded_credentials "
                '技能判定；确认后以 finding_class="exposure" 提交报告。'
            ),
        }

    except TimeoutError:
        return {"error": "Error scanning secrets: 扫描超时，请缩小路径后重试。"}
    except (OSError, ValueError) as e:
        return {"error": f"Error scanning secrets: {e!s}"}


# ruff: noqa: TRY300
