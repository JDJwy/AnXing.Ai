---
name: hardcoded_credentials
description: 源码中硬编码口令、密钥、令牌、连接串与私钥的检测、判定和报告
---

# 硬编码凭证与密钥

硬编码凭证属于“静态暴露类”发现：风险来自值本身随源码、镜像、构建日志和制品一起分发，而不是来自一条可执行的注入链。不要用 SQLi/SSRF 那种“source → sink”思路寻找它，也不要求动态利用载荷。

## 适用目标

- 源码常量：`define`、`const`、`static final`、宏、类字段、模块级变量
- 配置文件：`.env`、`application.yml`/`application.properties`、`config.php`、`appsettings.json`、`settings.py`
- 连接串：`mysql://user:pass@host`、`redis://:pass@host`、`mongodb://...`
- 私钥块：`-----BEGIN ... PRIVATE KEY-----`
- 云与第三方密钥：AK/SK、API key、webhook secret、JWT signing key

## 检测通道（按顺序）

1. 优先调用 `scan_secrets(path="/workspace")` 获取候选清单。该工具会按规则匹配、过滤明显占位符并脱敏，返回 `rule/file/relative_path/line/name/value_preview/confidence/path_class`。
2. 对每个候选，用 `search_files` 或 `str_replace_editor` 读取原始行，确认三件事：
   - 值不是占位符、示例值或测试数据；
   - 值确实用于认证、加密、签名、数据库或第三方调用；
   - 所在文件会随产品分发，而不是仅本地脚本或文档示例。
3. 如果镜像中还没有 `scan_secrets`（旧沙箱镜像），用以下正则通过 `search_files` 的 `regex` 参数补扫：

```text
define\s*\(\s*['"][A-Za-z0-9_]*(PASS|PWD|SECRET|KEY|TOKEN|CREDENTIAL)[A-Za-z0-9_]*['"]\s*,\s*['"][^'"]{6,}['"]
['"][A-Za-z0-9_]*(pass|pwd|secret|key|token|credential)[A-Za-z0-9_]*['"]\s*=>\s*['"][^'"]{6,}['"]
(?i)\b[A-Za-z0-9_]*(pass|pwd|secret|key|token|credential)[A-Za-z0-9_]*\s*[:=]\s*['"][^'"]{6,}['"]
(?i)^\s*(export\s+)?[A-Za-z0-9_.-]*(pass|pwd|secret|key|token|credential)[A-Za-z0-9_.-]*\s*[:=]\s*[^\s#'"]{6,}\s*$
(?i)(mysql|postgres(ql)?|mongodb(\+srv)?|redis|rediss|amqp|mssql|jdbc:[a-z0-9]+)://[^:\s/]+:[^@\s/]+@
-----BEGIN (RSA |EC |DSA |OPENSSH |ENCRYPTED |OPENPGP )?PRIVATE KEY-----
```

4. 可选：如果镜像内存在 `trufflehog`，运行 `trufflehog filesystem --no-verification --json /workspace` 作为补充候选；不要把“未验证”直接当成误报。

> 每条正则单独调用一次 `search_files`，不要把整段正则当成一个模式。

> `scan_secrets` 返回的是候选，不是结论。不要直接把 `value_preview` 当完整密钥写进报告，也不要把工具输出原文贴进报告。

## 判定规则

### 正例（应报告）

| 形态 | 示例 |
|------|------|
| `define` 常量 | `define('DB_PASS', 'Pr0d@mysql_2026');` |
| PHP 数组配置 | `'db_password' => 'Pr0d@mysql_2026'` |
| 敏感名赋值 | `$db_pass = 'Pr0d@mysql_2026';`、`const PAY_KEY = 'a1b2c3d4-e5f6-7890';` |
| 配置项（带引号或无引号） | `spring.datasource.password=Pr0d@mysql_2026`、`DB_PASS=Pr0d@mysql_2026` |
| 带凭证连接串 | `mysql://root:Pr0d@mysql_2026@10.0.0.5:3306/app` |
| 私钥入库 | 仓库中出现 `-----BEGIN RSA PRIVATE KEY-----` |
| 云/第三方密钥 | `AKIA...`、`sk-live-...`、`ghp_...`、`glpat-...` |
| 硬编码 JWT 签名密钥 | `jwt.secret = '...'`、`SIGNING_KEY = '...'` |

### 反例（不报告）

