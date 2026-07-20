---
name: graphql
description: GraphQL 安全测试，涵盖内省、解析器注入、批处理攻击和授权绕过
---

# GraphQL

GraphQL API 的安全测试。聚焦于解析器级别的授权、字段/边界的访问控制、批处理滥用和联邦信任边界。

## 攻击面

**操作类型**
- 查询、变更、订阅
- 持久化查询 / 自动持久化查询 (APQ)

**传输层**
- HTTP POST/GET，使用 `application/json` 或 `application/graphql`
- WebSocket：graphql-ws、graphql-transport-ws 协议
- 用于文件上传的 Multipart

**Schema 特性**
- 内省 (`__schema`、`__type`)
- 指令：`@defer`、`@stream`、自定义认证指令 (@auth、@private)
- 自定义标量：Upload、JSON、DateTime
- Relay：全局 node ID、连接/游标、接口/联合类型

**架构**
- 联邦 (Apollo、GraphQL Mesh)：`_service`、`_entities`
- 网关 vs 子图授权边界

## 侦察

**端点发现**
```
POST /graphql         {"query":"{__typename}"}
POST /api/graphql     {"query":"{__typename}"}
POST /v1/graphql      {"query":"{__typename}"}
POST /gql             {"query":"{__typename}"}
GET  /graphql?query={__typename}
```

检查启用了凭据的 GraphiQL/Playground 暴露情况（跨域带 cookie 可通过 postMessage 桥泄露数据）。

**Schema 获取**

如果内省已启用：
```graphql
{__schema{types{name fields{name args{name}}}}}
```

如果已禁用，通过以下方式推断 schema：
- 在候选字段上探测 `__typename`
- 字段建议错误（提交近似名称以获取建议）
- "Expected one of" 错误揭示枚举值
- 类型强制错误暴露字段结构
- 错误分类："未知字段" vs "未授权字段"的不同错误码揭示字段存在

**Schema 映射**

映射：根操作、对象类型、接口/联合类型、指令、自定义标量。识别敏感字段：email、令牌、角色、账单、API 密钥、管理员标志、文件 URL。注意级联路径，子解析器可能因父假设而跳过授权。

## 关键漏洞

### 授权绕过

**字段级 IDOR**

使用别名在单个请求中比较属主对象和外来对象：
```graphql
query {
  own: order(id:"OWNED_ID") { id total owner { email } }
  foreign: order(id:"FOREIGN_ID") { id total owner { email } }
}
```

**边/子解析器缺口**

父解析器检查授权，子解析器假设已通过验证：
```graphql
query {
  user(id:"FOREIGN") {
    id
    privateData { secrets }  # 子解析器可能跳过授权检查
  }
}
```

**Relay Node 解析**

解码 base64 全局 ID，交换类型/ID 对：
```graphql
query {
  node(id:"VXNlcjoxMjM=") { ... on User { email } }
}
```
确保在解析器内部对每种类型强制执行授权。验证连接过滤器（属主/租户）在分页前已应用；游标篡改不应跨越所有权边界。

**变更绕过**
- 探测变更中的部分更新绕过验证（JSON Merge Patch 语义）
- 测试接受传递给下游逻辑的额外字段的变更

### 批处理和别名滥用

**通过别名进行枚举**
```graphql
query {
  u1:user(id:"1"){email}
  u2:user(id:"2"){email}
  u3:user(id:"3"){email}
}
```
绕过单请求速率限制；暴露每字段 vs 每请求的授权不一致。

**数组批处理**

如果支持（非标准），提交多个操作以实现部分失败并绕过限制。

### 输入操纵

**类型混淆**
```
{id: 123}      vs {id: "123"}
{id: [123]}    vs {id: null}
{id: 0}        vs {id: -1}
```

**重复键**
```json
{"id": 1, "id": 2}
```
解析器优先级各异；可能绕过验证。同时测试默认参数值。

**额外字段**

在输入对象中发送意外的键；后端可能将它们传递给解析器或下游逻辑。

### 游标操纵

解码游标（通常为 base64）以：
- 操纵偏移量/ID
- 跳过过滤器
- 跨越所有权边界

