---
description: Web 应用白盒审计指南 - 覆盖常见 Web 漏洞的检测方法、代码审计要点和验证流程
---

# Web 应用白盒审计指南

## 概述

Web 白盒审计模式用于对 Web 应用源代码进行深度安全审计。通过代码审查、数据流追踪、漏洞验证等方式，系统化发现代码中的安全漏洞。本指南覆盖 OWASP Top 10 及常见 Web 漏洞的审计方法。

## 审计流程

### 1. 代码理解阶段

1. 映射项目结构和技术栈（框架、语言、数据库、中间件）
2. 理解业务逻辑和数据流
3. 分析认证、授权、输入验证逻辑
4. 识别路由处理、数据库操作、外部 API 调用
5. 检查敏感配置文件和密钥存储

### 2. 漏洞发现阶段

按优先级进行系统化漏洞检测：

1. **认证模块**：登录逻辑、会话管理、密码策略、JWT 处理
2. **授权模块**：权限校验、角色控制、越权风险（IDOR/BFLA）
3. **输入验证**：SQL 注入、XSS、SSRF、命令注入、文件上传等
4. **数据安全**：敏感数据存储、加密实现、密钥管理、信息泄露
5. **配置安全**：CORS 配置、安全头缺失、错误处理信息泄露
6. **业务逻辑**：流程绕过、参数篡改、限额绕过、竞争条件

### 3. 漏洞验证阶段

1. 为每个可疑漏洞创建验证子 agent
2. 构造 PoC 验证可利用性
3. 评估漏洞影响和危害程度

## 常见 Web 漏洞检测要点

### SQL 注入

- 检查数据库查询是否使用参数化查询（PreparedStatement/ORM）
- 识别字符串拼接或格式化构造 SQL 的位置
- 追踪用户输入到 SQL 语句的完整路径
- 检查存储过程是否存在动态 SQL 拼接
- 检查 ORM 框架的原始查询（raw query）使用
- 检查 ORDER BY、LIKE、IN 子句中的特殊处理
- 检测二次注入（从数据库取出后再拼接）

### XSS（跨站脚本）

- 检查输出是否进行 HTML 编码（Context-aware encoding）
- 识别反射型、存储型、DOM 型 XSS
- 检查 innerHTML、document.write、v-html、dangerouslySetInnerHTML 等危险 API
- 验证 CSP 策略配置是否有效
- 检查 JSONP 回调参数输出
- 检查文件上传的 SVG/HTML 渲染
- 检查 URL 参数直接写入页面元素

### SSRF（服务端请求伪造）

- 检查服务端请求的 URL 来源（用户可控参数）
- 识别可被控制的目标地址（URL、IP、域名）
- 验证 URL 校验逻辑是否存在绕过
- 检查是否有内网元数据接口访问（AWS/阿里云 metadata endpoint）
- 检查文件下载、图片处理等功能的 URL 参数
- 测试 URL 解析差异绕过（localhost、127.0.0.1、[::]）

### RCE（远程代码执行）

- 检查 eval、exec、system、popen、shell_exec 等函数调用
- 检查反序列化操作（pickle、yaml、json 的 unsafe 加载）
- 检查模板引擎的 SSTI 风险
- 检查动态导入/反射调用
- 检查文件包含功能（LFI/RFI）
- 检查命令拼接的输入过滤绕过

### 认证与授权漏洞

- 检查登录逻辑中的边界条件（空密码、空用户名、类型转换）
- 识别会话 token 生成和校验（JWT 签名算法、过期时间）
- 检查密码重置流程（token 可预测性、有效期）
- 检查 IDOR：对象 ID 是否可遍历或篡改
- 检查 BFLA：功能级权限是否在服务端校验
- 检查 JWT 的 alg 混淆攻击（none、HS256 混淆）
- 检查多步骤认证的跳过风险

### 业务逻辑漏洞

- 检查订单/支付流程中的价格篡改
- 检查优惠券/积分系统的重复使用
- 检查限额绕过（负数、边界值、并发）
- 检查竞态条件（金额操作、库存扣减）
- 检查多步骤流程的步骤跳过

### 文件上传漏洞

- 检查文件类型校验是否在服务端（而非仅客户端）
- 检查文件内容校验（Content-Type 欺骗、Magic Number）
- 检查上传目录是否可执行脚本
- 检查文件名 sanitization（路径遍历、覆盖）
- 检查文件大小限制

### 配置安全

- 检查 CORS 配置是否过于宽松（\* 通配符 + credentials）
- 检查安全头：X-Frame-Options、X-Content-Type-Options、HSTS
- 检查错误处理是否泄露堆栈信息
- 检查调试/开发模式是否在生产环境关闭
- 检查密钥和凭据是否硬编码

## 代码审计 Checklist

### 路由层审计
- [ ] 所有 API 端点是否有认证校验
- [ ] 参数是否经过校验和清洗
- [ ] 敏感操作是否记录日志

### 数据层审计
- [ ] 数据库查询是否使用参数化查询
- [ ] 敏感数据是否加密存储
- [ ] 数据导出是否有权限控制

### 配置审计
- [ ] 密钥和凭据管理
- [ ] 安全头配置
- [ ] CORS 策略
- [ ] 日志级别

## 注意事项

- 结合代码上下文判断漏洞真实性
- 不要将正常功能误判为漏洞
- 所有发现必须满足漏洞确认三条件（攻击路径、输入可控、安全边界突破）
- 白盒发现问题后，应通过动态验证确认可利用性
- 修复建议应贴合代码实际上下文，避免通用描述

