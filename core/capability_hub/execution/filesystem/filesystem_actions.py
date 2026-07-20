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


# ruff: noqa: TRY300
