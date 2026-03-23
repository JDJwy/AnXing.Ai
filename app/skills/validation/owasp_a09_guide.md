---
name: owasp_a09
description: OWASP Top 10 A09 focused source-code audit playbook
---


# OWASP A09 Source Audit

This skill focuses on `A09 安全日志和监控失效` during white-box review.

When to use:
- A source-audit subagent is assigned to a security hotspot.
- You need strict checks and fix guidance for this OWASP category.

## A09 安全日志和监控失效
- Category: security
- Severity: medium
- Description: 检测日志记录不足、监控缺失

### Detection Checklist
- 检查是否存在日志监控问题：缺少安全日志
- 敏感信息记录到日志
- 缺少告警机制

### Fix Guidance
- 记录安全相关事件
- 实施监控和告警
- 定期审查日志

### Reference
- https://owasp.org/Top10/A09_2021-Security_Logging_and_Monitoring_Failures/

## Evidence Requirements
- Provide exact file path and line range.
- Show source-to-sink or trust-boundary reasoning.
- Include exploitability notes and concrete impact.
