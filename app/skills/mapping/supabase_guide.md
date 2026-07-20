---
name: supabase
description: Supabase 安全测试，涵盖行级安全策略、PostgREST、Edge Functions 和服务密钥暴露
---

# Supabase

Supabase 应用的安全测试。聚焦于错误范围的行级安全策略 (RLS)、不安全的 RPC、泄露的 `service_role` 密钥、宽松的 Storage 策略，以及信任请求头但未绑定到 issuer/audience/tenant 的 Edge Functions。

## 攻击面

**数据访问**
- PostgREST：表 CRUD、过滤器、嵌入、RPC（远程函数）
- GraphQL：通过 pg_graphql 基于 Postgres Schema，与 RLS 交互
- Realtime：复制订阅、广播/在线状态通道

**存储**
- 桶、对象、签名 URL、公共/私有策略

**认证**
- Auth (GoTrue)：JWT、cookie/会话、魔法链接、OAuth 流程

**服务端**
- Edge Functions (Deno)：使用密钥调用 Supabase 的服务端代码

## 架构

**端点**
- REST：`https://<ref>.supabase.co/rest/v1/<table>`
- RPC：`https://<ref>.supabase.co/rest/v1/rpc/<fn>`
- Storage：`https://<ref>.supabase.co/storage/v1`
- GraphQL：`https://<ref>.supabase.co/graphql/v1`
- Realtime：`wss://<ref>.supabase.co/realtime/v1`
- Auth：`https://<ref>.supabase.co/auth/v1`
- Functions：`https://<ref>.functions.supabase.co/`

**请求头**
- `apikey: <anon-or-service>` — 标识项目
- `Authorization: Bearer <JWT>` — 绑定用户上下文

## 高价值目标

- 暴露 `service_role` 密钥的客户端 bundle 或环境泄漏
- 绕过 RLS 的 RPC 函数（SECURITY DEFINER、search_path 注入、无 RLS）
- 签名 URL 生成器或 Storage 操作缺少权限边界检查
- Realtime 频道订阅者未与请求者身份绑定
- 管理/员工路由和权限授予端点

## 侦察

**获取项目配置**

从客户端 bundle：
```javascript
// supabaseUrl, anonKey 等
```
分离 anon key 和 service_role key。

**OpenAPI 拉取**
```
GET /rest/v1/?apikey=<anon>
```
提取表、视图、RPC 函数。RPC 函数仅在 `pg_catalog` 和 `information_schema` 中定义后才会出现在 OpenAPI 中——遍历 `/rest/v1/rpc/<name>` 以探测常见审计名称。

**获取负责人**
- 未认证、匿名（如果启用）、基础用户 A、用户 B、员工/管理员。每种捕获 id_token。

## 关键漏洞

### RLS 绕过

**常见缺口**
- 读取时未验证行所有权（`auth.uid() = owner_id`）
- 写入时允许任意字段（缺失字段验证）
- 操作验证（`request.method` 检查）——同样验证通过 API 路径的非标准方法
- 未特别创建策略的表、视图和 RPC 函数——默认拒绝被绕过
- `to_jsonb` 或其他序列化函数缺少字段级授权
- PostgREST 在根表中强制执行 RLS，但通过可写视图或 RPC 返回的数据可能跳过 RLS

**安全模式**
```sql
CREATE POLICY "owner_access" ON users
  FOR ALL USING (auth.uid() = id)
  WITH CHECK (auth.uid() = id);

-- 字段限制
GRANT SELECT (id, name, email) ON users TO authenticated;
REVOKE SELECT (password_hash, role, tenant_id) ON users FROM authenticated;
```

**测试**
- A 与 B 用户通过随机 ID 在表上的 CRUD 操作
- 可选过滤器：发送查询而不带 `owner_id=` 或 `org_id=` 过滤器
- PATCH 带有额外字段（`role=admin`、`org_id=<otherOrg>`、`balance=99999`）
- 跨 RPC：作为用户 A 调用 RPC 函数，传入用户 B 的上下文参数

### RPC（远程函数）

- 作为已认证用户调用：`POST /rest/v1/rpc/<fn>` 使用 anon key + JWT
- `SECURITY DEFINER` 函数：默认以函数所有者的权限运行——如果所有者为 postgres 或 service_role 用户则很危险
- search_path 注入：验证函数的路径设置不包含用户可控的模式
- 无 RLS 的原始查询：使用 `perform` 和 `execute` 调用的 `plpgsql` 函数

