---
name: nextjs
description: Next.js 安全测试手册，涵盖 App Router、Server Actions、RSC 和 Edge 运行时漏洞
---

# Next.js

Next.js 应用的安全测试。聚焦于跨运行时（Edge/Node）的授权漂移、缓存边界、Server Actions 和中间件绕过。

## 攻击面

**路由器**
- App Router (`app/`) 和 Pages Router (`pages/`) 常共存
- Route Handlers (`app/api/**`) 和 API routes (`pages/api/**`)
- 中间件：项目根目录的 `middleware.ts`

**运行时**
- Node.js（完整的 API 访问）
- Edge（V8 隔离环境，受限 API）

**渲染和缓存**
- SSR、SSG、ISR、按需重新验证
- 带 fetch 缓存的 RSC（React Server Components）
- 草稿/预览模式

**数据路径**
- Server Components、Client Components
- Server Actions（带 `Next-Action` 请求头的流式 POST）
- `getServerSideProps`、`getStaticProps`

**集成**
- NextAuth.js（回调、CSRF、callbackUrl）
- `next/image` 优化和远程加载器

## 高价值目标

- 中间件保护的路由（认证、地理、A/B 测试）
- 管理员/员工路径、草稿/预览内容、按需重新验证端点
- RSC 载荷和 flight 数据、流式响应
- 图片优化器和自定义加载器、remotePatterns/domains
- NextAuth 回调（`/api/auth/callback/*`）、登录提供方
- Edge 专属功能（机器人防护、IP 门控）及其 Node 等价物

## 侦察

**路由发现**

```javascript
// 浏览器控制台 - 列出所有路由
console.log(__BUILD_MANIFEST.sortedPages.join('\n'))

// 检查服务端获取的数据
JSON.parse(document.getElementById('__NEXT_DATA__').textContent).props.pageProps

// 列出公共环境变量
Object.keys(process.env).filter(k => k.startsWith('NEXT_PUBLIC_'))
```

**构建产物**
```
GET /_next/static/<buildId>/_buildManifest.js
GET /_next/static/<buildId>/_ssgManifest.js
GET /_next/static/chunks/pages/
GET /_next/static/chunks/app/
```
Chunk 文件名映射到路由（例如 `admin.js` → `/admin`）。

**Source Maps**

检查 `/_next/static/` 中暴露的 `.map` 文件，可揭示路由结构、Server Action ID 和内部函数。

**客户端 Bundle 挖掘**

在 main-*.js 中搜索：`pathname:`、`href:`、`__next_route__`、`serverActions`、API 端点。使用 Grep 搜索 `API_KEY`、`SECRET`、`TOKEN`、`PASSWORD` 以发现意外泄露的凭证。

**Server Action 发现**

在网络面板中检查带有 `Next-Action` 请求头的 POST 请求。从响应流和 hydration 数据中提取 action ID。

**额外泄露**
- `/sitemap.xml`、`/robots.txt`、`/sitemap-*.xml` 中可能包含意外的管理员/内部/预览路径
- 客户端 bundle/环境变量中可能泄露的秘密路径和预览/管理员标志（许多团队仅通过 UI 隐藏路由）

## 关键漏洞

### 中间件绕过

**已知技术**
- `x-middleware-subrequest` 请求头构造（CVE 级绕过）
- `x-nextjs-data` 探测
- 查找 307 + `x-middleware-rewrite`/`x-nextjs-redirect` 请求头

**路径规范化**
```
/api/users
/api/users/
/api//users
/api/./users
```
中间件和路由处理器的规范化方式可能不同。测试双斜杠、尾部斜杠、点号段。

**参数污染**
```
?id=1&id=2
?filter[]=a&filter[]=b
```
中间件检查第一个值，处理器使用最后一个或数组。

### Server Actions

- 使用替代 content-type 在 UI 流程之外调用 action
- 从客户端状态而非服务端强制执行的授权
- 通过 action 载荷中的对象引用导致 IDOR
- 从 source maps 映射 action ID 以发现隐藏的 action

### RSC 和缓存

**缓存边界失效**
- 用户绑定数据在没有身份键的情况下被缓存（忽略 ETag/Set-Cookie）
- 个性化内容从共享缓存/CDN 提供
- 敏感查询缺少 `no-store`

**Flight 数据泄露**

检查流式 RSC 载荷中 props 序列化的敏感字段。

