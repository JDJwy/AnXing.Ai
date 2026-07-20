---
name: subdomain-takeover
description: 子域名接管测试，针对悬空 DNS 记录和未认领的云资源
---

# 子域名接管

子域名接管允许攻击者通过认领悬空 DNS（CNAME/A/ALIAS/NS）或错误绑定的提供商配置所引用的资源，从一个受信任的子域名提供内容。其后果包括在受信任的源上进行钓鱼攻击、Cookie 和 CORS 横向移动、OAuth 重定向滥用以及 CDN 缓存投毒。

## 攻击面

- 指向第三方服务（托管、存储、无服务器、CDN）的悬空 CNAME/A/ALIAS 记录
- 孤立的 NS 委派（子区域使用已放弃/已过期的域名服务器）
- 通过 CNAME 引用的已停用 SaaS 集成（支持、文档、营销、表单）
- 缺少所有权验证的 CDN"备用域名"映射（CloudFront/Fastly/Azure CDN）
- 存储和静态托管端点（S3/Blob/GCS 存储桶、GitHub/GitLab Pages）

## 侦察

### 枚举流程

- 子域名清单：结合证书透明度日志（crt.sh API）、被动 DNS 源、内部资产列表、IaC/Terraform 输出
- 解析器扫描：使用支持 IPv4/IPv6 的解析器；跟踪 NXDOMAIN 与 SERVFAIL 与提供商品牌化的 4xx/5xx 响应
- 记录图谱：构建 CNAME 图谱并折叠链以识别外部端点

### DNS 指标

- CNAME 目标以提供商域名为结尾：`github.io`、`amazonaws.com`、`cloudfront.net`、`azurewebsites.net`、`blob.core.windows.net`、`fastly.net`、`vercel.app`、`netlify.app`、`herokudns.com`、`trafficmanager.net`、`azureedge.net`、`akamaized.net`
- 孤立的 NS：子区域被委派到已过期或不再托管权威服务器的域名上的域名服务器
- 指向已停用域名的第三方邮件提供商的 MX 记录
- TXT/验证痕迹（`asuid`、`_dnsauth`、`_github-pages-challenge`），表明之前存在外部绑定

### HTTP 指纹

特定服务的未认领提示信息（示例）：
- **GitHub Pages**："There isn't a GitHub Pages site here."
- **Fastly**："Fastly error: unknown domain"
- **Heroku**："No such app" 或 "There's nothing here, yet."
- **S3 静态站点**："NoSuchBucket" / "The specified bucket does not exist"
- **CloudFront**：403/400 并显示 "The request could not be satisfied"
- **Azure 应用服务**：azurewebsites.net 的默认 404 页面，除非自定义域名已验证
- **Shopify**："Sorry, this shop is currently unavailable"

TLS 线索：证书 CN/SAN 引用了提供商的默认主机而非自定义子域名

## 关键漏洞

### 认领第三方资源

- 使用精确的所需名称创建资源：
  - 存储/托管：S3 存储桶 "sub.example.com"（网站端点）
  - Pages 托管：创建仓库/站点并添加自定义域名
  - 无服务器/应用托管：创建与目标主机名匹配的应用/站点

### CDN 备用域名

- 如果提供商未强制执行域名所有权检查，将受害子域名添加为你 CDN 分发上的备用域名
- 上传 TLS 证书或使用托管证书签发

### NS 委派接管

- 如果子区域被委派到已过期域名下的域名服务器，注册该域名并托管权威 NS
- 发布记录以控制被委派子区域下的所有主机

### 邮件攻击面

- 如果 MX 指向已停用的提供商，接管后可实现对该子域名的邮件接收

## 高级技术

### 盲通道与缓存通道

- CDN 边缘行为：404/421 与 403 的差异可揭示备用名称是否已部分配置
- 缓存投毒：一旦接管成功，利用缓存键来持久化恶意响应

### 证书透明度与 TLS

