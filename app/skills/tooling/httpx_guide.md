---
name: httpx
description: ProjectDiscovery httpx 探测语法、精确探测标志及自动化安全输出模式
---

# httpx CLI 使用手册

官方文档：
- https://docs.projectdiscovery.io/opensource/httpx/usage
- https://docs.projectdiscovery.io/opensource/httpx/running
- https://github.com/projectdiscovery/httpx

标准语法：
`httpx [flags]`

高信号标志：
- `-u, -target <url>` 单个目标
- `-l, -list <file>` 目标列表
- `-nf, -no-fallback` 同时探测 HTTP 和 HTTPS
- `-nfs, -no-fallback-scheme` 不自动切换协议
- `-sc` 状态码
- `-title` 页面标题
- `-server, -web-server` 服务器头
- `-td, -tech-detect` 技术栈检测
- `-fr, -follow-redirects` 跟随重定向
- `-mc <codes>` / `-fc <codes>` 匹配或过滤状态码
- `-path <path_or_file>` 探测特定路径
- `-p, -ports <ports>` 探测自定义端口
- `-proxy, -http-proxy <url>` 代理目标请求
- `-tlsi, -tls-impersonate` 实验性 TLS 模拟
- `-j, -json` JSONL 输出
- `-sr, -store-response` 存储请求/响应结果
- `-srd, -store-response-dir <dir>` 自定义存储目录
- `-silent` 精简输出
- `-rl <n>` 每秒请求数上限
- `-t <n>` 线程数
- `-timeout <seconds>` 请求超时
- `-retries <n>` 重试次数
- `-o <file>` 输出文件

自动化场景下的安全基线：
`httpx -l hosts.txt -sc -title -server -td -fr -timeout 10 -retries 1 -rl 50 -t 25 -silent -j -o httpx.jsonl`

常用模式：
- 快速存活检测+指纹识别：
  `httpx -l hosts.txt -sc -title -server -td -silent -o httpx.txt`
- 探测已知管理路径：
  `httpx -l hosts.txt -path /,/login,/admin -sc -title -silent -j -o httpx_paths.jsonl`
- 显式探测两种协议：
  `httpx -l hosts.txt -nf -sc -title -silent`
- Vhost 检测：
  `httpx -l hosts.txt -vhost -sc -title -silent -j -o httpx_vhost.jsonl`
- 代理检测探测：
  `httpx -l hosts.txt -sc -title -proxy http://127.0.0.1:48080 -silent -j -o httpx_proxy.jsonl`
- 存储响应用于下游内容解析：
  `httpx -l hosts.txt -fr -sr -srd recon/httpx_store -sc -title -server -cl -ct -location -probe -silent`

关键正确性规则：
- 用于机器解析时，优先使用 `-j -o <file>`。
- 保持 `-rl` 和 `-t` 显式设定以实现可重现的吞吐量。
- 当需要从仅主机名输入进行双协议探测时使用 `-nf`。
- 使用 `-path` 或 `-ports` 时，保持范围紧凑以避免意外扩大扫描范围。
- 当后续步骤需要原始响应数据（JS/路由提取、grep 搜索、重放）时使用 `-sr -srd <dir>`。

使用规则：
- 使用 `-silent` 获得适合管道处理的输出。
- 当下游步骤依赖特定响应类别时使用 `-mc/-fc`。
- 优先使用 `-proxy` 标志而非全局代理环境变量，仅在需要代理 httpx 流量时使用。
- 除非绝对必要，日常运行中不要使用 `-h`/`--help`。

故障恢复：
- 如果超时过多，降低 `-rl/-t` 和/或增加 `-timeout`。
- 如果输出噪声过多，添加 `-fc` 过滤器或 `-fd` 去重过滤。
- 如果仅 HTTPS 探测遗漏了 HTTP 服务，使用 `-nf` 重新运行（并避免使用 `-nfs`）。

如有疑问，通过 web_search 查询：
`site:docs.projectdiscovery.io httpx <flag> usage`

配套工具：`wafw00f <url>` 用于识别目标前方的 WAF/CDN
（Cloudflare、Akamai、AWS WAF 等）。在 httpx 确认主机存活后运行一次 —
WAF 的身份信息决定是否限制模糊测试速率、
切换为绕过载荷集或假定会被拦截而采取不同路由策略。
