---
name: header-injection
description: 覆盖 CRLF/响应拆分、缓存投毒、Host 头混淆、Cookie 固定及代理/转发头走私的 HTTP 头注入测试
---

# HTTP 头注入（HTTP Header Injection）

头注入将用户输入转化为协议级别的控制：响应拆分、缓存投毒、会话固定、认证绕过和请求走私都可以追溯到未经过规范化处理的服务器可控头值。漏洞通常存在于中间层——将请求值复制到响应头的框架、信任转发头的代理、使用攻击者可影响的值作为键的缓存。将任何到达头部的用户可控值视为等同于代码执行，直到证明并非如此。

## 攻击面

**到达头的输入形式**
- 被回显到 `Set-Cookie`、`Location`、`Content-Type`、`Content-Disposition`、`Link`、自定义 `X-*` 的查询/请求体/路径值
- 被重新发送到响应中的请求头（Referer、User-Agent、X-Forwarded-*、自定义关联 ID）
- Webhook/回调流程中服务器使用用户提供的 URL 构建出站请求（Host、Referer）
- 由用户输入填充的出站邮件头（To/From/Subject）

**允许注入的代码模式**
- 直接将用户输入拼接到头值中而未进行 CR/LF 剥离
- 接受头值为字符串并逐字序列化的框架（无规范化）
- 信任上游任何人可伪造的 `X-Forwarded-*` / `Forwarded` / `X-Real-IP` 的代理链
- 在认证层之后仍被遵守的 `X-HTTP-Method-Override` 及类似方法篡改头

**传输和解析器层**
- HTTP/1.0、HTTP/1.1、HTTP/2、HTTP/3 各自以不同方式解析帧结构
- CDN / 反向代理 → 应用服务器（双方可能对帧结构解析不一致）
- 分块传输编码边界和 multipart/form-data 分隔符

## 高价值目标

- 密码重置和账户恢复流程（Host 头决定发送给用户的链接）
- OAuth / SSO 重定向端点（`Location`、`redirect_uri` 回显）
- 信任 `X-Forwarded-For` / `X-Real-IP` 用于 IP 白名单或速率限制的认证网关
- CDN / WAF 缓存（用包含用户信息的响应投毒公共缓存）
- 依赖 Host 或 `X-Tenant-Id` 路由的多租户系统
- 文件下载端点（`Content-Disposition` 文件名来源于用户输入）
- 用户输入进入消息头的出站通知/邮件系统

## 信息收集

### 头信息清单

- 枚举每个随输入变化的响应头——翻转查询/请求体/cookie 值并比较 `Set-Cookie`、`Location`、`Content-Type`、`Content-Disposition`、`ETag`、`Vary`、自定义 `X-*`
- 对每个变化的头，识别来源字段（用户可控 vs 服务器派生）
- 查找反映到响应中的请求头（错误页面的 Referer、关联 ID 中的 User-Agent、回显的 X-Forwarded-Host）

### CR/LF 与空白字符变体

- 裸 LF（`%0a`）、裸 CR（`%0d`）、CRLF（`%0d%0a`）
- 双重编码（`%250d%250a`）用于仅解码一次的 WAF
- CR/LF 的超长 UTF-8 编码（`%c0%8d`、`%c0%8a`）——不符合规范但某些解析器接受
- Unicode 行/段落分隔符（`%e2%80%a8` U+2028、`%e2%80%a9` U+2029）——有时会被中间件折叠为 LF
- 制表符（`%09`）——RFC 7230 允许头字段值中的制表符，可用于绕过简单的 `\s+` 过滤器
- 空字节（`%00`）——可在某些解析器中截断头值

### 解析器和服务器指纹识别

- `Server`、`Via`、`X-Powered-By`、`X-AspNet-Version`、`X-Served-By`、`CF-Ray`、`X-Amzn-RequestId` 揭示技术栈
- `Vary`、`Age`、`X-Cache`、`CF-Cache-Status` 揭示缓存层和键组成
- 同一载荷通过 HTTP/1.1 vs HTTP/2 vs 分块发送——比较状态、头和响应体长度以识别解析差异
- 比较 `Host` 和 `X-Forwarded-Host` 的优先级：发送两者但值不同，观察哪个在重定向、链接和日志条目中生效