- 测试夹具、示例配置：`test/`、`tests/`、`fixtures/`、`*.example`、`*.sample`
- 占位符：`changeme`、`your_password_here`、`xxx`、`<password>`、`${DB_PASS}`、`%DB_PASS%`
- 环境变量引用：`getenv()`、`$_ENV`、`process.env`、`os.environ`
- 公钥、证书、已哈希值、非机密常量（字符集名、MIME、路径、表名）
- 仅本地开发脚本、README/文档中的示例值

### 判定门槛（确认报告前必须全部满足）

1. **真实性**：值是具体字面量，不是占位符、环境变量引用或自动生成值。
2. **用途**：值用于认证、加密、签名、数据库连接或第三方 API 调用；仅名字含 `password` 但未使用的变量不算。
3. **分发面**：文件会进入源码仓库、构建产物、镜像或发布包；仅本机临时脚本不算。

### 需要人工判断

- 值看起来像真实密钥，但文件在 `examples/` 或 `docs/` 下：确认该目录是否随发行包分发。
- 值是弱口令（如 `123456`）但用于生产配置：按 CWE-798 报告，并在影响中说明弱口令可被直接猜测。
- 同一凭证在多个文件重复出现：合并为一条报告，用多个 `code_locations` 记录。
- 值已哈希（`$2y$...`、`$argon2...`）：不按 CWE-798 报告；如为无盐/弱哈希，按 CWE-916 单独报告。

## CWE 与分值基线

| CWE | 含义 | 默认基线 |
|-----|------|----------|
| CWE-798 | 使用硬编码凭证 | 7.5 High（`AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:N/A:N`） |
| CWE-259 | 硬编码口令 | 7.5 High（同上） |
| CWE-321 | 硬编码加密密钥 | 7.5 High（同上） |
| CWE-256 | 明文存储口令 | 单独报告，不与 CWE-798 合并 |
| CWE-916 | 口令哈希强度不足 | 单独报告，不与 CWE-798 合并 |

CWE-798/259/321 在未显式指定 `finding_class` 时由报告工具自动按 `exposure` 处理并套用 7.5 基线；CWE-256/916 需要显式传 `finding_class="exposure"` 才会套用基线。

只有满足以下任一条件才上调到 9.1+，并在 `priority_rationale` 写明证据：

- 凭证直达生产数据库、管理员账户或支付通道；
- 凭证已通过外部可达的配置、接口或制品暴露；
- 凭证可解密或签名生产数据。

## 报告要求

调用 `create_vulnerability_report` 时：

- `finding_class="exposure"`
- `cwe="CWE-798"`（或对应 CWE）
- `poc_script_code` 填静态证据命令或代码片段，不要求 exploit 载荷。例如：

```text
grep -n "DB_PASS" config.php
# 输出：2:define('DB_PASS', 'Pr0***26');
```

> 报告中的证据行必须手动脱敏；不要把 `grep` 的完整输出原样粘贴到报告中。

- `poc_description` 写清四件事：值在哪、随什么分发、谁能读到、可用于什么。
- `code_locations` 给出每一处常量的 `file`、`start_line`、`end_line`、`snippet`；跨文件的同一凭证放在同一报告的不同 location 中。
- `validation` 至少包含静态分析，例如：

```json
{"status": "confirmed", "confidence": "high", "methods": ["static_analysis"], "evidence": "config.php:2 与 config.php:3 存在明文常量，被 checkPwd 与支付逻辑直接使用", "limitations": "未验证生产环境是否复用同一凭证"}
```

- `remediation_steps` 至少包含：立即轮换/吊销、迁移到密钥管理或环境变量、从源码与构建产物移除、必要时清理提交历史、按最小权限重新签发。

## 去重与聚合

- **同一 CWE 只报告一次**：同一仓库中的多处硬编码凭证合并为一条报告，用多个 `code_locations` 列出，允许跨文件。
- **不同 CWE 分开**：CWE-798（硬编码凭证）与 CWE-916（弱哈希/无盐）是两条独立发现。
- 不要把硬编码凭证并入 SQLi、信息泄露或 weak crypto 报告；同一段代码同时存在 SQLi 时，SQLi 单独报告。

## 常见误报

- 测试夹具、示例配置、文档示例；
- 占位符与环境变量引用；
- 公钥/证书、已哈希值；
- 仅用于本地开发的脚本；
- 配置项名称含 `password` 但值是空串、`null` 或环境变量占位；
- 值出现在注释或被注释掉的代码中（仍需确认是否随包分发，通常降为低优先级或不报）。
