---
name: insecure-file-uploads
description: 文件上传安全测试，涵盖扩展名绕过、content-type 操纵和路径遍历
---

# 不安全文件上传

上传面是高风险的：服务端执行（RCE）、存储型 XSS、恶意软件分发、存储接管和 DoS。现代技术栈混合了直接到云的上传、后台处理器和 CDN——授权和验证必须在每个步骤中都成立。

## 攻击面

- Web/移动/API 上传、直接到云（S3/GCS/Azure）的预签名流程、可恢复/分段协议（tus、S3 MPU）
- 图片/文档/媒体处理管道（ImageMagick/GraphicsMagick、Ghostscript、ExifTool、PDF 引擎、Office 转换器）
- 管理/批量导入器、归档上传（zip/tar）、报告/模板上传、带附件的富文本
- 提供路径：应用直接提供、对象存储、CDN、邮件附件、预览/缩略图

## 侦察

### 表面映射

- 端点/字段：upload、file、avatar、image、attachment、import、media、document、template
- 直接到云参数：key、bucket、acl、Content-Type、Content-Disposition、x-amz-meta-*、cache-control
- 可恢复 API：create/init → upload/chunk → complete/finalize；检查元数据/请求头能否在后期更改
- 后台处理器：缩略图、PDF→图片、病毒扫描队列；识别时序和状态转换

### 能力探测

- 每种声明类型的小型探测文件；对比下载时的 Content-Type、Content-Disposition 和 X-Content-Type-Options 差异
- 魔术字节 vs 扩展名：JPEG/GIF/PNG 头部；不匹配揭示对扩展名或 MIME 嗅探的依赖
- SVG/HTML 探测：它们是内联渲染（text/html 或 image/svg+xml）还是下载（attachment）？
- 归档探测：包含嵌套路径遍历条目和符号链接的简单 zip，检测提取规则

## Detection Channels

### 服务端执行

- Web shell 执行（取决于语言）、配置/处理器上传（.htaccess、.user.ini、web.config）启用执行
- 解释器端模板/脚本在转换期间求值（ImageMagick/Ghostscript/ExifTool）

### 客户端执行

- 如果 SVG/HTML/JS 以错误的头部内联提供，则存储型 XSS；PDF JavaScript；预览器中的 Office 宏

### 头部和渲染

- 缺少 X-Content-Type-Options: nosniff 使浏览器可嗅探为脚本
- 上传的 Content-Type 反射 vs 服务端设置；Content-Disposition: inline vs attachment

### 进程副作用

- AV/CDR 竞态或缺失；后台任务状态允许在扫描完成前访问；受密码保护的归档绕过扫描

## 核心载荷

### Web Shell 和配置

- PHP：GIF 多语言（以 GIF89a 开头）后跟 `<?php echo 1; ?>`；放置在 PHP 执行的位置
- .htaccess 将扩展名映射到代码（AddType/AddHandler）；.user.ini（auto_prepend/append_file）用于 PHP-FPM
- ASP/JSP 等效项（在支持的情况下）；IIS web.config 启用脚本执行

### 存储型 XSS

- 以 image/svg+xml 或 text/html 提供的带 onload/onerror 处理器的 SVG
- 以 text/html 提供或因缺少 nosniff 而被嗅探的带脚本的 HTML 文件

### MIME 魔术多语言

- 双重扩展名：avatar.jpg.php、report.pdf.html；大小写混用：.pHp、.PhAr
- 魔术字节伪造：有效 JPEG 头部后嵌入脚本；验证服务器使用内容检查，而非仅依赖扩展名

### 归档攻击

- Zip Slip：带 `../../` 的条目逃逸解压目录；指向目标外的 zip 内符号链接；嵌套 zip
- Zip 炸弹：极端压缩比耗尽处理器资源

### 工具链利用

- ImageMagick/GraphicsMagick 遗留向量（policy.xml 可能缓解）：构造 SVG/PS/EPS 调用外部命令或读取文件
- PDF/PS 中带文件操作符（%pipe%）的 Ghostscript
- ExifTool 元数据解析错误；过大或构造的 EXIF/IPTC/XMP 字段

### 云存储向量

- S3/GCS 预签名上传：攻击者控制 Content-Type/Disposition；设置 text/html 或 image/svg+xml 并内联渲染
- Public-read ACL 或宽松的存储桶策略将上传广泛暴露
- 通过用户控制的路径前缀进行对象键注入
- 签名 URL 重用和过期 URL；直接从存储桶提供而不带 attachment + nosniff 头部