## 关键漏洞

### CRLF 响应拆分与走私

注入 `\r\n\r\n` 终止当前响应并在前面插入第二个攻击者控制的响应。缓存或下游代理可能将第一个响应作为缓存键，而将第二个响应提供给其他用户。

```
GET /redirect?to=foo%0d%0aSet-Cookie:%20admin=1%0d%0a%0d%0a<html>poisoned</html> HTTP/1.1
```

请求走私是同一原语在请求层的应用：注入一个头导致代理和后端对消息帧结构产生分歧——最常见的是冲突的 `Content-Length` 和 `Transfer-Encoding`，或两个值不同的 `Content-Length` 头。后端读取一个请求，前端读取另一个；剩余的字节成为预置到下一位受害者连接中的走私请求。

### 缓存投毒

- **非键输入 → 键响应**：影响响应体但不在缓存键中的输入（在链接中回显的 `X-Forwarded-Host`、在 HTML 中反映的非键查询参数）
- **`Vary` 操控**：注入 `Vary` 头过度碎片化缓存（DoS 风格）或碎片化不足（跨用户提供服务）
- **`X-Forwarded-Proto` / `X-Forwarded-Host` 投毒**：后端使用这些头构建响应中的规范 URL；CDN 缓存带有攻击者控制链接的响应
- **`Cache-Control` 注入**：翻转 `private` 为 `public`（或反之）改变缓存资格；注入 `max-age=999999` 持久投毒，或 `max-age=0` / `no-cache` 刷新缓存——`Age` 由缓存自身生成，不是新鲜度控制字段，无需关注
- **Web 缓存欺骗**：通过追加可缓存扩展名诱使缓存在公开 URL（`/account/profile.css`）存储已认证的响应

### Host 头混淆

后端通常在构建绝对 URL 时信任 `Host`（或 `X-Forwarded-Host`）——密码重置邮件、OAuth `redirect_uri`、规范链接标签。发送伪造的 Host 生成指向攻击者控制基础设施的重置链接，该链接仍携带受害者的重置令牌。

```
POST /password-reset HTTP/1.1
Host: attacker.tld
```

另需测试：`Host` 和 `X-Forwarded-Host` 之间的优先级、IPv6 括号（`Host: [::1]:80`）、尾部点号（`Host: example.com.`）和端口混淆（`Host: example.com:@attacker.tld`）。

### Cookie / Set-Cookie 操控

- 注入 `Domain=.example.com` 或 `Path=/` 扩大攻击者设置 cookie 的范围
- 注入 `SameSite=None; Secure` 允许跨站包含
- 注入 `Max-Age=999999999` 持久化，或 `Max-Age=-1` 清除受害者会话
- 注入与真实会话 cookie 同名的 cookie——优先级规则允许同域攻击者覆盖它（cookie tossing）
- 反射型 cookie XSS：如果 cookie 值随后在 HTML 中未转义渲染，注入点是头但接收点是页面

### 代理和转发头伪造

`X-Forwarded-*` 系列是信息性的——没有协议保证其来源。任何信任其控制边界之外的这些头的应用程序都是可利用的。

- `X-Forwarded-For: 127.0.0.1` 绕过基于客户端 IP 的 IP 白名单或速率限制
- `X-Forwarded-Proto: https` 满足"仅 HTTPS"检查同时仍使用 HTTP
- `X-Forwarded-Host: attacker.tld` 用于上述 Host 混淆变体
- `X-Real-IP`、`Client-IP`、`True-Client-IP`、`CF-Connecting-IP`、`Forwarded`（RFC 7239）——相同原语，不同头名称；全部尝试
- `X-Original-URL` / `X-Rewrite-URL`（IIS、ASP.NET）——认证检查后的服务器端 URL 重写，经典管理面板认证绕过

