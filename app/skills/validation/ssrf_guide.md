---
name: ssrf
description: 针对云元数据访问、内部服务发现和协议走私的SSRF测试
---

# SSRF

服务端请求伪造使服务端能够到达攻击者无法直接访问的网络和服务。重点关注云元数据端点、服务网格、Kubernetes和协议滥用，将一次简单的请求转化为凭证获取、横向移动，有时甚至实现远程代码执行。

## 攻击面

**范围**
- 出站HTTP/HTTPS请求器（代理、预览器、导入器、Webhook测试器）
- 通过URL处理器实现的非HTTP协议（gopher、dict、file、ftp、smb封装）
- 通过网关和Sidecar代理（envoy/nginx）的服务间跳转
- 云和平台元数据端点、实例服务及控制面

**直接URL参数**
- `url=`、`link=`、`fetch=`、`src=`、`webhook=`、`avatar=`、`image=`

**间接来源**
- Open Graph/链接预览、PDF/图片渲染器
- 服务端分析（Referer追踪）、导入/导出任务
- Webhook/回调验证器

**协议转换服务**
- 通过wkhtmltopdf/Chrome无头模式生成PDF、图片处理管道
- 文档解析器、SSO验证器、归档文件解压器

**不易察觉的来源**
- 通过URL获取数据的GraphQL解析器
- 后台爬虫、仓库/包管理器（git、npm、pip）
- 日历（ICS）获取器

## 高价值目标

### AWS

- IMDSv1：`http://169.254.169.254/latest/meta-data/` → `/iam/security-credentials/{role}`、`/user-data`
- IMDSv2：需通过PUT请求`/latest/api/token`并携带请求头`X-aws-ec2-metadata-token-ttl-seconds`获取令牌，然后在后续GET请求中携带`X-aws-ec2-metadata-token`
- 如果目标无法设置请求头或方法，寻找能够代为执行的中间组件
- ECS/EKS任务凭证：`http://169.254.170.2$AWS_CONTAINER_CREDENTIALS_RELATIVE_URI`

### GCP

- 端点：`http://metadata.google.internal/computeMetadata/v1/`
- 必需请求头：`Metadata-Flavor: Google`
- 目标：`/instance/service-accounts/default/token`

### Azure

- 端点：`http://169.254.169.254/metadata/instance?api-version=2021-02-01`
- 必需请求头：`Metadata: true`
- MSI OAuth：`/metadata/identity/oauth2/token`

### Kubernetes

- Kubelet：10250（需认证）和10255（已弃用的只读端口）
- 探测`/pods`、`/metrics`、exec/attach端点
- API服务器：`https://kubernetes.default.svc/`
- 授权通常需要服务账户令牌；能传播请求头/cookie的SSRF可复用它们
- 服务发现：尝试集群DNS名称（`svc.cluster.local`）及默认服务（kube-dns、metrics-server）

### 内部服务

- Docker API：`http://localhost:2375/v1.24/containers/json`（无TLS版本通常仅限内部访问）
- Redis/Memcached：`dict://localhost:11211/stat`、通过gopher对6379端口Redis发起攻击
- Elasticsearch/OpenSearch：`http://localhost:9200/_cat/indices`
- 消息代理/管理界面：RabbitMQ、Kafka REST、Celery/Flower、Jenkins crumb API
- FastCGI/PHP-FPM：`gopher://localhost:9000/`（当应用路由至FPM时，可构造记录实现文件写入/命令执行）

## 关键漏洞

### 协议利用

**Gopher**
- 支持原始文本协议通信（Redis/SMTP/IMAP/HTTP/FCGI）
- 用于构造多行攻击载荷、通过Redis调度Cron任务或构建FastCGI请求

**文件与封装器**
- 当库允许文件处理器时：`file:///etc/passwd`、`file:///proc/self/environ`
- `jar:`、`netdoc:`、`smb://`及语言特定封装器（启用时使用`php://`、`expect://`）

### 地址变体

- 回环地址：`127.0.0.1`、`127.1`、`2130706433`、`0x7f000001`、`::1`、`[::ffff:127.0.0.1]`
- RFC1918/链路本地地址：10/8、172.16/12、192.168/16、169.254/16
- 测试IPv6映射及混合表示法形式

### URL混淆

