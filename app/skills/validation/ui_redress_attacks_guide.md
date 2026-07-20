---
name: ui_redress_attacks
description: 点击劫持测试，涵盖 UI 重定向、框架嵌入和 X-Frame-Options/CSP 绕过技术
---

# 点击劫持

点击劫持（UI 重定向）通过在合法页面之上叠加透明 iframe，诱骗用户点击隐藏或伪装的 UI 元素。

## 攻击面

**目标**
- 执行敏感操作的页面（资金转账、账户变更、密码重置、OAuth 授权、社交操作）
- 缺少 `X-Frame-Options` 或 `Content-Security-Policy: frame-ancestors` 的页面

**需要绕过的防御**
- `X-Frame-Options: DENY / SAMEORIGIN`
- `Content-Security-Policy: frame-ancestors 'none' / 'self'`
- 破框 JavaScript

## 测试方法

### 步骤 1 – 检查头部
```
curl -s -I https://target.com | grep -i "x-frame-options\|frame-ancestors"
```
缺少或错误配置的头部表明允许框架嵌入。

### 步骤 2 – 尝试嵌入
```html
<iframe src="https://target.com/sensitive-action" width="800" height="600" style="opacity:0.0001"></iframe>
```
如果页面在 iframe 内渲染，则站点存在漏洞。

### 步骤 3 – 破框绕过
如果使用 JavaScript 破框（例如 `if (top !== self) top.location = self.location`）：
- 使用 `sandbox` 属性禁用 JS：`<iframe sandbox="allow-forms" src="...">`
- 双重框架技术混淆遗留破框代码

### 步骤 4 – 构造 PoC
创建一个最小 HTML 页面，覆盖受害者页面并演示点击被捕获到隐藏的敏感按钮上。

## 常见脆弱端点

- `/settings` — 账户删除或邮箱变更
- `/transfer` — 金融或数据操作
- `/oauth/authorize` — 第三方授权授权
- `/2fa/disable` — 双因素认证移除
- 社交操作：点赞、关注、分享按钮

## 严重程度评估

| 条件 | 严重程度 |
|------|----------|
| 敏感操作可一次点击完成（无需 CSRF 令牌） | 高 |
| 多步操作，部分自动化可行 | 中 |
| 仅影响外观/低影响操作 | 低 |

## 报告

- 包含 PoC HTML
- 展示重叠 UI 的截图或视频
- 确认操作在用户不知情下完成
- 注明 `X-Frame-Options` 或 `frame-ancestors` 是否缺失

## 修复

```
X-Frame-Options: DENY
Content-Security-Policy: frame-ancestors 'none';
```
