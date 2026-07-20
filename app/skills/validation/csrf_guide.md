---
name: csrf
description: CSRF 测试，涵盖令牌绕过、SameSite Cookie、CORS 错误配置和状态变更请求滥用
---

# CSRF

跨站请求伪造滥用了跨源的隐式认证（Cookie、HTTP 认证）。不要仅依赖 CORS；对每次状态变更强制执行不可重放的令牌和严格的来源检查。

## 攻击面

**会话类型**
- 使用基于 Cookie 的会话和 HTTP 认证的 Web 应用
- JSON/REST、GraphQL（GET/持久化查询）、文件上传端点

**认证流程**
- 登录/登出、密码/邮箱变更、MFA 开关

**OAuth/OIDC**
- 授权、令牌、登出、断开/连接端点

## 高价值目标

- 凭证和个人资料变更（邮箱/密码/电话）
- 支付和资金转移、订阅/套餐变更
- API 密钥/机密生成、PAT 轮换、SSH 密钥
- 2FA/TOTP 启用/禁用；备份码；设备信任
- OAuth 连接/断开；登出；账户删除
- 管理员/员工操作和模拟流程
- 文件上传/删除；访问控制变更

## 侦察

### 会话和 Cookie

- 检查 Cookie：HttpOnly、Secure、SameSite（Strict/Lax/None）
- Lax 允许在顶层跨站点 GET 上发送 Cookie；None 需要 Secure
- 确定是否使用 Authorization 头部或 bearer 令牌（通常不易受 CSRF 影响）vs Cookie（易受 CSRF 影响）

### 令牌和头部检查

- 定位反 CSRF 令牌（隐藏输入、meta 标签、自定义头部）
- 测试移除、跨请求重用、跨会话重用、绑定到方法/路径
- 验证服务端在状态变更时检查 Origin 和/或 Referer
- 测试 null/缺失和跨源值

### 方法和内容类型

- 确认 GET、HEAD 或 OPTIONS 是否执行状态变更
- 尝试使用简单内容类型以避免预检：`application/x-www-form-urlencoded`、`multipart/form-data`、`text/plain`
- 探测自动将 `text/plain` 或表单编码体强制转换为 JSON 的解析器

### CORS 配置

- 识别 `Access-Control-Allow-Origin` 和 `-Credentials`
- 过于宽松的 CORS 不是 CSRF 修复措施，且可能将 CSRF 转化为数据窃取
- 测试每个端点的 CORS 差异；预检与简单请求的行为可能不同

## 关键漏洞

### 导航 CSRF

- 自动向目标源提交表单；当 Cookie 被发送且无令牌/来源检查时有效
- 如果服务端误用 GET 或将操作链接到 GET 回调，顶层 GET 导航可能触发状态变更

### 简单内容类型 CSRF

- `application/x-www-form-urlencoded` 和 `multipart/form-data` POST 不需要预检
- `text/plain` 表单体可绕过验证器并在服务端解析

### JSON CSRF

- 如果服务端从 `text/plain` 或表单编码体解析 JSON，构造参数以重建 JSON
- 某些框架通过表单字段接受 JSON 键（例如 `data[foo]=bar`）或宽松处理重复键

### 登录/登出 CSRF

- 强制登出以清除 CSRF 令牌，然后链式登录 CSRF 将受害者绑定到攻击者的账户
- 登录 CSRF：向受害者浏览器提交攻击者凭据；后续操作在攻击者账户下进行

### OAuth/OIDC 流程

- 滥用通过 GET 或表单 POST 可达且无来源检查的授权/登出端点
- 利用顶层导航上的宽松 SameSite
- 开放重定向或宽松的 redirect_uri 验证可与 CSRF 链式结合，迫使未授权的授权

### 文件和操作端点

- 文件上传/删除通常缺少令牌检查；伪造 multipart 请求以修改存储
- 作为简单 POST 链接暴露的管理操作通常可 CSRF

### GraphQL CSRF

- 如果查询/变更允许通过 GET 或持久化查询，利用编码载荷进行顶层导航
- 批量操作可能在名义上安全的请求中隐藏变更

### WebSocket CSRF

- 浏览器在 WebSocket 握手中发送 Cookie
- 在服务端强制执行 Origin 检查；无此检查时，跨站点页面可打开已验证的 socket 并发出操作

