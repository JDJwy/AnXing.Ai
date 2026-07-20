---
name: naabu
description: Naabu 端口扫描语法，包含主机输入、扫描类型、验证及速率控制
---

# Naabu CLI 使用手册

官方文档：
- https://docs.projectdiscovery.io/opensource/naabu/usage
- https://docs.projectdiscovery.io/opensource/naabu/running
- https://github.com/projectdiscovery/naabu

标准语法：
`naabu [flags]`

高信号标志：
- `-host <host>` 单个主机
- `-list, -l <file>` 主机列表
- `-p <ports>` 显式端口（支持范围）
- `-top-ports <n|full>` 常用端口配置
- `-exclude-ports <ports>` 排除端口
- `-scan-type <s|c|syn|connect>` SYN 或 CONNECT 扫描
- `-Pn` 跳过主机发现
- `-rate <n>` 每秒数据包数
- `-c <n>` 工作线程数
- `-timeout <ms>` 每次探测超时（毫秒）
- `-retries <n>` 重试次数
- `-proxy <socks5://host:port>` SOCKS5 代理
- `-verify` 验证发现的开放端口
- `-j, -json` JSONL 输出
- `-silent` 精简输出
- `-o <file>` 输出文件

自动化场景下的安全基线：
`naabu -list hosts.txt -top-ports 100 -scan-type c -Pn -rate 300 -c 25 -timeout 1000 -retries 1 -verify -silent -j -o naabu.jsonl`

常用模式：
- 常用端口受控速率扫描：
  `naabu -list hosts.txt -top-ports 100 -scan-type c -rate 300 -c 25 -timeout 1000 -retries 1 -verify -silent -o naabu.txt`
- 聚焦 Web 端口扫描：
  `naabu -list hosts.txt -p 80,443,8080,8443 -scan-type c -rate 300 -c 25 -timeout 1000 -retries 1 -verify -silent`
- 单主机快速检查：
  `naabu -host target.tld -p 22,80,443 -scan-type c -rate 300 -c 25 -timeout 1000 -retries 1 -verify`
- Root SYN 模式（如果可用）：
  `sudo naabu -list hosts.txt -top-ports 100 -scan-type syn -rate 500 -c 25 -timeout 1000 -retries 1 -verify -silent`

关键正确性规则：
- 在无 root/特权原始套接字访问时使用 `-scan-type connect`。
- 始终显式设置 `-timeout`；其单位是毫秒。
- 显式设置 `-rate` 以避免不稳定或噪声过多的扫描。
- `-timeout` 是毫秒而非秒。
- 保持端口范围紧凑：除非明确要求更广覆盖，优先使用显式重要端口或较小的 `-top-ports`。
- 不要发送过多流量；从最小有用端口集和保守的速率/工作线程设置开始。
- 在将端口交给后续扫描器之前优先使用 `-verify`。

使用规则：
- 保持主机发现行为显式（`-Pn` 或默认发现）。
- 自动化流水线中使用 `-j -o <file>`。
- 在选择更大范围扫描之前，优先使用 `-p 22,80,443,8080,8443` 或 `-top-ports 100`。
- 除非绝对必要，正常流程中不要使用 `-h`/`--help`。

故障恢复：
- 如果出现特权套接字错误，切换为 `-scan-type c`。
- 如果扫描过慢或有丢包，降低 `-rate`，降低 `-c`，并收紧 `-p`/`-top-ports`。
- 如果许多主机显示为关闭，比较使用和不使用 `-Pn` 的运行结果。

如有疑问，通过 web_search 查询：
`site:docs.projectdiscovery.io naabu <flag> usage`
