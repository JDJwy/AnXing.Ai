---
name: ffuf
description: ffuf 模糊测试语法，包含匹配器/过滤器策略和非交互式默认配置
---

# ffuf CLI 使用手册

官方文档：
- https://github.com/ffuf/ffuf

标准语法：
`ffuf -w <wordlist> -u <url_with_FUZZ> [flags]`

高信号标志：
- `-u <url>` 包含 `FUZZ` 的目标 URL
- `-w <wordlist>` 字典输入（支持通过 `-w file:KEYWORD` 的 `KEYWORD` 映射）
- `-mc <codes>` 匹配状态码
- `-fc <codes>` 过滤状态码
- `-fs <size>` 按响应体大小过滤
- `-ac` 自动校准
- `-t <n>` 线程数
- `-rate <n>` 请求速率
- `-timeout <seconds>` HTTP 超时
- `-x <proxy_url>` 上游代理（HTTP/SOCKS）
- `-ignore-body` 跳过下载响应体
- `-noninteractive` 禁用交互式控制台模式
- `-recursion` 和 `-recursion-depth <n>` 递归发现
- `-H <header>` 自定义请求头
- `-X <method>` 和 `-d <body>` 非 GET 方法模糊测试
- `-o <file> -of <json|ejson|md|html|csv|ecsv>` 结构化输出

自动化场景下的安全基线：
`ffuf -w wordlist.txt -u https://target.tld/FUZZ -mc 200,204,301,302,307,401,403,405 -ac -t 20 -rate 50 -timeout 10 -noninteractive -of json -o ffuf.json`

常用模式：
- 基础路径模糊测试：
  `ffuf -w /path/wordlist.txt -u https://target.tld/FUZZ -mc 200,204,301,302,307,401,403 -ac -t 40 -rate 200 -noninteractive`
- Vhost 模糊测试：
  `ffuf -w vhosts.txt -u https://target.tld -H 'Host: FUZZ.target.tld' -fs 0 -ac -noninteractive`
- 参数值模糊测试：
  `ffuf -w values.txt -u 'https://target.tld/search?q=FUZZ' -mc all -fs 0 -ac -t 30 -noninteractive`
- POST 请求体模糊测试：
  `ffuf -w payloads.txt -u https://target.tld/login -X POST -H 'Content-Type: application/x-www-form-urlencoded' -d 'username=admin&password=FUZZ' -fc 401 -noninteractive`
- 递归发现：
  `ffuf -w dirs.txt -u https://target.tld/FUZZ -recursion -recursion-depth 2 -ac -t 30 -noninteractive`
- 代理检测运行：
  `ffuf -w wordlist.txt -u https://target.tld/FUZZ -x http://127.0.0.1:48080 -mc 200,301,302,403 -ac -noninteractive`

关键正确性规则：
- `FUZZ` 必须恰好出现在 URL/请求头/请求体中的变异位置。
- 如果使用 `-w file:KEYWORD`，则相同的 `KEYWORD` 必须出现在 URL/请求头/请求体中。
- 在 agent/脚本执行中始终包含 `-noninteractive`，以防止 ffuf 控制台模式吞掉后续 shell 命令。
- 使用 `-of json -o <file>` 保存结构化输出以便确定性解析。

使用规则：
- 优先使用显式的匹配器/过滤器策略（`-mc`/`-fc`/`-fs`），而非依赖默认输出。
- 从保守的参数开始（`-rate`、`-t`），仅当了解目标容忍度时才扩大规模。
- 除非绝对必要，正常执行中不要使用 `-h`/`--help`。

故障恢复：
- 如果 ffuf 进入交互模式，发送 `C-c` 并使用 `-noninteractive` 重新运行。
- 如果响应噪声过高，收紧 `-mc/-fc/-fs` 而不是增加负载。
- 如果运行时间过长，降低 `-rate/-t` 并收紧范围。

如有疑问，通过 web_search 查询：
`site:github.com/ffuf/ffuf <flag> README`

目录/文件枚举的替代工具：`dirsearch -u <url> -e php,html,js,json`
内置精选字典、合理的默认配置和递归功能。当你需要对任意输入位置（请求头、
请求体、vhost）进行精确模糊测试，或需要精确的过滤器控制时使用 ffuf；
需要快速大范围扫描无需配置时使用 dirsearch。