### 指令滥用

**@defer/@stream**
```graphql
query {
  me { id }
  ... @defer { adminPanel { secrets } }
}
```
可能在增量交付中返回受限数据。确认服务端支持增量交付。

**自定义指令**

@auth、@private 及类似指令通常标注意图但不强制执行——验证每个解析器路径中的实际检查。

### 复杂度攻击

**片段炸弹**
```graphql
fragment x on User { friends { ...x } }
query { me { ...x } }
```
测试深度/复杂度限制、查询成本分析器、超时。

**宽选择集**

滥用选择集和片段以强制过度获取敏感子字段。

### 联邦利用

**SDL 暴露**
```graphql
query { _service { sdl } }
```

**实体实例化**
```graphql
query {
  _entities(representations:[
    {__typename:"User", id:"TARGET_ID"}
  ]) { ... on User { email roles } }
}
```
网关可能强制执行授权；子图解析器可能不会。通过不一致的所有权检查查找跨子图 IDOR。

### 订阅安全

- 仅在握手时进行授权，而非每条消息
- 通过过滤器参数订阅其他用户的频道
- 跨租户事件泄露
- 滥用订阅解析器中的过滤器参数引用外来 ID

### 持久化查询滥用

- 从客户端 bundle 泄露的 APQ 哈希
- 使用攻击者变量重放特权操作
- 对常见操作进行哈希暴力破解
- 验证哈希→操作映射是否强制原则和操作白名单

### CORS 和 CSRF

- 使用 Cookie 认证的 GET 查询通过查询参数在变更上启用 CSRF
- 带凭据的 GraphiQL/Playground 跨域泄露数据
- 缺少 SameSite 和 origin 验证

### 文件上传

GraphQL multipart 规范：
- 多个 Upload 标量
- 文件名/路径遍历技巧
- 意外的 content-type、超大 chunk
- 返回 URL 的服务端所有权/范围控制

## WAF 绕过

**查询重塑**
- 注释和块字符串 (`"""..."""`)
- Unicode 转义
- 别名/片段间接引用
- JSON 变量 vs 内联参数
- GET vs POST vs `application/graphql`

**片段拆分**

将字段分散到不同片段和内联展开中以避免简单签名检测：
```graphql
fragment a on User { email }
fragment b on User { password }
query { me { ...a ...b } }
```

## 绕过技术

**传输层切换**
```
Content-Type: application/json
Content-Type: application/graphql
Content-Type: multipart/form-data
GET 带查询参数
```

**时序和速率限制**
- HTTP/2 多路复用和连接复用以扩大时序窗口
- 批处理以绕过速率限制

**命名技巧**
- 大小写/下划线变体
- Unicode 同形异义字（依赖于服务端）
- 别名掩盖敏感字段名称

**缓存混淆**
- CDN 缓存未设置 Vary on Authorization
- 影响缓存键的变量操纵
- 泄露部分响应的重定向和 304/206 行为

## 测试方法论

1. **指纹识别** - 识别端点、传输层、技术栈（Apollo、Hasura 等）、GraphiQL 暴露
2. **Schema 映射** - 通过内省或推断构建完整类型图
3. **主体矩阵** - 为未认证、用户、高级用户、管理员角色收集令牌，每个主体至少有一个有效的对象 ID
4. **字段扫描** - 在同一个请求中通过别名测试每个解析器，使用属主 ID 和外来 ID
5. **传输层一致性** - 验证 HTTP、WebSocket、持久化查询上的相同授权
6. **联邦探测** - 测试 `_service` 和 `_entities` 的子图授权缺口
7. **边界情况** - 游标、@defer/@stream、订阅、文件上传

## 验证要求

- 成对请求（属主 vs 非属主）展示未授权访问
- 解析器级别绕过：父检查存在，子字段暴露数据
- 传输层一致性证明：同一操作的 HTTP 和 WebSocket
- 联邦绕过：`_entities` 在没有子图授权的情况下访问数据
- 使用精确选择集和变量形状的最小载荷
- 记录确切遗漏强制执行的解析器路径