**测试**
- 无需请求体的 RPC 调用（函数可能仅使用变量或会话上下文）
- 通过直接 POST 调用 RPC 函数，传入系统命令、文件路径、模式名称作为参数
- 检测 RPC 上下文切换：作为用户 A 调用，验证操作作为用户 A 执行，而非高权限角色

### Storage 绕过

**公共桶暴露**
- 检查桶的公共访问策略：`allow read: if true`
- 测试未认证访问私有文件
- 滥用 `authenticated` 角色以非预期方式读取：任何拥有项目 JWT 的用户都被视为“authenticated”

**签名 URL**
- 如果没有路径限制，一个桶的签名 URL 会被重复用于同桶中的其他对象
- 不同的桶有不同的签名 URL 作用域——测试跨桶使用
- 签名 URL 的 TTL（过期时间）管理：查证不合理的长时间窗口
- 签名 URL 生成器：通过滥用路径遍历或特殊字符创建危害性的签名位置

### 密钥暴露

**anon key vs service_role key**

`anon` key 是公开的并随客户端 bundle 一起提供。`service_role` key（如果泄露）绕过所有 RLS 并授予管理员级访问权限。

**常见泄漏源**
- 客户端 bundle 中的环境变量（`.env` 意外包含在构建中）
- GitHub/CI 日志、错误消息、调试输出
- Edge Functions 响应在错误路径中暴露密钥
- 源代码中的种子/迁移 SQL

**测试**
- 搜索所有客户端 assets 中的 `service_role`、`service_role_key`、`serviceKey`
- 检查 Edge Functions 的响应中是否有密钥泄漏（错误、日志、调试模式）
- 扫描 git 历史和 CI artifacts

### Edge Functions (Deno)

**授权缺口**
- `onRequest` 函数手动选择性地解析 JWT 而非强制检查
- 基于 `Authorization` 头存在的信任而非验证签名
- 接受 issuer/audience/过期时间未强制执行的令牌
- 请求头绑定：客户端可设置 `X-User-Id` 或 `X-Tenant-Id` 以冒充他人

**服务端危险操作**
- 使用 `service_role` key 写入数据库：权限为 admin 级
- 导出功能：作为管理员生成 CSV/zip，然后在生成 URL 检查中缺少授权
- 触发函数执行基于客户端提供的数据（Webhooks、重定向、URL 生成）

**测试**
- 调用函数时使用和未使用 Authorization 头——比较行为差异
- 伪造 issuer/audience 值来模拟跨项目令牌使用
- 在调用中设置自定义请求头（`X-User-Id`、`X-Tenant`）并观察行为受影响情况
- SSRF 探测：传入 URL 并观察函数是否向其发出请求

### Realtime 频道

**订阅边界**
- 频道名称可枚举（`realtime:users:admin`、`realtime:org-updates:org-123`）
- 匿名或低权限用户订阅管理或跨租户频道
- 缺少频道访问控制：任何拥有有效 JWT 的用户都可以连接到任何频道

**通道滥用**
- 发送给订阅者的数据可能包含超越 UI 过滤器的敏感字段

**测试**
- 修改尝试的频道名称试验跨用户/跨团队频道连接
- 观察数据推送到已验证用户与未授权用户
- 验证私有信息不会传递给订阅者

## 绕过技术

- Content-type 切换：JSON vs form vs multipart 在 RPC 调用中触发不同的解析路径
- 参数/字段污染：重复 JSON 键（大多数解析器中以最后一个为准）；偷偷加入 `service_role` 或特权字段
- 请求头操纵：`Prefer: return=headers-only` 以获得列级输出
- 竞态窗口：在后台强制执行之前写入后即时读取
- PostgREST 参数操纵：`select=`、`order=`、`limit=`、`on_conflict=` 以提取更多数据或触发非预期行为

## 测试方法论

1. **提取配置** - 从客户端 bundle 获取项目配置
2. **获取负责人** - 收集未认证、用户 A/B、管理员令牌
3. **构建矩阵** - 资源 × 操作 × 负责人，涵盖 Rest/RPC/Storage/Realtime/Functions
4. **枚举 Schema** - 从 OpenAPI 文档提取所有表、视图和函数
5. **跨负责人** - 用户之间的文档 ID、URL、参数、租户交换验证

## 验证要求

- 属主与非属主之间的针对特定资源的直接请求，显示无条件访问
- RLS 绕过证据：针对特定表/函数的真实访问过滤、比较结果差异
- Storage 对象超出计划作用域访问（公共读取、签名 URL 重用、前缀枚举）
- 密钥暴露：提取的 `service_role` 密钥，证明绕过 RLS 的 admin 级访问
- 最小可复现载荷及使用的角色/令牌和具体端点