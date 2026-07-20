---
name: firebase-firestore
description: Firebase/Firestore 安全测试，涵盖安全规则、Cloud Functions 和客户端信任问题
---

# Firebase / Firestore

Firebase 应用的安全测试。聚焦于 Firestore/Realtime Database 规则、Cloud Storage 暴露、信任客户端输入的 callable/onRequest Functions，以及不正确的 ID 令牌验证。

## 攻击面

**数据存储**
- Firestore（文档/集合、规则、REST/SDK）
- Realtime Database（JSON 树、规则）
- Cloud Storage（规则、签名 URL）

**认证**
- Auth ID 令牌、自定义声明、匿名/登录提供方
- App Check 认证（及其局限性）

**服务端**
- Cloud Functions（onCall/onRequest、触发器）
- Admin SDK（绕过规则）

**基础设施**
- Hosting 重写、CDN/缓存、CORS

## 架构

**端点**
- Firestore REST：`https://firestore.googleapis.com/v1/projects/<project>/databases/(default)/documents/<path>`
- Realtime DB：`https://<project>.firebaseio.com/.json`
- Storage REST：`https://storage.googleapis.com/storage/v1/b/<bucket>`

**认证**
- Google 签名的 ID 令牌（iss：`accounts.google.com` 或 `securetoken.google.com/<project>`）
- Audience：`<project>` 或 `<app-id>`，身份在 `sub`/`uid` 中
- 规则引擎：Firestore、Realtime DB 和 Storage 各自独立
- Functions 使用 Admin SDK 时绕过规则

## 高价值目标

- 包含敏感数据的 Firestore 集合（用户、订单、支付）
- Realtime Database 根节点和高级节点
- 包含私有文件的 Cloud Storage 桶
- Cloud Functions（特别是授予角色或发放签名 URL 的触发器）
- 管理员/员工路由和权限授予端点
- 生成签名输出的导出/报告函数

## 侦察

**提取项目配置**

从客户端 bundle：
```javascript
// apiKey、authDomain、projectId、appId、storageBucket、messagingSenderId
firebase.apps[0].options
```

**获取负责人**
- 未认证
- 匿名（如果启用）
- 基础用户 A、用户 B
- 员工/管理员（如果可用）

为每个负责人捕获 ID 令牌。

## 关键漏洞

### Firestore 规则

规则不是过滤器——查询必须包含使规则对所有返回文档都为真的约束。

**常见缺口**
- `allow read: if request.auth != null` — 任何已认证用户读取所有数据
- `allow write: if request.auth != null` — 大规模写入访问
- 缺少每字段验证（允许添加 `isAdmin`/`role`/`tenantId` 字段）
- 使用客户端提供的 `ownerId`/`orgId` 而非 `resource.data.ownerId == request.auth.uid`
- 根集合上的过度宽泛列表规则（存在每文档检查但列表仍泄露）

**安全模式**
```javascript
// 限制写入字段
request.resource.data.keys().hasOnly(['field1', 'field2', 'field3'])

// 强制执行所有权
resource.data.ownerId == request.auth.uid &&
request.resource.data.ownerId == request.auth.uid

// 组织成员检查
exists(/databases/(default)/documents/orgs/$(org)/members/$(request.auth.uid))
```

**测试**
- 比较用户 A/B 在相同查询上的结果；对比计数和 ID
- 跨租户读取：`where orgId == otherOrg`；尝试不带 org 过滤器的查询
- 写入路径：使用外来 `ownerId`/`orgId` 进行 set/patch；尝试翻转特权标志

### Firestore 查询

- 使用 REST 以避免 SDK 客户端约束
- 探测复合索引需求（UI 驱动的查询可能隐藏缺失的规则覆盖）
- 探索可能绕过每集合规则的 `collectionGroup` 查询
- 使用 `startAt`/`endAt`/`in`/`array-contains` 探测规则边界和分页游标

### Realtime Database

- 错误配置的规则经常暴露整个 JSON 树
- 使用和不使用认证探测 `https://<project>.firebaseio.com/.json`
- 确认规则使用 `auth.uid` 和细粒度路径检查
- 避免在高级节点上使用 `.read/.write: true` 或 `auth != null`
- 尝试写入携带权限的节点（角色、组织成员）

### Cloud Storage

**常见问题**
- 敏感桶/路径的公共读取
- 签名 URL 具有长 TTL、无 content-disposition 控制、可跨租户重放
- 列表操作暴露：`/o?prefix=` 枚举对象键

