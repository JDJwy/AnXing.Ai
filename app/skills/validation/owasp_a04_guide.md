---
name: owasp_a04
description: OWASP Top 10 A04 focused source-code audit playbook
---


# OWASP A04 Source Audit

This skill focuses on `A04 不安全设计` during white-box review.

When to use:
- A source-audit subagent is assigned to a security hotspot.
- You need strict checks and fix guidance for this OWASP category.

## A04 不安全设计
- Category: security
- Severity: high
- Description: 检测业务逻辑漏洞、缺少安全控制等设计问题

### Detection Checklist
- 检查是否存在不安全的设计：缺少速率限制
- 业务逻辑漏洞
- 缺少输入验证
- 信任边界不清

### Fix Guidance
- 采用安全设计原则
- 威胁建模
- 实施深度防御

### Reference
- https://owasp.org/Top10/A04_2021-Insecure_Design/

## Evidence Requirements
- Provide exact file path and line range.
- Show source-to-sink or trust-boundary reasoning.
- Include exploitability notes and concrete impact.
