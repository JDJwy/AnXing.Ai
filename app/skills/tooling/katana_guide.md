---
name: katana
description: Katana 爬虫语法，配置深度/JS/已知文件行为及稳定并发控制
---

# Katana CLI 使用手册

官方文档：
- https://docs.projectdiscovery.io/opensource/katana/usage
- https://docs.projectdiscovery.io/opensource/katana/running
- https://github.com/projectdiscovery/katana

标准语法：
`katana [flags]`

高信号标志：
- `-u, -list <url|file>` 目标 URL
- `-d, -depth <n>` 爬取深度
- `-jc, -js-crawl` 解析 JavaScript 中发现的端点
- `-jsl, -jsluice` 更深层的 JS 解析（内存密集型）
- `-kf, -known-files <all|robotstxt|sitemapxml>` 已知文件爬取模式
- `-proxy <http|socks5 proxy>` 显式代理设置
- `-c, -concurrency <n>` 并发抓取器数量
- `-p, -parallelism <n>` 并发输入目标数量
- `-rl, -rate-limit <n>` 请求速率限制
- `-timeout <seconds>` 请求超时
- `-retry <n>` 重试次数
- `-ef, -extension-filter <list>` 扩展名排除
- `-tlsi, -tls-impersonate` 实验性 JA3/TLS 模拟
- `-hl, -headless` 启用混合无头浏览器爬取
- `-sc, -system-chrome` 使用本地 Chrome 进行无头模式
- `-ho, -headless-options <csv>` 额外 Chrome 选项（例如 proxy-server）
- `-nos, -no-sandbox` 以 no-sandbox 模式运行 Chrome 无头
- `-noi, -no-incognito` 在无头模式下禁用隐身模式
- `-cdd, -chrome-data-dir <dir>` 持久化浏览器配置/会话
- `-xhr, -xhr-extraction` 在 JSONL 输出中包含 XHR 端点
- `-silent`, `-j, -jsonl`, `-o <file>` 输出控制

自动化场景下的安全基线：
`mkdir -p crawl && katana -u https://target.tld -d 3 -jc -kf robotstxt -c 10 -p 10 -rl 50 -timeout 10 -retry 1 -ef png,jpg,jpeg,gif,svg,css,woff,woff2,ttf,eot,map -silent -j -o crawl/katana.jsonl`

常用模式：
- 快速爬取基线：
  `katana -u https://target.tld -d 3 -jc -silent`
- 深度 JS 感知爬取：
  `katana -u https://target.tld -d 5 -jc -jsl -kf all -c 10 -p 10 -rl 50 -o katana_urls.txt`
- 多目标 JSONL 输出：
  `katana -list urls.txt -d 3 -jc -silent -j -o katana.jsonl`
- 使用本地 Chrome 的无头爬取：
  `katana -u https://target.tld -hl -sc -nos -xhr -j -o crawl/katana_headless.jsonl`
- 通过代理的无头爬取：
  `katana -u https://target.tld -hl -sc -ho proxy-server=http://127.0.0.1:48080 -j -o crawl/katana_proxy.jsonl`

关键正确性规则：
- `-kf` 必须后跟 `all`、`robotstxt` 或 `sitemapxml` 之一。
- 使用文档化的 `-hl` 启用无头模式。
- `-proxy` 期望单个代理 URL 字符串（例如 `http://127.0.0.1:8080`）。
- `-ho` 期望逗号分隔的 Chrome 选项（例如：`-ho --disable-gpu,proxy-server=http://127.0.0.1:8080`）。
- 使用 `-kf` 时，保持深度至少 `-d 3` 以便完整覆盖已知文件。
- 如果写入文件，确保父目录在 `-o` 之前已存在。

使用规则：
- 保持 `-d`、`-c`、`-p` 和 `-rl` 显式设定以实现可重现的运行。
- 尽早使用 `-ef` 在模糊测试前减少静态文件噪声。
- 优先使用 `-proxy` 而非环境代理变量，仅在需要代理 Katana 流量时使用。
- `-hc` 仅用于一次性诊断，不用于常规爬取循环。
- 除非绝对必要，日常运行中不要使用 `-h`/`--help`。

故障恢复：
- 如果爬取时间过长，降低 `-d` 并可选择添加 `-ct`。
- 如果内存飙升，禁用 `-jsl` 并降低 `-c/-p`。
- 如果无头模式因 Chrome 错误失败，去掉 `-sc` 或安装系统 Chrome。
- 如果输出噪声过多，收紧范围并添加 `-ef` 过滤器。

如有疑问，通过 web_search 查询：
`site:docs.projectdiscovery.io katana <flag> usage`

沙箱中的互补爬虫/JS 端点提取工具：
- `gospider -s https://target.tld -d 3 -c 10 -t 20` — 替代爬虫；
  在奇怪的站点上能发现 Katana 遗漏的内容；当 Katana 输出较少时
  用作第二遍扫描。
- `~/tools/JS-Snooper/js_snooper.sh <domain>` 和
  `~/tools/jsniper.sh/jsniper.sh <domain>` — 两者都接受裸域名并在内部
  运行自己的 JS 文件发现（jsniper 驱动 httpx +
  katana + nuclei 文件模板）。当你需要快速
  扫描"该域名服务的 JS 文件中发现的端点/密钥/机密"
  而无需自己配置时使用它们。
