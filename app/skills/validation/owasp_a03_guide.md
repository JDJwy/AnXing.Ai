---
name: owasp_a03
description: OWASP Top 10 A03 focused source-code audit playbook
---


# OWASP A03 Source Audit

This skill focuses on `A03 注入攻击` during white-box review.

When to use:
- A source-audit subagent is assigned to a security hotspot.
- You need strict checks and fix guidance for this OWASP category.

## A03 注入攻击
- Category: security
- Severity: critical
- Description: 检测SQL注入、命令注入、LDAP注入等注入漏洞

### Detection Checklist
- 检查是否存在注入漏洞：SQL注入
- 命令注入
- LDAP注入
- XPath注入
- NoSQL注入
- 表达式语言注入

### Fix Guidance
- 使用参数化查询
- 输入验证和转义
- 使用ORM框架
- 最小权限原则

### Reference
- https://owasp.org/Top10/A03_2021-Injection/

## Evidence Requirements
- Provide exact file path and line range.
- Show source-to-sink or trust-boundary reasoning.
- Include exploitability notes and concrete impact.
