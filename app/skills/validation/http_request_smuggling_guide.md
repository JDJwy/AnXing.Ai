---
name: http-request-smuggling
description: 利用前后端服务器对 HTTP 请求边界解析差异实现的请求走私攻击测试，覆盖 CL.TE、TE.CL、H2.CL、H2.TE 及 HTTP/2 不同步技术
---

# HTTP 请求走私（HTTP Request Smuggling）

HTTP 请求走私（HRS）利用前端代理和后端服务器对 HTTP 请求边界划分的差异。当两个系统对 `Content-Length` 和 `Transfer-Encoding` 头的解析不一致时，攻击者可以在后端套接字中预置一个隐藏请求，该请求被前置到下一个合法用户的请求之前。影响范围从绕过前端安全控制到完全跨用户会话劫持。

## 攻击面

**基础设施拓扑**
- 源站服务器前方的 CDN 或负载均衡器（Cloudflare、Nginx、HAProxy、AWS ALB）
- 反向代理链（Nginx → Gunicorn、HAProxy → Node.js、Varnish → Apache）
- 转发到微服务的 API 网关
- HTTP/2 前端到 HTTP/1.1 后端的转换（H2.CL / H2.TE）
- 终止并重新转发请求的隧道服务器或 WAF

**涉及的 HTTP 版本**
- HTTP/1.1：CL.TE 和 TE.CL 经典走私
- HTTP/2：H2.CL（降级时注入 Content-Length）和 H2.TE（注入 Transfer-Encoding）
- HTTP/3：新兴的基于 QUIC 的不同步（较不常见，研究阶段）

**解析器差异**
- 对重复 `Content-Length` 头的处理
- 当 `Content-Length` 和 `Transfer-Encoding` 同时存在时的处理方式
- 通过空白、制表符、大小写或无效扩展名混淆分块大小

## 高价值目标

- 前端安全控制（通过不同步绕过认证）
- 多用户共享的端点（高流量 API、聊天、动态消息）
- 请求捕获端点（搜索、日志、分析）
- 会话敏感端点（认证回调、账户设置）
- 通过同一连接池代理的内部管理界面

## 核心概念

### CL.TE — 前端使用 Content-Length，后端使用 Transfer-Encoding

前端读取 `Content-Length: X` 个字节并转发。后端读取直到 `0\r\n\r\n` 块终止符。攻击者在 `0` 终止符后追加一个隐藏请求，前端认为该请求属于同一请求体，但后端将其视为新请求。

```http
POST / HTTP/1.1
Host: target.com
Content-Length: 6
Transfer-Encoding: chunked

0

G
```
`G` 留在后端套接字缓冲区，被前置到下一个请求之前。

### TE.CL — 前端使用 Transfer-Encoding，后端使用 Content-Length

前端读取分块请求体直至完成。后端仅读取 `Content-Length` 个字节，将剩余部分留在套接字上。

```http
POST / HTTP/1.1
Host: target.com
Content-Type: application/x-www-form-urlencoded
Content-Length: 3
Transfer-Encoding: chunked

8
SMUGGLED
0


```

### H2.CL — HTTP/2 前端降级到 HTTP/1.1，注入 Content-Length

HTTP/2 在其自身帧结构中不存在 `Content-Length` vs `TE` 的歧义。但当前端降级到 HTTP/1.1 与后端通信时，攻击者可以在 HTTP/2 请求中注入与实际请求体长度冲突的 `content-length` 头。注意：`content-length` 是常规 HTTP/2 头——伪头仅限于 `:method`、`:path`、`:authority` 和 `:scheme`：
```
:method POST
:path /
:authority target.com
content-type application/x-www-form-urlencoded
content-length: 0

SMUGGLED_PREFIX
```

### H2.TE — HTTP/2 注入 Transfer-Encoding 头

在 HTTP/2 头中注入 `transfer-encoding: chunked`（HTTP/2 规范禁止此操作，但某些前端会透传）。后端接收到两个头，可能优先使用 TE 而非 CL。