## 技能加载树

创建子 agent 时，按以下技能映射表选择正确的技能。

### 子 agent 创建规则

1. **必须通过 `skills` 参数为子 agent 加载专项技能** — 不传 skills 的子 agent 只能依赖模型自身知识，审计精度不足
2. **每个子 agent 只专注一个漏洞类型或一个组件**，不要混合多个不相关的漏洞类型
3. **推荐技能映射**：

| 子 agent 任务 | 应加载的 skills | 适用场景 |
|---------------|----------------|---------|
| **代码架构映射**（纯理解任务） | `web` | 白盒：理解项目结构、技术栈、入口点 |
| **SQL 注入检测** | `sql_injection` | 白盒+黑盒 |
| **XSS 检测** | `xss` | 白盒+黑盒 |
| **SSRF 检测** | `ssrf` | 白盒+黑盒 |
| **XXE 检测** | `xxe` | 白盒+黑盒 |
| **CSRF 检测** | `csrf` | 白盒+黑盒 |
| **SSTI 检测** | `ssti` | 白盒+黑盒 |
| **RCE 检测** | `rce` | 白盒+黑盒 |
| **路径遍历/LFI/RFI 检测** | `path_traversal_lfi_rfi` | 白盒+黑盒 |
| **IDOR 检测** | `idor` | 白盒+黑盒 |
| **开放重定向检测** | `open_redirect` | 白盒+黑盒 |
| **不安全文件上传检测** | `insecure_file_uploads` | 白盒+黑盒 |
| **HTTP 头注入检测** | `header_injection` | 白盒+黑盒 |
| **HTTP 请求走私检测** | `http_request_smuggling` | 黑盒 |
| **认证/JWT 漏洞检测** | `authentication_jwt` | 白盒+黑盒 |
| **功能级授权缺陷检测** | `broken_function_level_authorization` | 白盒+黑盒 |
| **业务逻辑缺陷检测** | `business_logic` | 白盒+黑盒 |
| **边界条件绕过检测** | `boundary_condition_bypass` | 白盒+黑盒 |
| **批量赋值检测** | `mass_assignment` | 白盒+黑盒 |
| **NoSQL 注入检测** | `nosql_injection` | 白盒+黑盒 |
| **JS 原型链污染检测** | `js_prototype_chain_abuse` | 白盒+黑盒 |
| **竞态条件检测** | `race_conditions` | 白盒+黑盒 |
| **信息泄露检测** | `information_disclosure` | 白盒+黑盒 |
| **硬编码凭证/密钥/令牌检测** | `hardcoded_credentials` | 白盒：源码/配置 |
| **WebSocket 攻击面检测** | `websocket_attack_surface` | 黑盒 |
| **CORS 错误配置检测** | `cross_origin_policy_abuse` | 黑盒 |
| **MFA 绕过检测** | `multi_factor_evasion` | 黑盒 |
| **子域名接管检测** | `subdomain_takeover` | 黑盒 |
| **点击劫持检测** | `ui_redress_attacks` | 黑盒 |
| **FastAPI 专项审计** | `fastapi` | 白盒：FastAPI 项目 |
| **GraphQL 专项审计** | `graphql` | 白盒+黑盒：GraphQL API |
| **Next.js 专项审计** | `nextjs` | 白盒：Next.js 项目 |
| **Kubernetes 安全检测** | `kubernetes` | 黑盒：K8s 集群 |
| **Supabase 专项审计** | `supabase` | 白盒：Supabase 项目 |
| **Firebase 专项审计** | `firebase_firestore` | 白盒：Firebase 项目 |
| **依赖风险审计** | `dependency_rules` | 白盒 |
| **安全配置审计** | `config_rules` | 白盒 |
| **代码质量审计** | `code_quality_rules` | 白盒 |
| **工具扫描（ffuf）** | `ffuf` | 黑盒：Web 模糊测试 |
| **工具扫描（sqlmap）** | `sqlmap` | 黑盒：SQL 注入自动化 |
| **工具扫描（nuclei）** | `nuclei` | 黑盒：漏洞扫描 |
| **工具扫描（httpx）** | `httpx` | 黑盒：HTTP 探测 |
| **工具扫描（katana）** | `katana` | 黑盒：Web 爬虫 |
| **工具扫描（nmap）** | `nmap` | 黑盒：端口扫描 |
| **工具扫描（subfinder）** | `subfinder` | 黑盒：子域名枚举 |
| **浏览器自动化测试** | `agent_browser` | 黑盒：浏览器交互 |
| **Python 脚本自动化** | `python` | 通用：自定义脚本 |

4. **如果子 agent 需要额外知识**，子 agent 自身可在运行时使用 `load_skill` 按需加载
5. **不要加载与 Web 应用无关的技能** — 以下技能属于 C/C++ 项目审计专用，在 Web 审计模式下不可用：`c_project`、`buffer_overflow`、`memory_safety`、`format_string`、`integer_overflow`、`c_crypto_audit`、`build_verification`、`file_operations`、`false_positive_elimination`、`adversarial_verification`。工具级约束已生效，你只能选择白名单内的技能
6. **白盒代码审计优先使用 validation 类技能**（如 `sql_injection`、`xss`、`ssrf`），黑盒测试可组合使用 tooling 类技能（如 `ffuf`、`sqlmap`、`nuclei`）和 validation 类技能
7. **框架专项技能**（如 `fastapi`、`nextjs`、`graphql`）仅在项目使用对应技术栈时加载