### Content-Type / 编码混淆

- 向返回 JSON 的端点注入 `Content-Type: text/html`；浏览器可能嗅探并渲染 → XSS
- 在 `Content-Type` 中注入 `charset=utf-7` 实现通过 UTF-7 编码载荷的传统 XSS
- 注入 `Content-Disposition: inline` 将下载切换为页面内渲染
- 注入 `Content-Encoding: gzip` 但不实际压缩——客户端解码失败，可能在错误路径中泄露原始响应字节
- *缺少* `X-Content-Type-Options: nosniff` 是启用上述嗅探攻击的前提条件；该头是加固控制，不是攻击面——但如果服务器在不同端点间不一致地设置它，针对未设置的端点进行攻击

### 通过响应头的 XSS

- `Location: javascript:alert(1)` 如果重定向目标未转义反映（浏览器通常阻止，但某些传统客户端和 Electron 类宿主不阻止）
- `Location: data:text/html,<script>alert(1)</script>` ——同样注意
- `Refresh: 0; url=javascript:alert(1)` ——传统的 `Refresh` 头等效于无 JavaScript 的 meta refresh
- 反射型请求头 XSS：`Referer` 回显到自定义错误页面、`User-Agent` 回显到调试头——结合 CRLF 注入与响应体注入接收点

### 通过头的开放重定向

- `Location` 是最明显的
- `Refresh: 0; url=https://attacker.tld` ——绕过某些仅过滤 `Location` 的机制
- `Link: <https://attacker.tld>; rel="canonical"` ——通常仅为信息性，但被 SEO 工具和某些客户端消费
- `X-Accel-Redirect: /internal/file`（Nginx）——如果用户输入到达此处，内部文件变得可访问

### HTTP/2 伪头和帧混淆

- HTTP/2 将头分为伪头（`:method`、`:path`、`:authority`、`:scheme`）和常规字段。降级到 HTTP/1.1 的服务器有时会错误处理伪头值，从而在 H2 → H1 边界实现走私。
- HTTP/2 将头名称转为小写；区分大小写的上游 H1 过滤器可能漏掉小写变体，而 H2 后端却接受。
- HEADERS / CONTINUATION 帧拆分：载荷跨越帧，中间件对是否在应用过滤器前重新组装存在分歧。

## 绕过技术

**编码**
- URL 编码（`%0d%0a`）和双重编码（`%250d%250a`）用于解码次数错误的 WAF
- 在单个载荷中混合编码：`%0d%0A`、`%0D\n`、交替大小写
- 等效换行的 Unicode：U+2028 / U+2029（有时折叠为 LF）、CR/LF 的超长 UTF-8

**头规范化的边界情况**
- 头名称和值中的前导/尾部空白和制表符
- 头折叠（RFC 7230 的 obs-fold——形式上已废弃，但某些解析器仍接受以空白开始的续行）
- 重复头——RFC 说用 `,` 连接；实践中服务器取第一个、最后一个，或与其前方的代理不同

**方法和方法的覆盖**
- `X-HTTP-Method-Override: PUT`（以及 `X-Method-Override`、`X-HTTP-Method`）在框架先检查覆盖再应用基于方法的授权时，可以访问状态变更处理器
- 从服务器端或非浏览器客户端（curl、内部工具、服务器到服务器代理）有效；从浏览器出发该头是非安全列表头，会触发 CORS 预检，因此本身不是 CSRF 原语

**头名称游戏**
- 大小写变形用于对精确大小写敏感的过滤器
- 头名称中的空字节截断（`X-Forwarded-For\x00Evil`）对在 NUL 处停止的解析器

## 测试方法论