## 高级技术

### 可恢复分段上传

- 在 init 和 complete 之间更改元数据（例如在 finalize 时更换 Content-Type/Disposition）
- 上传良性块，然后更换最后一块或使用不同源完成

### 文件名和路径

- Unicode 同形字、尾部点/空格、设备名、保留字符绕过验证器
- 遗留栈上的空字节截断；过长路径；大小写不敏感冲突覆盖现有文件

### 处理竞态

- 在上传后但 AV/CDR 完成前立即请求文件
- 触发重型转换（大图片、深层 PDF）以扩大竞态窗口

### 元数据滥用

- 超大 EXIF/XMP/IPTC 块触发解析器缺陷
- Office/PDF 文档属性中的载荷被预览器渲染

### 头部操纵

- 使用 Content-Type + inline Content-Disposition 强制内联渲染
- 通过 CDN 进行缓存投毒，键缺少对 Content-Type/Disposition 的 Vary

## 绕过技巧

### 验证缺口

- 仅客户端检查；依赖于浏览器提供的 JS/MIME
- 盲目信任 multipart 边界部分头部
- 有扩展名白名单但无服务端内容检查

### 规避技巧

- 双重扩展名、大小写混用、隐藏点文件、额外点号（file..png）、带允许后缀的长路径
- Multipart 名称 vs 文件名 vs 路径不一致；重复参数和靠后参数的优先级

## Special Contexts

### 富文本编辑器

- RTE 允许图片/附件上传和嵌入链接；验证清理和服务头部

### 移动客户端

- 移动 SDK 可能发送非标准 MIME 或元数据；服务端有时信任客户端侧的转换

### 无服务器和 CDN

- 直接到存储桶的上传配合 Lambda/Workers 后处理；验证安全决策不是委派给前端
- CDN 缓存上传的内容；确保正确的缓存键和头部

## 测试方法

1. **映射流水线** - 客户端 → 入口 → 存储 → 处理器 → 提供。注意验证和授权发生在何处
2. **识别允许的类型** - 大小限制、文件名规则、存储键、以及谁提供内容
3. **收集基线** - 捕获合法上传的结果 URL 和头部
4. **执行绕过系列** - 扩展名游戏、MIME/content-type、魔术字节、多语言、元数据载荷、归档结构
5. **验证执行** - 上传的内容能否在服务端或客户端执行？

## 验证

1. 展示活动内容的执行或渲染：Web shell 可访问，或 SVG/HTML 在被查看时执行 JS
2. 展示过滤器绕过：尽管有限制，上传被接受并有检索证据
3. 证明头部弱点：缺少 nosniff 或 attachment 的内联渲染
4. 展示竞态或流水线缺口：AV/CDR 前的访问；提取到预期目录之外
5. 提供可复现步骤：上传和后续访问的请求/响应

## 误报

- 上传已存储但从未提供回去；或始终以带有严格 nosniff 的 attachment 提供
- 转换器在锁定沙箱中运行，没有外部 IO 和脚本引擎
- AV/CDR 阻止载荷并隔离；按设计无法在扫描前访问

## 影响

- 在应用栈或媒体工具链主机上远程代码执行
- 通过提供的上传实现持久型跨站脚本和会话/令牌窃取
- 通过公共存储/CDN 进行恶意软件分发；品牌/声誉损害
- 通过覆盖/zip slip 导致数据丢失或损坏；通过 zip 炸弹导致服务降级

## 专业建议

1. 保持 PoC 最小化：用于 XSS 的小型 SVG/HTML，在相关时使用单行 PHP/ASP
2. 始终捕获下载响应头部和最终 MIME；这决定浏览器行为
3. 优先将风险格式转换为安全渲染（SVG→PNG），而非复杂的清理
4. 在预签名流程中，在服务端约束所有头部和对象键
5. 对于归档，在带显式白名单的 chroot/jail 中提取；丢弃符号链接并拒绝遍历
6. 测试可恢复流程中的 finalize/complete 步骤；许多验证仅在 init 时运行
7. 使用 EICAR 和小型多语言验证后台处理器
8. 当无法获得执行时，瞄准存储型 XSS 或头部驱动的脚本执行
9. 验证 CDN 是否遵守 attachment/nosniff
10. 记录每种资产类型的完整流水线行为

## 总结

安全上传是流水线属性。强制执行严格的类型、大小和头部控制；转换或剥离活动内容；绝不执行或内联渲染不可信的上传；并通过受控的签名访问保持存储私有。
