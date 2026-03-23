---
name: owasp_a01
description: OWASP Top 10 A01 focused source-code audit playbook
---


# OWASP A01 Source Audit

This skill focuses on `A01 访问控制失效` during white-box review.

When to use:
- A source-audit subagent is assigned to a security hotspot.
- You need strict checks and fix guidance for this OWASP category.

## A01 访问控制失效
- Category: security
- Severity: critical
- Description: 检测权限绕过、越权访问、IDOR等访问控制问题

### Detection Checklist
- 检查是否存在访问控制失效问题：权限检查缺失
- 越权访问
- IDOR（不安全的直接对象引用）
- CORS配置错误

### Fix Guidance
- 实施最小权限原则
- 在服务端进行权限验证
- 使用基于角色的访问控制(RBAC)

### Reference
- https://owasp.org/Top10/A01_2021-Broken_Access_Control/

## Evidence Requirements
- Provide exact file path and line range.
- Show source-to-sink or trust-boundary reasoning.
- Include exploitability notes and concrete impact.