**ISR 问题**
- stale-while-revalidate 响应包含用户特定或租户相关数据
- 按需重新验证端点 URL 中的弱密钥
- Referer 泄露的令牌或未验证的主机触发 `revalidatePath`/`revalidateTag`
- 请求头走私或方法变体以触发重新验证

### 认证

**NextAuth 陷阱**
- 每个提供方缺少/宽松的 state/nonce/PKCE（登录 CSRF、令牌混淆）
- `callbackUrl` 中的开放重定向或错误范围允许的主机
- JWT audience/issuer 在路由间未强制检查
- 跨服务令牌重用
- 通过强制回调进行会话劫持

**会话边界**
- App Router 和 Pages Router 之间不同的认证实施
- API routes 与 Route Handlers 的授权不一致

### 数据暴露

**__NEXT_DATA__ 过度获取**

服务端获取的数据传递给客户端但未被渲染：
- 仅需要用户名时返回了完整的用户对象
- 内部 ID、令牌、仅管理员可访问的字段
- ORM 全字段选择模式暴露了完整记录
- API 响应未经清理直接转发（元数据、游标、调试信息）

**环境相关的暴露**
- 预发布/开发环境意外比生产环境暴露更多字段
- 跨环境的序列化逻辑不一致

**Props 检查**
```javascript
// 检查 page props 中的敏感数据
JSON.parse(document.getElementById('__NEXT_DATA__').textContent).props
```
查找 `_metadata`、`_internal`、`__typename`（GraphQL）、嵌套的敏感对象。

### 图片优化器 SSRF

**远程模式**
- `next.config.js` 中宽松的 `images.domains`/`remotePatterns`
- 测试：内部主机、IPv4/IPv6 变体、DNS 重新绑定

**自定义加载器**
- 通过重定向链进行协议走私
- 通过影响其他用户的 URL 规范化差异进行缓存投毒

### 运行时差异

**Edge vs Node**
- 依赖 Node 专属模块的防御措施在 Edge 上被跳过
- 请求头信任不同（`x-forwarded-*` 处理）
- 同一路由在不同运行时下的行为可能不同

### 客户端

**XSS 向量**
- `dangerouslySetInnerHTML`
- Markdown 渲染器
- 用户控制的 href/src 属性
- 验证 SSR/CSR/hydration 的 CSP/Trusted Types 覆盖

**Hydration 不匹配**

服务端与客户端渲染差异可能启用基于 gadget 的 XSS。

### 草稿/预览模式

- 启用预览的秘密 URL/cookie
- 客户端 bundle/环境中泄露的预览密钥
- 从子域名或通过开放重定向设置预览 cookie

## 绕过技术

- Content-type 切换：`application/json` ↔ `multipart/form-data` ↔ `application/x-www-form-urlencoded`
- 方法覆盖：`_method`、`X-HTTP-Method-Override`、在接受写入的端点上使用 GET
- 影响中间件与处理器解析差异的大小写/参数别名和查询重复
- CDN/代理处的缓存键混淆（缺乏对认证 cookie/请求头的 Vary 配置）

## 测试方法论

1. **枚举** - 使用 `__BUILD_MANIFEST`、source maps、构建产物、sitemap/robots 来映射所有路由
2. **运行时矩阵** - 在 Edge 和 Node 运行时下测试每个路由
3. **角色矩阵** - 以未认证/用户/管理员身份在 SSR、API routes、Route Handlers、Server Actions 上进行测试
4. **缓存探测** - 验证缓存是否尊重身份标识（剥离 cookie、修改 Vary 请求头、检查 ETag）
5. **中间件验证** - 测试路径变体和请求头操纵以进行绕过
6. **跨路由器** - 比较 App Router 和 Pages Router 路径之间的授权

## 验证要求

- 使用并排请求展示跨用户/租户的访问
- 缓存边界失效的证据（响应差异、ETag 冲突）
- 在 UI 外部使用不足授权调用 Server Action
- 使用显式请求头访问受保护内容的中间件绕过
- 运行时一致性检查（Edge vs Node 执行不一致）
- 已发现的路由需验证为已部署（200/403）而不仅是构建产物（404）
- 泄露的凭证需用最小只读调用测试；过滤占位符
- `__NEXT_DATA__` 暴露：验证跨用户（用户 A 的 props 不应包含用户 B 的 PII），确认暴露字段不在 DOM 中
- 路径规范化绕过：展示差异响应（403 vs 200），重定向不计入
