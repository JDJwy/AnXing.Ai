---
name: subfinder
description: Subfinder 被动子域名枚举语法、数据源控制及流水线输出模式
---

# Subfinder CLI 使用手册

官方文档：
- https://docs.projectdiscovery.io/opensource/subfinder/usage
- https://docs.projectdiscovery.io/opensource/subfinder/running
- https://github.com/projectdiscovery/subfinder

标准语法：
`subfinder [flags]`

高信号标志：
- `-d <domain>` 单个域名
- `-dL <file>` 域名列表
- `-all` 包含所有数据源
- `-recursive` 使用支持递归的数据源
- `-s <sources>` 包含特定数据源
- `-es <sources>` 排除特定数据源
- `-rl <n>` 全局速率限制
- `-rls <source=n/s,...>` 按数据源速率限制
- `-proxy <http://host:port>` 代理外向数据源请求
- `-silent` 精简输出
- `-o <file>` 输出文件
- `-oJ, -json` JSONL 输出
- `-cs, -collect-sources` 包含数据源元数据（`-oJ` 输出）
- `-nW, -active` 仅显示活跃子域名
- `-timeout <seconds>` 请求超时
- `-max-time <minutes>` 整体枚举时间上限

自动化场景下的安全基线：
`subfinder -d example.com -all -recursive -rl 20 -timeout 30 -silent -oJ -o subfinder.jsonl`

常用模式：
- 标准被动枚举：
  `subfinder -d example.com -silent -o subs.txt`
- 广数据源被动枚举：
  `subfinder -d example.com -all -recursive -silent -o subs_all.txt`
- 多域名运行：
  `subfinder -dL domains.txt -all -recursive -rl 20 -silent -o subfinder_out.txt`
- 带数据源属性的 JSONL 输出：
  `subfinder -d example.com -all -oJ -cs -o subfinder_sources.jsonl`
- 通过显式代理的被动枚举：
  `subfinder -d example.com -all -recursive -proxy http://127.0.0.1:48080 -silent -oJ -o subfinder_proxy.jsonl`

关键正确性规则：
- `-cs` 仅在与 JSON 输出（`-oJ`）一起使用时有效。
- 许多数据源需要在提供者配置中配置 API 密钥；结果少可能与配置有关，而非目标本身。
- `-nW` 执行主动解析/过滤，可能会丢弃纯被动发现的命中。
- 先进行被动枚举，然后使用 `httpx` 验证。

使用规则：
- 在链式连接到 `httpx`/`nuclei` 时保持输出文件显式指定。
- 当提供者限制较严格时使用 `-rl/-rls`。
- 除非绝对必要，日常任务中不要使用 `-h`/`--help`。

故障恢复：
- 如果结果意外偏少，使用 `-all` 重新运行并验证提供者配置/API 密钥。
- 如果出现提供者错误，降低 `-rl` 并按数据源应用 `-rls`。
- 如果运行时间过长，降低范围或拆分域名批次。

如有疑问，通过 web_search 查询：
`site:docs.projectdiscovery.io subfinder <flag> usage`