```
:method POST
:path /
transfer-encoding: chunked

0

SMUGGLED
```

## 关键漏洞

### 前端安全控制绕过

前端代理通过检查请求头并基于规则阻止或允许来执行认证或 IP 限制。如果走私的前缀绕过了前端（因为它从前端的视角看埋在前一个请求的请求体中），后端处理时不会经过安全检查。

**PoC 结构（CL.TE）：**
```http
POST /not-restricted HTTP/1.1
Host: target.com
Content-Length: 100
Transfer-Encoding: chunked

0

GET /admin HTTP/1.1
Host: target.com
X-Forwarded-Host: target.com
Content-Length: 10

x=1
```
`GET /admin` 被后端视为源自受信任代理 IP 的新合法请求。

### 跨用户请求捕获

用部分请求前缀投毒后端套接字，将下一个受害者用户的请求（包括其 cookies、令牌、请求体）捕获到受控端点（搜索、评论提交）的响应中。

**PoC 结构（CL.TE 捕获）：**
```http
POST /search HTTP/1.1
Host: target.com
Content-Length: 120
Transfer-Encoding: chunked

0

POST /search HTTP/1.1
Host: target.com
Content-Type: application/x-www-form-urlencoded
Content-Length: 100

q=
```
走私前缀中的 `Content-Length: 100` 比实际走私请求体长，因此后端等待 100 字节——这些字节来自*下一个*用户的请求。`/search` 端点反映查询，捕获后续请求的请求头和体。

### 响应队列投毒

在管道化连接上，导致错位的响应被发送给错误的用户（HTTP/1.1 响应队列投毒）。用于传递攻击者控制的内容或窃取其他用户的响应。

### 请求反射 / 缓存投毒链

走私一个命中可缓存端点并带有注入 `Host` 头的前缀。如果缓存仅以 URL 为键存储响应，投毒的响应将被提供给所有请求该 URL 的用户。

### WebSocket 握手劫持

如果代理执行 WebSocket 升级，走私的 `Upgrade` 请求可以劫持来自后续用户的现有 WebSocket 连接。

## 检测技术

### 基于时间的检测

**CL.TE：** 发送一个 `Content-Length` 完整但 `Transfer-Encoding` 请求体缺少 `0\r\n\r\n` 终止符的请求。CL.TE 漏洞的后端会等待终止符，导致超时。

```http
POST / HTTP/1.1
Host: target.com
Transfer-Encoding: chunked
Content-Length: 6

3
abc
X
```
如果响应延迟 10-30 秒，可能存在 CL.TE 不同步。

**TE.CL：** 发送一个具有完整分块请求体（包括 `0\r\n\r\n` 终止符以使前端满意）但 `Content-Length` 设置为比实际请求体*更多*字节的请求。使用 Content-Length 的后端等待永远不会到来的剩余字节——产生 10-30 秒超时。将 Content-Length 设置为*少于*请求体会导致套接字投毒（差异响应检测），而不是超时。

### 差异响应检测

按顺序发送两个请求。如果第二个请求收到意外响应（错误、重定向、错误内容），第一个可能已投毒了套接字。在走私前缀中使用唯一字符串以确认。

### Content-Length + Transfer-Encoding 组合

```http
Transfer-Encoding: xchunked        # 非标准值，某些 FE 忽略，BE 接受
Transfer-Encoding: chunked         # 值前有前导空格（冒号+空格后的 0x20 字节）
Transfer-Encoding:	chunked        # 值前有制表符
Transfer-Encoding: x
Transfer-Encoding: chunked         # 重复 TE 头，BE 使用最后一个
```

## Transfer-Encoding 混淆

强制 TE 分歧：
```
Transfer-Encoding: xchunked
Transfer-Encoding : chunked       # 冒号前有空格
X: X<CRLF>Transfer-Encoding: chunked # 头注入——在 <CRLF> 处注入实际 CRLF 字节，而非字面字符串 \r\n
Transfer-Encoding: chunked<CRLF>Transfer-Encoding: x  # 两次 TE——在 <CRLF> 处注入实际 CRLF 字节
```

