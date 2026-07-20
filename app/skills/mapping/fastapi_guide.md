---
name: fastapi
description: FastAPI 应用安全测试手册，涵盖 ASGI、依赖注入和 API 漏洞
---

# FastAPI

FastAPI/Starlette 应用的安全测试。聚焦于依赖注入缺陷、中间件缺口以及跨路由器和通道的授权漂移。

## 攻击面

**核心组件**
- ASGI 中间件：CORS、TrustedHost、ProxyHeaders、Session、异常处理器、生命周期事件
- 路由器和子应用：APIRouter 前缀/标签、挂载的应用（StaticFiles、admin）、`include_router`、版本化路径
- 依赖注入：`Depends`、`Security`、`OAuth2PasswordBearer`、`HTTPBearer`、作用域

**数据处理**
- Pydantic 模型：v1/v2、unions/Annotated、自定义验证器、额外字段策略、类型强制
- 文件操作：UploadFile、File、FileResponse、StaticFiles 挂载
- 模板：Jinja2Templates 渲染

**通道**
- HTTP（同步/异步）、WebSocket、SSE/StreamingResponse
- BackgroundTasks 和任务队列

**部署**
- Uvicorn/Gunicorn、反向代理/CDN、TLS 终止、请求头信任

## 高价值目标

- 生产环境中的 `/openapi.json`、`/docs`、`/redoc`（完整攻击面地图、securitySchemes、服务端 URL）
- 认证流程：令牌端点、会话/cookie 桥接、OAuth device/PKCE
- 管理员/员工路由器、功能开关路由、`include_in_schema=False` 的端点
- 文件上传/下载、导入/导出/报告端点、签名 URL 生成器
- WebSocket 端点（通知、管理员通道、命令）
- 后台任务端点（`/jobs/{id}`、`/tasks/{id}/result`）
- 挂载的子应用（管理员 UI、存储浏览器、指标/健康检查）

## 侦察

**OpenAPI 挖掘**
```
GET /openapi.json
GET /docs
GET /redoc
GET /api/openapi.json
GET /internal/openapi.json
```

提取：路径、参数、securitySchemes、作用域、服务端。`include_in_schema=False` 的端点不会出现——基于发现的路径前缀和常见管理员/调试名称进行模糊测试。

**依赖映射**

对每个路由，识别：
- 路由器级别的依赖（应用于所有路由）
- 路由级别的依赖（每个端点）
- 哪些依赖强制执行授权 vs 仅解析输入

## 关键漏洞

### 认证和授权

**依赖注入缺口**
- 路由缺少其他路由上存在的安全依赖
- 使用 `Depends` 而非 `Security`（忽略作用域强制）
- 令牌存在被视为已认证，但缺少签名验证
- `OAuth2PasswordBearer` 仅产生令牌字符串——验证路由不将存在视为已认证

**JWT 误用**
- 未经验证的解码：测试未签名令牌、攻击者签名的令牌
- 算法混淆：如果未固定，HS256/RS256 可交叉使用
- `kid` 请求头注入用于自定义密钥查找路径
- 缺少 issuer/audience 验证、跨服务令牌重用

**会话弱点**
- SessionMiddleware 使用弱 `secret_key`
- 通过可预测签名进行会话固定
- 基于 Cookie 的认证缺少 CSRF 保护

**OAuth/OIDC**
- Device/PKCE 流程：验证严格的 PKCE S256 和 state/nonce 强制

### 访问控制

**通过依赖注入的 IDOR**
- 路径/查询中的对象 ID 未经调用者验证
- 租户请求头被信任但未绑定到已认证用户
- BackgroundTasks 在执行时未重新验证所有权即对 ID 操作
- 带有 IDOR 和跨租户泄露的导出/导入管道

**作用域绕过**
- 最小作用域满足（接受任何有效令牌）
- 路由器 vs 路由作用域强制不一致

### 输入处理

**Pydantic 利用**
- 类型强制：字符串到 int/bool、空字符串到 None、真值边界情况
- 额外字段：`extra = "allow"` 允许注入控制字段（role、ownerId、scope）
- 联合类型和 `Annotated`：构造命中意外验证分支的形状

