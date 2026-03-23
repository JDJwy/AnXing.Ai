---
name: owasp_a08
description: OWASP Top 10 A08 focused source-code audit playbook
---


# OWASP A08 Source Audit

This skill focuses on `A08 软件和数据完整性失效` during white-box review.

When to use:
- A source-audit subagent is assigned to a security hotspot.
- You need strict checks and fix guidance for this OWASP category.

## A08 软件和数据完整性失效
- Category: security
- Severity: critical
- Description: 检测不安全的反序列化、CI/CD安全问题

### Detection Checklist
- 检查是否存在完整性问题：不安全的反序列化
- 未验证的更新
- CI/CD管道安全

### Fix Guidance
- 验证数据完整性
- 使用数字签名
- 安全的反序列化

### Reference
- https://owasp.org/Top10/A08_2021-Software_and_Data_Integrity_Failures/

## Evidence Requirements
- Provide exact file path and line range.
- Show source-to-sink or trust-boundary reasoning.
- Include exploitability notes and concrete impact.