## HTTP/2 特定检测

- 发送带有与实际请求体长度不同的注入 `content-length` 常规头的 HTTP/2 请求
- 在 HTTP/2 头中注入 `transfer-encoding: chunked`（规范禁止但有时被透传）
- 使用 HTTP/2 头注入：如果前端将头值未转义地传递给 HTTP/1.1 后端，在头值中注入换行符
- 观察 HTTP/2 连接 ID 是否对应到后端的持久 HTTP/1.1 连接（连接复用放大影响）

## 测试方法论

1. **映射代理链**——识别前端（CDN、负载均衡器、WAF）和后端（应用服务器）
2. **探测 CL.TE**——发送带有不匹配分块终止符的时间探测；观察延迟
3. **探测 TE.CL**——发送带有完整分块请求体但 Content-Length 大于实际请求体的时间探测；观察后端超时
4. **混淆 TE 头**——尝试每种混淆变体（制表符、额外空格、重复、非标准值）
5. **用差异响应确认**——发送两个快速连续相同请求；如果第二个收到意外响应，套接字已被投毒
6. **尝试绕过利用**——构造走私的 `GET /admin` 或受限端点并观察后端是否接受
7. **尝试捕获**——用指向反射端点的部分 POST 投毒；等待后续请求填充缓冲区
8. **测试 H2.CL/H2.TE**——如果目标支持 HTTP/2，通过 HTTP/2 连接重复相同探测

## 验证

1. 在 CL.TE 或 TE.CL 探测上显示 10+ 秒的时间差异并解释机制
2. 演示绕过：走私对 `/admin` 的请求收到 200 响应，而直接请求返回 403
3. 对于捕获：展示后续用户的 `Cookie` 或 `Authorization` 头出现在受控端点的响应中
4. 在走私前缀中使用唯一标记字符串以排除时间噪声
5. 提供走私请求的精确原始字节

## 误报判定

- 与走私无关的通用网络延迟或服务器端处理延迟
- 服务器持续在第一个请求后关闭连接（无连接复用，无套接字共享）
- 端到端 HTTP/2 到后端的 HTTP/2（无 HTTP/1.1 降级，无不同步攻击面）
- 在转发前规范化 TE/CL 头的 WAF 或代理（消除歧义）

## 影响

- 通过走私请求绕过前端访问控制实现认证和授权绕过
- 通过捕获包含会话令牌的请求实现跨用户会话劫持
- 影响所有缓存资源用户的缓存投毒
- 绕过前端 IP 限制的内部服务访问
- 通过共享连接上下文中的响应队列投毒传递 XSS

## 专家技巧

1. 使用 Burp Suite 的 HTTP Request Smuggler 扩展作为快速扫描器，但始终手动确认——误报常见
2. TE 混淆是最可靠的路径；`Transfer-Encoding: xchunked` 在许多 Apache/IIS 后端上有效
3. 检测期间保持走私前缀短小；在尝试捕获攻击前使用最小请求体确认不同步
4. H2.CL 是最有影响力的现代变体——许多 CDN 将 HTTP/2 转换为 HTTP/1.1 并从 HTTP/2 请求中发送的 `content-length` 常规头（非伪头——作为普通头字段注入）派生 `Content-Length`
5. 在捕获攻击中，将走私前缀中的 `Content-Length` 设置为比部分请求体大 50-100 字节，以捕获来自下一个用户的完整认证头
6. 首先在低流量时段测试以避免影响真实用户；始终获得捕获尝试的明确授权
7. 如果时间探测不一致，在相同连接上管道化两个请求并寻找意外的响应交换

## 总结

HTTP 请求走私通过在代理链中每个跳点强制执行一致的 TE/CL 解释、优先使用端到端 HTTP/2 以及让后端服务器拒绝或规范化歧义请求来消除。在代理层面，不要转发原始请求中不存在的 TE 头，并将冲突的 CL + TE 视为硬错误。