- 使用证书透明度日志检测针对你子域名的非预期证书签发
- 对于概念验证，接管后签发 DV 证书（在授权范围内）以生成可验证的证据

### OAuth 与信任链

- 如果子域名被列入 OAuth 重定向/回调或 CSP/script-src 白名单，接管可升级为账户接管或脚本注入

### 验证缺口

- 寻找在 TXT 验证之前就接受域名绑定的提供商
- 竞态窗口：在受害者删除后立即重新认领资源名称

### 通配符与回退

- 指向提供商的通配符 CNAME 可能暴露无限制的子域名
- 回退源站：配置了多个源站的 CDN 可能暴露未知域名的响应

## 特殊场景

### 存储与静态

- S3/GCS/Azure Blob 静态站点：存储桶命名约束决定了存储桶是否能匹配主机名
- 网站端点与 API 端点在可认领性和指纹方面有所不同

### 无服务器与托管

- GitHub/GitLab Pages、Netlify、Vercel、Azure 静态 Web 应用：域名绑定流程各不相同
- 目前大多数要求 TXT 验证，但历史项目可能不需要

### CDN 与边缘

- CloudFront/Fastly/Azure CDN/Akamai：备用域名验证方式各不相同
- 某些产品历史上允许在无证明的情况下认领备用域名

### DNS 委派

- 子区域的 NS 委派优先级高于父记录
- 控制被委派的 NS 即可完全控制该标签下的所有主机

## 测试方法

1. **枚举子域名** - 汇总证书透明度日志、被动 DNS 和组织资产清单
2. **解析 DNS** - 所有 RR 类型：A/AAAA、CNAME、NS、MX、TXT；保留 CNAME 链
3. **HTTP/TLS 探测** - 捕获状态码、响应体、错误文本、Server 头、证书 SAN
4. **指纹识别提供商** - 映射已知的"未认领/缺失资源"特征
5. **尝试认领**（经授权） - 使用精确的所需名称创建缺失资源
6. **验证控制权** - 提供最小化的唯一载荷；通过 HTTPS 确认

## 验证

1. 认领前：记录 DNS 链、HTTP 响应（状态码/响应体长度/指纹）和 TLS 详情
2. 认领后：提供唯一内容并通过 HTTPS 在目标子域名上验证
3. 可选：签发 DV 证书（在法律范围内）并引用证书透明度条目作为证据
4. 展示影响链（CSP/script-src 信任、OAuth 重定向接受、Cookie Domain 作用域）

## 误报

- 由于强制 TXT/所有权检查而无法认领的"未知域名"页面
- 有效且已拥有资源的提供商品牌默认页面（非接管）
- 来自自身基础设施或通配虚拟主机的软 404

## 影响

- 在受信任子域名下注入内容：钓鱼攻击、恶意软件分发、品牌损害
- Cookie 和 CORS 横向移动：如果父站点设置了 Domain 作用域的 Cookie 或允许子域名来源
- 通过白名单重定向 URI 进行 OAuth/SSO 滥用
- 子域名邮件投递操纵

## 专业技巧

1. 构建流水线：枚举（subfinder/amass）→ 解析（dnsx）→ 探测（httpx）→ 指纹识别（nuclei/自定义）→ 验证认领
2. 维护最新的指纹语料库；提供商的提示信息经常变化
3. 优先使用最小化概念验证：静态"所有权证明"页面，以及在允许的情况下签发 DV 证书
4. 监控证书透明度日志以发现子域名上的非预期证书
5. 首先在停用流程中消除悬空 DNS
6. 对于 NS 委派，将任何已过期的域名服务器域名视为严重问题
7. 在分类处理期间使用 CAA 限制证书签发

## 总结

子域名安全即生命周期安全：如果 DNS 指向任何东西，你必须在每个提供商和产品路径上拥有并验证该东西。要么移除，要么验证——不存在安全的中间状态。