**Content-Type 切换**
```
application/json ↔ application/x-www-form-urlencoded ↔ multipart/form-data
```
不同的 content type 命中不同的验证器或代码路径（解析器差异）。

**参数操纵**
- 请求头/cookie 名称的大小写变体
- 利用 DI 优先级的重复参数
- 通过 `X-HTTP-Method-Override` 进行方法覆盖（上游保留，应用不处理）

### CORS 和 CSRF

**CORS 错误配置**
- 过于宽泛的 `allow_origin_regex`
- 无验证的 Origin 反射
- 带宽松来源的凭据请求
- 验证预检与实际请求的差异

**CSRF 暴露**
- FastAPI/Starlette 没有内置 CSRF
- 基于 Cookie 的认证缺少 origin 验证
- 缺少 SameSite 属性

### 代理和主机信任

**请求头欺骗**
- 未设置网络边界的 ProxyHeadersMiddleware：伪造 `X-Forwarded-For/Proto` 以影响认证/IP 门控
- 缺少 TrustedHostMiddleware：密码重置链接中的 Host 请求头毒化、绝对 URL 生成
- 缓存键混淆：缺少对 Authorization/Cookie/Tenant 的 Vary 设置

### 服务端漏洞

**模板注入 (Jinja2)**
```python
{{7*7}}  # 算术确认
{{cycler.__init__.__globals__['os'].popen('id').read()}}  # RCE
```
检查 autoescape 设置和自定义过滤器/全局变量。

**SSRF**
- 用户提供的 URL 在导入、预览、Webhooks 验证中
- 测试：loopback、RFC1918、IPv6、重定向、DNS 重新绑定、请求头控制
- 库行为（httpx/requests）：重定向策略、请求头转发、协议支持
- 协议走私：`file://`、`ftp://`、自定义客户端下的类 gopher 垫片

**文件上传**
- `UploadFile.filename` 中的路径遍历及控制字符
- 缺少存储根目录强制、符号链接跟随
- 变化文件名编码、点号段、类似 NUL 的字节
- 验证存储路径和提供服务的 URL

### WebSocket 安全

- 缺少每连接认证
- 未验证 origin 的跨域 WebSocket
- 主题/频道 IDOR（订阅其他用户的频道）
- 仅在握手时进行授权，而非每条消息

### 挂载的应用

位于 `/admin`、`/static`、`/metrics` 的子应用可能绕过全局中间件。验证所有挂载点上的授权强制一致性。

### 替代技术栈

- 如果挂载了 GraphQL（Strawberry/Graphene）：验证解析器级别的授权、node/global ID 上的 IDOR
- 如果存在 SQLModel/SQLAlchemy：探测原始查询使用和行级授权缺口

## 绕过技术

- Content-type 切换以遍历替代验证器
- 利用 DI 优先级的参数重复和大小写变体
- 通过代理的方法混淆（`X-HTTP-Method-Override`）
- 依赖验证的状态转换周围的竞态窗口（发放令牌然后通过并行请求进行变更）

## 测试方法论

1. **枚举** - 获取 OpenAPI，与 404 模糊测试对比以发现隐藏端点
2. **矩阵测试** - 在每个路由上测试：未认证/用户/管理员 × HTTP/WebSocket × JSON/form/multipart
3. **依赖分析** - 映射哪些依赖强制执行授权 vs 仅解析输入
4. **跨环境** - 比较开发/预发布/生产环境的中间件和文档暴露差异
5. **通道一致性** - 验证等效操作在 HTTP 和 WebSocket 上的相同授权

## 验证要求

- 并排请求展示未授权访问（属主 vs 非属主、跨租户）
- 跨通道证明（相同规则的 HTTP 和 WebSocket）
- 请求头/代理操纵展示改变的结果（Host/XFF/CORS）
- 使用安全/OAST 预言机的最小模板注入、SSRF、令牌滥用载荷
- 记录确切遗漏强制执行的依赖路径（路由器级别、路由级别）