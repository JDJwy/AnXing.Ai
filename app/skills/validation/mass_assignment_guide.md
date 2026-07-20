---
name: mass-assignment
description: 批量赋值测试，用于检测通过 API 参数的未授权字段绑定和权限提升
---

# 批量赋值

批量赋值将客户端提供的字段直接绑定到模型/DTO 中，而没有字段级白名单。这通常导致现代 API 和 GraphQL 中的权限提升、所有权变更和未授权状态转换。

## 攻击面

- REST/JSON、GraphQL 输入、表单编码和 multipart 请求体
- 控制器/解析器中的模型绑定；ORM create/update 辅助方法
- 可写入的嵌套关系、稀疏/补丁更新、批量端点

## 侦察

### 表面映射

- 自动绑定的控制器（例如 request.json → model）
- 镜像模型的 GraphQL 输入类型；通过 API 暴露的管理/员工工具
- OpenAPI/GraphQL 模式：发现隐藏字段或枚举
- 客户端包和移动应用：检查表单和变更载荷中的字段名

### 参数策略

- 平铺字段：`isAdmin`、`role`、`roles[]`、`permissions[]`、`status`、`plan`、`tier`、`premium`、`verified`、`emailVerified`
- 所有权/租户：`userId`、`ownerId`、`accountId`、`organizationId`、`tenantId`、`workspaceId`
- 限制/配额：`usageLimit`、`seatCount`、`maxProjects`、`creditBalance`
- 特性标志/开关：`features`、`flags`、`betaAccess`、`allowImpersonation`
- 计费：`price`、`amount`、`currency`、`prorate`、`nextInvoice`、`trialEnd`

### 形态变体

- 替代形态：数组 vs 标量；嵌套 JSON；意外键下的对象
- 点/括号路径：`profile.role`、`profile[role]`、`settings[roles][]`
- 重复键和优先级：`{"role":"user","role":"admin"}`
- 稀疏/补丁格式：JSON Patch/JSON Merge Patch；尝试添加禁止路径

### 编码和通道

- 内容类型：`application/json`、`application/x-www-form-urlencoded`、`multipart/form-data`、`text/plain`
- GraphQL：向输入对象添加可疑字段；过度获取响应以检测变更
- 批量/bulk：对象数组；验证逐项白名单未被跳过

## 关键漏洞

### 权限提升

- 在注册/资料更新时设置 role/isAdmin/permissions
- 在暴露的地方切换管理员/员工标志

### 所有权接管

- 更改 ownerId/accountId/tenantId 以夺取资源
- 跨用户/租户移动对象

### 功能开关绕过

- 通过 flags/features 字段启用高级/beta/特性标志
- 提高 limits/seatCount/quotas

### 计费和权益

- 修改 plan/price/prorate/trialEnd 或 creditBalance
- 绕过服务端重新计算

### 嵌套和关系写入

- 可写入的嵌套序列化器或 ORM 关系允许创建或链接超出调用者范围的相关对象

## 高级技术

### GraphQL 特定

- 输入类型缺少字段级授权：在变更输入中尝试禁止字段
- 结合别名/批处理比较效果
- 使用片段在变更后立即过度获取已更改字段

### ORM 框架边界

- **Rails**：strong parameters 错误配置或通过 `accepts_nested_attributes_for` 进行深度嵌套
- **Laravel**：$fillable/$guarded 误用；`guarded=[]` 打开所有字段；casts 修改隐藏字段
- **Django REST Framework**：可写入嵌套序列化器、read_only/extra_kwargs 缺口、部分更新
- **Mongoose/Prisma**：模式路径未过滤；`select:false` 不阻止写入；upsert 默认值

### 解析器和验证器缺口

- 验证器在绑定后运行且不覆盖额外字段
- 未知字段在响应中静默删除但在底层持久化
- 移动/Web/网关之间的白名单不一致；替代编码绕过验证管道

## 绕过技巧

### 内容类型切换

- 切换 JSON ↔ 表单编码 ↔ multipart ↔ text/plain；某些代码路径仅验证一种

### 键路径变体

- 点/括号/对象重塑以通过不同的绑定器访问嵌套字段

### 批量路径

- 批量操作中跳过逐项检查
- 在大批量中插入单个恶意对象

### 竞态和重排序

- 竞态两个更新：第一个设置禁止字段，第二个标准化
- 最终状态可能保留禁止的变更

## 测试方法

1. **识别端点** - 创建/更新端点和 GraphQL 变更
2. **捕获响应** - 观察返回字段以构建候选列表
3. **构建敏感字段字典** - 每个资源：role、isAdmin、ownerId、status、plan、limits、flags
4. **注入候选字段** - 跨传输和编码随合法更新一起注入
5. **比较状态** - 跨角色的前后差异
6. **测试变体** - 嵌套对象、数组、替代形态、重复键、批量操作

## 验证

1. 展示一个最小请求，其中添加敏感字段会改变非特权调用者的持久化状态
2. 提供前后证据（响应体、后续 GET 或 GraphQL 查询）证明禁止的属性值
3. 在至少两种编码或通道上演示一致性
4. 对于嵌套/批量，展示受保护字段在子对象或数组元素中被写入
5. 量化影响（例如角色翻转、跨租户移动、配额增加）和可复现性

## 误报

- 服务端重新计算派生字段（plan/price/role）忽略客户端输入
- 字段标记为只读并在所有编码中一致执行
- 仅有 UI 侧变更而无持久化效果

## 影响

- 权限提升和管理功能访问
- 跨租户或跨账户资源接管
- 金融/计费操纵和配额滥用
- 通过切换验证或状态标志绕过策略/审批

## 专业建议

1. 为每个资源构建敏感字段字典并系统性地进行模糊测试
2. 始终尝试替代形态和编码；许多验证器是形态/内容类型特定的
3. 对于 GraphQL，在变更后立即对资源进行差异比较；即使变更返回过滤字段，效果通常也可见
4. 检查 SDK/移动应用中的隐藏字段名和嵌套写入示例
5. 优先使用能证明持久化状态变更的最小 PoC；避免仅影响 UI 的效果

## 总结

通过显式映射和逐字段授权消除批量赋值。将每个客户端提供的属性——尤其是嵌套或批量输入——视为不可信，直到对照白名单和调用者范围进行验证。
