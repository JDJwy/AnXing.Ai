---
name: python
description: 通过 SDK 沙箱中的 exec_command 运行 Python，使用内置的 caido_api 模块实现 Caido 代理自动化
---

# 沙箱中的 Python

使用 `exec_command` 运行 Python。没有独立的 Strix Python 执行器。

建议将可复用的脚本写入 `/workspace/scratch/<name>.py`，
并用 `python3 /workspace/scratch/<name>.py` 运行。对于简短的一次性
转换，使用 `python3 -c` 或小的 here-document 即可。

`exec_command` 的 `shell` 参数用于切换 POSIX shell
（`bash`/`zsh`/`sh`），而不是选择解释器。请将解释器调用
放在 `cmd` 中：`cmd="python3 -c '...'"`，而不是
`shell=python3, cmd="..."`。`shell=<interpreter>` 这种快捷方式在某些
微妙的情况下会出问题——`python3` 仅在 `login=False` 时工作（因为
SDK 会添加 `-l`/`-i`），而其他解释器（`node`、`ruby`、`perl`）
使用 `-e` 而非 `-c`，因此即使 `login=False` 也会失败。

## 通过 Python 实现代理自动化

沙箱镜像包含已安装的 `caido_api` 模块。当 Python 代码需要
Caido 流量或重放访问时显式导入：

```python
from caido_api import (
    list_requests,
    list_sitemap,
    repeat_request,
    scope_rules,
    view_request,
    view_sitemap_entry,
)
```

所有辅助函数都是异步的。在 `asyncio.run(...)` 或异步函数中使用：

```python
import asyncio

from caido_api import list_requests, view_request


async def main():
    posts = await list_requests(
        httpql_filter='req.method.eq:"POST" AND req.path.cont:"/api/"',
        first=50,
    )
    candidates = []
    for edge in posts.edges:
        request_id = edge.node.request.id
        body = await view_request(request_id, part="request")
        raw = body.request.raw.decode("utf-8", errors="replace")
        if "id=" in raw or "user=" in raw:
            candidates.append(request_id)

    print(f"{len(candidates)} candidates")
    print(candidates[:10])


asyncio.run(main())
```

可用辅助函数：

- `list_requests(httpql_filter=, first=50, after=, sort_by=, sort_order=, scope_id=)` 返回游标分页的 Caido SDK `Connection`。
- `view_request(request_id, part="request")` 返回带有原始请求/响应字节的 Caido SDK 请求对象。
- `repeat_request(request_id, modifications={...})` 在修改 `url`、`params`、`headers`、`body` 或 `cookies` 后重放捕获的请求。
- `list_sitemap(scope_id=, parent_id=, depth="DIRECT", page=1)` 遍历 Caido 的请求树视图以查看已发现的攻击面。省略 `parent_id` 获取根域名；传入条目 id 并设置 `depth="DIRECT"` 或 `"ALL"` 向下钻取。
- `view_sitemap_entry(entry_id)` 返回一个条目及其最近 30 条相关请求。
- `scope_rules(action, allowlist=, denylist=, scope_id=, scope_name=)` 管理 Caido 范围。

对于一次性的任意请求（例如探测新端点、调用
外部 API），使用带 `curl` / `httpx` / `requests` 的 `exec_command`。沙箱的
`HTTP_PROXY` 环境变量会自动将所有此类流量路由通过 Caido，
因此它们会出现在 `list_requests` 中，并且你可以使用
`repeat_request` 重放并修改其中任何请求。

## 工作流

对于迭代式漏洞利用开发，将代码放入文件：

```text
1. 用 `apply_patch` 创建或编辑 `/workspace/scratch/exploit.py`。
2. 用 `exec_command` 运行：`python3 /workspace/scratch/exploit.py`。
3. 反复编辑和运行，直到漏洞验证代码可靠。
```

## 安装额外包

沙箱的 Python 位于 `/app/.venv`。要为漏洞利用脚本添加一次性
依赖，使用 `uv`（已在镜像中，比 pip 快得多）：

```bash
uv pip install --python /app/.venv/bin/python <package>
```
