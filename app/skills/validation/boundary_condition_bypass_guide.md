---
name: boundary_condition_bypass
description: 边界条件测试，涵盖绕过标准安全控制的边界条件、编码技巧、竞态条件和解析器差异
---

# 边界条件

安全控制通常在边界条件下失效。系统性地测试边界条件可发现标准载荷遗漏的绕过。

## 编码和表示

**URL 编码变体**
- 双重编码：`%2527` → 解码两次为 `'`
- UTF-8 过长编码：`%c0%ae` → `.`（路径遍历）
- Unicode 规范化：`ＳＥＬＥＣＴ` → NFKC 后为 `SELECT`

**大小写和空白**
- 混合大小写：`SeLeCt`、`ScRiPt`
- 空字节：`admin%00@evil.com` 分割邮箱验证
- 换行注入：头部中的 `%0d%0a`
- 制表符 vs 空格：`SELECT/**/1` vs `SELECT 1`

**内容类型混淆**
- 以 `application/x-www-form-urlencoded` 发送 JSON
- 在期望 JSON 的地方发送 XML（XXE 跳转）
- 字符集参数滥用：`charset=utf-7`、`charset=ibm037`

## 边界条件

**整数边界**
- 最大 int32：`2147483647` → `2147483647 + 1` 触发溢出
- 负数 ID：`-1`、`-9999` 可能访问特殊记录
- 零：ID `0` 有时映射到管理员或空记录

**字符串长度**
- 空字符串 `""` vs 缺失参数 vs `null`
- 非常长的输入（≥ 10,000 字符）用于缓冲区溢出 / ReDoS
- 单字符、单空格、Unicode 零宽空格

**数组/对象类型混淆**
- 在期望 `"admin"`（字符串）的地方发送 `["admin"]`
- `{"role": ["admin", "user"]}` vs `{"role": "admin"}`
- JSON 请求体中的 `null` vs 缺失键

## 解析器差异

**路径遍历边界条件**
- `....//`（四个点，两个斜杠）不同操作系统规范化不同
- `..%2f`、`..%5c`、`..%252f`（双重编码斜杠）
- Windows UNC：`\\server\share`
- URL 路径混淆：`/api/../admin`

**Host 头部注入**
- `Host: target.com:80@attacker.com`
- `X-Forwarded-Host: attacker.com`
- 重复 `Host` 头部

**HTTP 方法覆盖**
- `X-HTTP-Method-Override: DELETE`
- POST 请求体中的 `_method=PUT`
- `X-Method-Override: PATCH`

## 边界的竞态条件

- 同时提交两个请求以使用一次性优惠券/令牌
- 使用相同用户名并发创建账户
- 并行密码重置请求以耗尽一次性令牌
- 双重消费：两个同时的提款请求

## 认证边界条件

- 使用包含前导/尾随空白的用户名登录
- 邮箱大小写不敏感：`Admin@example.com` vs `admin@example.com`
- 用户名中的 Unicode 同形字：`аdmin`（西里尔字母 а）vs `admin`
- 密码更改后过期的会话令牌仍被接受
- 邮箱地址更改后密码重置令牌仍有效

## API 版本控制

- `/api/v1/` 有安全控制；`/api/v2/` 或 `/api/`（无版本）可能没有
- 旧版本保持可访问且无认证
- 移动应用端点（`/mobile/api/`）验证宽松

## 严重程度评估

边界条件取决于上下文。根据以下评估每个发现：
- 绕过了什么安全控制
- 绕过启用了什么影响（认证绕过 = 严重，输入验证绕过 = 变化）

## 测试技巧

- 使用 Burp Intruder 配合编码和边界载荷进行模糊测试
- 比较响应以发现细微差异（时序、长度、状态码）
- 在已认证和未认证状态下测试每个输入字段
- 在更改内容类型、HTTP 方法和参数名后重复测试
