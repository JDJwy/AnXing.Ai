---
name: nmap
description: 标准 Nmap CLI 语法、两遍扫描工作流及沙箱安全的有限扫描模式
---

# Nmap CLI 使用手册

官方文档：
- https://nmap.org/book/man-briefoptions.html
- https://nmap.org/book/man.html
- https://nmap.org/book/man-performance.html

标准语法：
`nmap [Scan Type(s)] [Options] {target specification}`

高信号标志：
- `-n` 跳过 DNS 解析
- `-Pn` 当 ICMP/ping 被过滤时跳过主机发现
- `-sS` SYN 扫描（root/特权模式）
- `-sT` TCP 连接扫描（无原始套接字特权）
- `-sV` 检测服务版本
- `-sC` 运行默认 NSE 脚本
- `-p <ports>` 显式指定端口（`-p-` 表示所有 TCP 端口）
- `--top-ports <n>` 快速常用端口扫描
- `--open` 仅显示有开放端口的主机
- `-T<0-5>` 计时模板（常用 `-T4`）
- `--max-retries <n>` 限制重传次数
- `--host-timeout <time>` 放弃过慢的主机
- `--script-timeout <time>` 限制 NSE 脚本运行时间
- `-oA <prefix>` 以 normal/XML/grepable 格式输出

自动化场景下的安全基线：
`nmap -n -Pn --open --top-ports 100 -T4 --max-retries 1 --host-timeout 90s -oA nmap_quick <host>`

常用模式：
- 快速首轮扫描：
  `nmap -n -Pn --top-ports 100 --open -T4 --max-retries 1 --host-timeout 90s <host>`
- 极小重要端口扫描：
  `nmap -n -Pn -p 22,80,443,8080,8443 --open -T4 --max-retries 1 --host-timeout 90s <host>`
- 已发现端口的服务/脚本深度扫描：
  `nmap -n -Pn -sV -sC -p <comma_ports> --script-timeout 30s --host-timeout 3m -oA nmap_services <host>`
- 无 root 回退方案：
  `nmap -n -Pn -sT --top-ports 100 --open --host-timeout 90s <host>`

关键正确性规则：
- 始终显式设定目标范围。
- 优先采用两遍扫描：先发现扫描，再深化扫描。
- 始终使用 `--host-timeout` 设置超时边界；涉及 NSE 脚本时添加 `--script-timeout`。
- 发现扫描保持紧凑：除非明确要求更广覆盖，否则使用显式重要端口或较小的 `--top-ports`。
- 在沙箱环境中，除非明确要求，避免穷举扫描（`-p-`、极高的 `--top-ports` 或大范围主机）。
- 不要发送过多流量；从能够回答问题的最小端口集开始。
- 大范围端口发现优先使用 `naabu`；而 `nmap` 适用于定向验证和深度扫描。

使用规则：
- 自动化环境中默认添加 `-n` 以避免 DNS 延迟。
- 使用 `-oA` 生成可复用的扫描结果。
- 在选择更大范围扫描之前，优先使用 `-p 22,80,443,8080,8443` 或 `--top-ports 100`。
- 除非绝对必要，日常使用中不要使用 `-h`/`--help`。

故障恢复：
- 如果主机意外显示为关闭，使用 `-Pn` 重新扫描。
- 如果扫描卡住，收紧范围（`-p` 或更小的 `--top-ports`）并降低重试次数。
- 如果脚本运行时间过长，添加 `--script-timeout`。

如有疑问，通过 web_search 查询：
`site:nmap.org/book nmap <flag>`
