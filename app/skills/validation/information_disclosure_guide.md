---
name: information-disclosure
description: 信息泄露测试，涵盖错误消息、调试端点、元数据泄露和源码暴露
---

# 信息泄露

信息泄露通过暴露代码、配置、标识符和信任边界来加速利用。将每个响应字节、工件和头部视为潜在情报。在所有通道上最小化、标准化和限定泄露范围。

## 攻击面

- 错误和异常页面：堆栈跟踪、文件路径、SQL、框架版本
- 生产环境中可达的调试/开发工具：调试器、分析器、特性标志
- DVCS/构建工件和临时/备份文件：.git、.svn、.hg、.bak、.swp、归档
- 配置和密钥：.env、phpinfo、appsettings.json、Docker/K8s 清单
- API 模式和自省：OpenAPI/Swagger、GraphQL 自省、gRPC 反射
- 客户端包和源码映射：webpack/Vite 映射、嵌入的环境变量、`__NEXT_DATA__`、静态 JSON
- 头部和响应元数据：Server/X-Powered-By、追踪、ETag、Accept-Ranges、Server-Timing
- 存储/导出面：公共存储桶、签名 URL、导出/下载端点
- 可观测性/管理：/metrics、/actuator、/health、追踪 UI（Jaeger、Zipkin）、Kibana、管理 UI
- 目录列表和索引：autoindex、揭示隐藏路由的 sitemap/robots

## 高价值面

### 错误和异常

- SQL/ORM 错误：暴露表/列名、DBMS、查询片段
- 堆栈跟踪：绝对路径、类/方法名、框架版本、开发者邮箱
- 模板引擎探测：`{{7*7}}`、`${7*7}` 识别模板栈
- JSON/XML 解析器：类型不匹配泄露内部模型名

### 调试和环境模式

- 调试页面：Django DEBUG、Laravel Telescope、Rails 错误页面、Flask/Werkzeug 调试器、ASP.NET customErrors Off
- 分析器端点：`/debug/pprof`、`/actuator`、`/_profiler`、自定义 `/debug` API
- JS 或头部中暴露的特性/配置开关

### DVCS 和备份

- DVCS：`/.git/`（HEAD、config、index、objects）、`.svn/entries`、`.hg/store` → 重建源码和密钥
- 备份/临时：`.bak`/`.old`/`~`/`.swp`/`.swo`/`.tmp`/`.orig`、数据库转储、压缩部署包
- 构建工件：包含 `.map`、环境变量打印、内部 URL 的 dist 工件

### 配置和密钥

- 经典：web.config、appsettings.json、settings.py、config.php、phpinfo.php
- 容器/云：Dockerfile、docker-compose.yml、Kubernetes 清单、服务账户令牌
- 凭证和连接字符串；内部主机和端口；JWT 密钥

### API 模式和自省

- OpenAPI/Swagger：`/swagger`、`/api-docs`、`/openapi.json` — 枚举隐藏/特权操作
- GraphQL：自省已启用；字段建议；通过无效字段泄露错误
- gRPC：服务端反射暴露服务/消息

### 客户端包和映射

- 源码映射（`.map`）暴露原始源码、注释和内部逻辑
- 客户端环境泄露：`NEXT_PUBLIC_`/`VITE_`/`REACT_APP_` 变量；嵌入的密钥
- `__NEXT_DATA__` 和预取 JSON 可能包含内部 ID、标志或 PII

### 头部和响应元数据

- 指纹识别：Server、X-Powered-By、X-AspNet-Version
- 追踪：X-Request-Id、traceparent、Server-Timing、调试头部
- 缓存验证通道：ETag/If-None-Match、Last-Modified/If-Modified-Since、Accept-Ranges/Range

### 存储和导出

- 公共对象存储：S3/GCS/Azure blob 具有全局可读 ACL 或可猜测的键
- 签名 URL：长期有效、弱作用域、可跨租户重用
- 导出/报告端点返回外部数据集或未过滤的字段

### 可观测性和管理

- 指标：Prometheus `/metrics` 暴露内部主机名、进程参数
- 健康/配置：`/actuator/health`、`/actuator/env`、Spring Boot info 端点
- 追踪 UI：Jaeger/Zipkin/Kibana/Grafana 无认证暴露

### 跨源信号

- Referrer 泄露：缺少/弱的 referrer 策略导致路径/查询/令牌泄露给第三方
- CORS：过于宽松的 Access-Control-Allow-Origin/Expose-Headers 跨源暴露数据；预检错误形态