- 用户信息和片段：`http://internal@attacker/` 或 `http://attacker#@internal/`
- 服务端可能内部补全的无协议/相对形式：`//169.254.169.254/`
- 尾随点号和大小写混合：`internal.` vs `INTERNAL`、Unicode点号形似字符

### 重定向滥用

- 白名单仅在重定向前生效：从攻击者302重定向至内部主机
- 测试多跳跳转和协议切换（通过自定义客户端实现http→file/gopher）

### 请求头与方法控制

- 某些目标会反射或允许在请求行/请求头中进行CRLF注入
- 如果可控制任意请求头/方法，则IMDSv2、GCP和Azure可被访问

## 绕过技术

**地址编码**
- IP地址的十进制、十六进制、八进制表示
- IPv6变体、IPv4映射IPv6、混合表示法

**DNS重绑定**
- 第一次解析返回允许的IP，第二次返回内部目标
- 使用攻击者控制下TTL较短的DNS记录

**URL解析器差异**
- 白名单检查器与实际请求器之间的解析差异
- 利用scheme、主机、端口、路径处理中的不一致性

**重定向链**
- 初始URL通过白名单检查，重定向目标指向内部主机
- 通过重定向实现协议降级/升级

## 盲SSRF

- 使用OAST（DNS/HTTP）确认出站流量
- 通过响应时间、响应大小、TLS错误和ETag差异推断内部可达性
- 通过二分法超时探测构建端口映射图（较短的连接/读取超时能产生更清晰的差异）

## 链式攻击

- SSRF → 元数据凭证 → 云API访问（列举存储桶、读取密钥）
- SSRF → Redis/FCGI/Docker → 文件写入/命令执行 → Shell
- SSRF → Kubelet/API → Pod列表/日志 → 令牌/密钥发现 → 横向移动

## 测试方法论

1. **识别攻击面** — 每个受用户影响的URL/主机/路径，涵盖Web/移动端/API及后台任务
2. **建立验证通道** — 首先使用静默的OAST DNS/HTTP回调
3. **内部寻址** — 转向回环地址、RFC1918、链路本地、IPv6、主机名
4. **协议变体** — 测试支持的gopher、file、dict协议
5. **解析器差异** — 跨框架、CDN和语言库进行测试
6. **重定向行为** — 单跳、多跳、协议切换
7. **请求头/方法控制** — 是否能影响请求头或HTTP方法？
8. **高价值目标** — 元数据、Kubelet、Redis、FastCGI、Docker、Vault、内部管理面板

## 验证

1. 证明发生了服务端发起的出站请求（OAST交互或仅内部可见的响应差异）
2. 展示从存在漏洞的服务访问非公开资源（元数据、内部管理界面、服务端口）的能力
3. 在可行的情况下，展示影响最小的凭证访问（短生命周期令牌）或无害的内部数据读取
4. 确认可复现性，并记录控制scheme/主机/请求头/方法及重定向行为的请求参数

## 误报

- 仅客户端请求（无服务端请求）
- 具有DNS固定且不跟随重定向的严格白名单
- SSRF模拟器/模拟器返回预设响应而无实际出站流量
- 所有目标和协议均返回一致的错误，确认出站流量被阻断

## 影响

- 云凭证泄露及随后的控制面/API访问
- 访问未公开暴露的内部管理面板和数据存储
- 横向移动至Kubernetes、服务网格和CI/CD系统
- 通过协议滥用（FCGI、Redis）、Docker守护进程访问或可脚本化的管理接口实现RCE

## 专家技巧

1. 优先使用OAST回调；然后迭代尝试内部寻址和协议
2. 测试IPv6和混合表示法地址；过滤器往往忽略它们
3. 观察各库/客户端差异（curl、Java HttpClient、Node、Go）；行为在不同服务和任务间可能不同
4. 重定向是杠杆：同时控制初始白名单主机和下一跳目标
5. 元数据端点需要特定请求头/方法；验证目标是否可设置它们，或是否有中间组件自动添加
6. 使用小型载荷和紧凑的超时时间，以最小噪音进行端口映射
7. 当响应被屏蔽时，通过比较长度/ETag/状态码和TLS错误类别推断可达性
8. 快速链式攻击以获得持久影响（短生命周期令牌、无害内部读取），然后停止

## 总结

任何代表用户获取远程内容的功能，都是通往内部网络和控制面的潜在隧道。明确绑定scheme/主机/端口/请求头，否则攻击者将利用它们进行路由穿透。