**测试**
- 通过 HTTPS 无需认证 GET gs:// 路径；验证 Content-Type 和 `Content-Disposition: attachment`
- 跨账户和路径生成并重用签名 URL；尝试大小写/URL 编码变体
- 上传 HTML/SVG 并验证 `X-Content-Type-Options: nosniff`；检查脚本执行

### Cloud Functions

`onCall` 自动提供 `context.auth`；`onRequest` 必须显式验证 ID 令牌。Admin SDK 绕过规则——所有所有权/租户检查必须在代码中完成。

**常见缺口**
- 信任请求体中的客户端 `uid`/`orgId` 而非 `context.auth`
- 手动解析令牌时缺少 `aud`/`iss` 验证
- 过度宽泛的 CORS 允许带凭据的跨域请求
- 触发器（onCreate/onWrite）基于客户端控制的文档内容授予角色

**测试**
- 使用不同令牌调用 onCall 和 onRequest 端点；期望相同决策
- 创建构造的文档以触发权限授予函数
- 尝试通过 Functions 对项目/元数据端点进行 SSRF

### 认证和令牌问题

**验证要求**
- Issuer、audience（项目）、签名（Google JWKS）、过期时间
- 可选：使用时的 App Check 绑定

**陷阱**
- 接受任何具有有效签名但错误 audience/项目的 JWT
- 信任请求体中的 `uid`/账户 ID 而非 `context.auth.uid`
- 混合会话 cookie 和 ID 令牌而未等效验证两个路径
- 自定义声明复制到文档中然后被应用代码信任

**测试**
- 跨环境/项目重放令牌；期望严格的 `aud`/`iss` 拒绝
- 使用和不使用 Authorization 调用 Functions；验证相同检查

### App Check

App Check 不能替代授权。

**绕过**
- 直接调用 googleapis 端点的 REST 调用使用 ID 令牌成功，无论 App Check 如何
- 移动端逆向工程：hook 客户端并重用 ID 令牌流而无需认证

**测试**
- 比较使用/不使用 App Check 请求头的 SDK vs REST 行为
- 确认没有仅通过 App Check 提升的授权

### 租户隔离

应用通常实现多租户数据模型（`orgs/<orgId>/...`）。从服务端上下文（成员文档或自定义声明）绑定租户，而非客户端载荷。

**测试**
- 在保持令牌不变的情况下变化 org 请求头/子域名/查询；验证服务端拒绝跨租户访问
- 导出/报告 Functions：确保查询在调用者作用域下执行

## 绕过技术

- Content-type 切换：JSON vs form vs multipart 以在 onRequest 中命中替代代码路径
- 参数/字段污染：重复 JSON 键（大多数解析器中以最后一个为准）；偷偷加入特权字段
- 缓存/CDN：Hosting 重写响应键控未包含 Authorization 或租户请求头
- 竞态窗口：在后台强制执行完成之前写入后即时读取

## 盲枚举

- Firestore：使用错误形状、文档计数、ETag/长度推断存在
- Storage：签名 URL 尝试的长度/时序差异泄露有效性
- Functions：常量时间比较 vs 可变消息揭示授权分支

## 测试方法论

1. **提取配置** - 从客户端 bundle 获取项目配置
2. **获取负责人** - 收集未认证、匿名、用户 A/B、管理员令牌
3. **构建矩阵** - 资源 × 操作 × 负责人，涵盖 Firestore/Realtime/Storage/Functions
4. **SDK vs REST** - 通过两者执行每个操作以检测一致性缺口
5. **种子 ID** - 从列表/查询路径开始收集文档 ID
6. **跨负责人** - 在负责人之间交换文档路径、租户和用户 ID

## 工具

- SDK + REST：httpie/curl + jq 用于 REST；Firebase 模拟器和规则 Playground 用于快速迭代
- 规则分析：脚本探测常见模式（`auth != null`、缺失字段验证）
- Functions：使用变化的 content-type 和缺失/伪造的 Authorization 模糊测试 onRequest
- Storage：枚举前缀；测试签名 URL 生成和重用模式

## 验证要求

- 属主 vs 非属主 Firestore 查询展示未授权访问或元数据泄露
- Cloud Storage 超出预期范围的读/写（公共对象、签名 URL 重用、列表暴露）
- Function 接受伪造/外来身份（错误 `aud`/`iss`）或信任客户端 `uid`/`orgId`
- 使用所用角色/令牌和观察到的差异的最小可复现请求