### 文件元数据

- EXIF、PDF/Office 属性：作者、路径、软件版本、时间戳、嵌入对象

### 云存储

- S3/GCS/Azure：匿名列表已禁用但对象读取允许；元数据头部泄露所有者/项目标识符
- 预签名 URL：受众未绑定；观察 URL 参数中的键范围和生命周期

## 关键漏洞

### 差异验证通道

- 比较同一资源的拥有者 vs 非拥有者 vs 匿名
- 跟踪：状态、长度、ETag、Last-Modified、Cache-Control
- HEAD vs GET：仅头部的差异可确认存在
- 条件请求：304 vs 200 行为泄露存在/状态

### CDN 和缓存键

- 身份无关缓存：CDN/代理键缺少 Authorization/租户头部
- Vary 错误配置：user-agent/language vary 不包含 auth vary 导致内容泄露
- 206 部分内容 + 过期缓存泄露对象片段

### 跨通道镜像

- REST、GraphQL、WebSocket 和 gRPC 之间的加固不一致
- SSR vs CSR：服务端渲染页面省略字段，而 JSON API 包含这些字段

## 分级标准

- **严重**：凭据/密钥；签名 URL 密钥；配置转储；不受限制的管理/可观测性面板
- **高**：具有可达 CVE 的版本；跨租户数据；提供跨用户内容的缓存
- **中**：支持 LFI/SSRF 跳转的内部路径/主机；暴露隐藏端点的源码映射
- **低**：通用头部、营销版本、无利用路径的预期文档

## 利用链

### 凭据提取
- 暴露密钥（数据库、SMTP、JWT、云）的 DVCS/配置转储
- 密钥 → 云控制平面访问

### 版本到 CVE
1. 从头部/错误/包推导精确的组件版本
2. 映射到已知 CVE 并确认可达性
3. 针对暴露的组件执行最小利用证明

### 路径泄露到 LFI
1. 来自堆栈跟踪/模板的路径暴露文件系统布局
2. 使用 LFI/遍历获取配置/密钥

### 模式到认证绕过
1. 模式暴露隐藏的字段/端点
2. 使用这些字段尝试请求；确认缺少授权

## 测试方法

1. **构建通道映射** - Web、API、GraphQL、WebSocket、gRPC、移动、后台任务、导出、CDN
2. **建立差异测试框架** - 比较拥有者 vs 非拥有者 vs 匿名；按状态/响应体长度/ETag/头部标准化
3. **触发受控失败** - 畸形类型、边界值、缺失参数、替代内容类型
4. **枚举工件** - DVCS 文件夹、备份、配置端点、源码映射、客户端包、API 文档
5. **关联到影响** - 版本→CVE、路径→LFI/RCE、密钥→云访问、模式→认证绕过

## 验证

1. 提供原始证据（头部/响应体/工件）并解释泄露的确切数据
2. 确定意图：交叉检查文档/UX；按分级标准分类
3. 尝试最小、可逆的利用或呈现具体的逐步链
4. 展示可复现性和最小请求集
5. 界定范围（用户、租户、环境）和数据敏感性分类

## 误报

- 有意的公开文档或无利用路径的非敏感元数据
- 无可操作细节的通用错误
- 不改变差异验证通道的已编辑字段
- 无暴露脆弱面且无链的版本横幅
- 不跨越身份/租户边界的仅拥有者可见细节

## 影响

- 通过精确版本和路径加速 RCE/LFI/SSRF 的利用
- 凭据/密钥暴露导致持久的外部控制
- 通过导出、缓存或作用域错误的签名 URL 导致跨租户数据泄露
- 隐私/监管违规和商业情报泄露

## 专业建议

1. 从工件开始（DVCS、备份、映射）再使用载荷；工件带来最快的发现
2. 标准化响应并通过摘要进行差异分析，以减少角色比较时的噪声
3. 寻找源码映射和客户端数据 JSON；它们通常携带内部 ID 和标志
4. 探测缓存/CDN 的身份无关键；验证 Vary 包含 Authorization/租户
5. 在 GraphQL/gRPC 中将自省和反射视为配置发现
6. 最后挖掘可观测性端点；它们噪声大但在配置错误的环境中收益高
7. 快速链式利用到具体风险并停止——证据应最小化和可逆

## 总结

信息泄露是一种放大器。将泄露转化为精确、最小的利用或清晰的架构风险。
