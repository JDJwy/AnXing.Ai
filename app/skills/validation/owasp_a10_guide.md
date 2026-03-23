---
name: owasp_a10
description: OWASP Top 10 A10 focused source-code audit playbook
---


# OWASP A10 Source Audit

This skill focuses on `A10 服务端请求伪造(SSRF)` during white-box review.

When to use:
- A source-audit subagent is assigned to a security hotspot.
- You need strict checks and fix guidance for this OWASP category.

## A10 服务端请求伪造(SSRF)
- Category: security
- Severity: high
- Description: 检测SSRF漏洞

### Detection Checklist
- 检查是否存在SSRF漏洞：未验证的URL输入
- 内网资源访问
- 云元数据访问

### Fix Guidance
- 验证和过滤URL
- 使用白名单
- 禁用不必要的协议

### Reference
- https://owasp.org/Top10/A10_2021-Server-Side_Request_Forgery_%28SSRF%29/

## Evidence Requirements
- Provide exact file path and line range.
- Show source-to-sink or trust-boundary reasoning.
- Include exploitability notes and concrete impact.