## 绕过技巧

### SameSite 细微差别

- Lax 默认 Cookie 在顶层跨站点 GET 中发送但不在 POST 中发送
- 利用 GET 状态变更和基于 GET 的确认步骤
- 遗留或非标准客户端可能忽略 SameSite；跨浏览器/设备验证

### Origin/Referer 混淆

- Sandbox/iframe 可产生 null Origin；某些框架错误地接受 null
- `about:blank`/`data:` URL 更改 Referer
- 确保服务端要求显式的 Origin/Referer 匹配

### 方法覆盖

- 后端遵守 `_method` 或 `X-HTTP-Method-Override` 可能通过简单 POST 允许破坏性操作

### 令牌弱点

- 接受缺失/空令牌
- 令牌未绑定到会话、用户或路径
- 令牌可无限重用；在 GET 中使用令牌
- 不带 Secure/HttpOnly 的双重提交 Cookie，或带可预测的令牌源

### 内容类型切换

- 在表单、multipart 和 `text/plain` 之间切换以访问不同的代码路径
- 使用重复键和数组形态混淆解析器

### 头部操纵

- 通过 meta refresh 或从 `about:blank` 导航去除 Referer
- 测试 null Origin 接受
- 利用错误配置的 CORS 添加自定义头部，服务端误将其视为 CSRF 令牌

## Special Contexts

### 移动/SPA

- 深度链接和嵌入式 WebView 可能自动发送 Cookie；通过构造的意图/链接触发操作
- 仅依赖 bearer 令牌的 SPA 不易受 CSRF 影响，但混合 Cookie 和 API 的应用仍可能脆弱

### 集成

- Webhook 和后台工具有时暴露面向员工的状态变更 GET
- 确认那里也有 CSRF 防御

## 链式攻击

- CSRF + IDOR：一旦知道引用，强制对其他用户资源执行操作
- CSRF + 点击劫持：引导用户交互以绕过 UI 确认
- CSRF + OAuth 混淆：将受害者会话绑定到非预期的客户端

## 测试方法

1. **盘查端点** - 所有状态变更端点，包括管理员/员工
2. **记录请求详情** - 方法、内容类型、是否可通过简单请求到达
3. **评估会话模型** - 带 SameSite 属性的 Cookie、自定义头部、令牌
4. **检查防御** - 反 CSRF 令牌和 Origin/Referer 执行
5. **尝试无预检投递** - 表单 POST、text/plain、multipart/form-data
6. **测试导航** - 顶层 GET 导航
7. **跨浏览器验证** - 行为因 SameSite 和导航上下文而异

## 验证

1. 展示一个跨源页面，在仅访问的情况下触发状态变更而无需用户交互
2. 显示移除反 CSRF 控制（令牌/头部）被接受，或 Origin/Referer 未被验证
3. 在至少两个浏览器或上下文中证明行为（顶层导航 vs XHR/fetch）
4. 为同一账户提供前后状态证据
5. 如果存在防御，展示绕过它们的确切条件（内容类型、方法覆盖、null Origin）

## 误报

- 存在并要求令牌验证；Origin/Referer 一致执行
- 跨站点请求不发送 Cookie（SameSite=Strict，无 HTTP 认证）且无简单请求的状态变更
- 仅影响幂等、非敏感操作

## 影响

- 账户状态变更（邮箱/密码/MFA），通过登录 CSRF 进行会话劫持
- 金融操作、管理操作
- 持久授权变更（角色/权限翻转、密钥轮换）和数据丢失

## 专业建议

1. 优先使用无预检向量（表单编码、multipart、text/plain）和顶层 GET（如可用）
2. 首先测试登录/登出、OAuth 连接/断开和账户链接
3. 显式验证 Origin/Referer 行为；不要假设框架执行它们
4. 切换 SameSite 并观察导航 vs XHR 的差异
5. 对于 GraphQL，尝试携带变更的 GET 查询或持久化查询
6. 始终尝试方法覆盖和解析器差异
7. 当视觉确认阻止 CSRF 时结合点击劫持

## 总结

只有当状态变更需要攻击者无法提供的密钥且服务端验证调用者来源时，CSRF 才能被消除。令牌和 Origin 检查必须在方法、内容类型和传输之间保持一致。