1. **清点变化头**——枚举每个值随输入变化的响应头
2. **探测 CR/LF 规范化**——向每个变化的头源注入 `%0d%0a`（及编码变体）；观察第二行是否作为真正的头生效
3. **测试 Host / X-Forwarded-Host**——用攻击者控制的 Host 提交密码重置或任何链接生成流程；确认响应或后续邮件中的链接
4. **探测转发头**——对 IP 受限端点（管理界面、速率限制）伪造 `X-Forwarded-For`、`X-Real-IP`、`True-Client-IP`、`CF-Connecting-IP`
5. **测试缓存键/响应内容分离**——找到改变响应体但不在缓存键中的输入；确认来自不同会话的第二个请求看到投毒的响应
6. **测试方法覆盖**——`X-HTTP-Method-Override` 配合可通过 POST 或 GET 访问的状态变更端点
7. **测试请求走私对**——对任何前端→后端对测试冲突的 `Content-Length` 和 `Transfer-Encoding`、两个 `Content-Length` 头、畸形的分块编码
8. **跨协议**——通过 HTTP/1.1 和 HTTP/2 重放载荷；比较行为差异

## 验证

1. 展示两个不同的用户（或会话）接收基于攻击者提供的头的键控内容——证明缓存投毒
2. 捕获指向攻击者控制主机的密码重置/OAuth 链接——证明 Host 注入
3. 展示同一端点在使用和不使用伪造转发头时返回不同的认证决策
4. 对于响应拆分：展示下游缓存或代理将注入的第二个响应提供给不相关的请求
5. 对于请求走私：展示一个受害者请求看到来自不同请求的数据被附加（不仅仅是时间或单次异常）
6. 所有发现应产生持久化产物（缓存响应、发送的邮件、日志条目、会话变更）——瞬时异常不是验证

## 误报判定

- 随输入变化但在缓存中正确键控的头（有意个性化，Vary 设置正确）
- `X-Forwarded-*` 被反射回来但仅用于日志记录——不是安全边界，可能不可利用
- 浏览器阻止 `Location: javascript:` 或 `Location: data:` ——协议中存在该能力但大多数现代浏览器拒绝导航
- CRLF 出现在响应头中但在到达任何客户端或缓存前被外部代理剥离
- 请求走私指标实际是正常的管道或 keep-alive 行为

## 影响

- 跨用户缓存投毒（页面篡改、XSS、通过缓存认证响应接管账户）
- 通过 Host 混淆的密码重置/OAuth 流程实现账户接管
- 信任转发头的端点的认证绕过
- 会话固定和 cookie tossing 导致账户劫持
- 用于钓鱼/OAuth `redirect_uri` 滥用的开放重定向
- 请求走私——一个受害者的请求读取另一个受害者的响应，包括认证头和 cookies
- 通过头名称和编码技巧绕过 WAF/检测

## 专家技巧

1. 最快的突破口通常是密码重置或 OAuth 流程中的 Host / `X-Forwarded-Host`——先尝试，只需一次请求
2. 对于缓存投毒，先找到*非键*输入（影响响应体但不在缓存键中的头）；其余自然跟随
3. `X-HTTP-Method-Override` 对在基于方法的认证检查之前路由的端点产出极高——从服务器端/非浏览器调用者使用最有效（在浏览器中触发 CORS 预检，因此不是 CSRF 原语）
4. 走私存在于边界——识别代理 → 后端对（CDN → 源站、入口 → 服务）并针对帧结构分歧
5. 针对 IIS / ASP.NET 管理端点的 `X-Original-URL` / `X-Rewrite-URL` 仍是高产出的绕过方式
6. 在声称 CRLF 成功之前，验证第二行作为真正的头在缓存或下游消费者中生效——许多服务器静默剥离 CRLF
7. 出站邮件流程是独立但相关的攻击面——用户输入流入 SMTP 头（To、Cc、Subject、Reply-To）是相同根因的另一种注入类别

## 总结

头注入本质上是规范化失败：在请求 → 响应路径上，用户输入在未进行 CR/LF 剥离或正确转义的情况下到达了头值。影响从开放重定向到缓存投毒再到请求走私不等，取决于哪个下游组件信任生成的头。审计每个值随输入变化的头，将每个 `X-Forwarded-*` / Host 信任视为需要明确理由的安全边界。
