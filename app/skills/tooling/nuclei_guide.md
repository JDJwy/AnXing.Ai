---
name: nuclei
description: Nuclei 精确命令结构、模板选择及受限的高吞吐执行控制
---

# Nuclei CLI 使用手册

官方文档：
- https://docs.projectdiscovery.io/opensource/nuclei/running
- https://docs.projectdiscovery.io/opensource/nuclei/mass-scanning-cli
- https://github.com/projectdiscovery/nuclei

标准语法：
`nuclei [flags]`

高信号标志：
- `-u, -target <url>` 单个目标
- `-l, -list <file>` 目标文件
- `-im, -input-mode <mode>` 输入模式：list/burp/jsonl/yaml/openapi/swagger
- `-t, -templates <path|tag>` 显式模板路径
- `-tags <tag1,tag2>` 按标签运行
- `-s, -severity <critical,high,...>` 严重性过滤
- `-as, -automatic-scan` 技术映射自动扫描
- `-ni, -no-interactsh` 禁用 OAST/interactsh 请求
- `-rl, -rate-limit <n>` 全局请求速率限制
- `-c, -concurrency <n>` 模板并发数
- `-bs, -bulk-size <n>` 每模板并行主机数
- `-timeout <seconds>` 请求超时
- `-retries <n>` 重试次数
- `-stats` 定期扫描统计输出
- `-silent` 仅输出发现结果
- `-j, -jsonl` JSONL 输出
- `-o <file>` 输出文件

自动化场景下的安全基线：
`nuclei -l targets.txt -as -s critical,high -rl 50 -c 20 -bs 20 -timeout 10 -retries 1 -silent -j -o nuclei.jsonl`

常用模式：
- 聚焦严重性扫描：
  `nuclei -u https://target.tld -s critical,high -silent -o nuclei_high.txt`
- 列表驱动的受控扫描：
  `nuclei -l targets.txt -as -rl 50 -c 20 -bs 20 -timeout 10 -retries 1 -j -o nuclei.jsonl`
- 标签驱动运行：
  `nuclei -l targets.txt -tags cve,misconfig -s critical,high,medium -silent`
- 显式模板：
  `nuclei -l targets.txt -t http/cves/ -t dns/ -rl 30 -c 10 -bs 10 -j -o nuclei_templates.jsonl`
- 确定性非 OAST 运行：
  `nuclei -l targets.txt -as -s critical,high -ni -stats -rl 30 -c 10 -bs 10 -timeout 10 -retries 1 -j -o nuclei_no_oast.jsonl`

关键正确性规则：
- 提供模板选择方法（`-as`、`-t` 或 `-tags`）；避免无范围的大范围运行。
- 保持 `-rl`、`-c` 和 `-bs` 显式设定以实现可预测的资源使用。
- 当不需要或不允许多向外发 interactsh/OAST 流量时使用 `-ni`。
- 自动化中使用结构化输出（`-j -o <file>`）。

使用规则：
- 从严重性/标签/模板过滤开始，使运行结果可解释。
- 除非已证明传输不稳定，保持重试次数保守（`-retries 1`）。
- 除非绝对必要，日常操作中不要使用 `-h`/`--help`。

故障恢复：
- 如果性能下降，先降低 `-c/-bs` 再降低 `-rl`。
- 如果发现结果意外为空，验证模板选择（`-as` 与显式 `-t/-tags`）。
- 如果扫描持续时间增长，减少目标集并强制执行更严格的模板/严重性过滤器。

如有疑问，通过 web_search 查询：
`site:docs.projectdiscovery.io nuclei <flag> running`
