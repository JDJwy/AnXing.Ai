---
name: owasp_a05
description: OWASP Top 10 A05 focused source-code audit playbook
---


# OWASP A05 Source Audit

This skill focuses on `A05 安全配置错误` during white-box review.

When to use:
- A source-audit subagent is assigned to a security hotspot.
- You need strict checks and fix guidance for this OWASP category.

## A05 安全配置错误
- Category: security
- Severity: high
- Description: 检测默认配置、不必要的功能、错误的权限设置

### Detection Checklist
- 检查是否存在安全配置错误：默认凭证
- 不必要的功能启用
- 详细错误信息泄露
- 缺少安全头

### Fix Guidance
- 最小化安装
- 禁用不必要功能
- 定期审查配置
- 自动化配置检查

### Reference
- https://owasp.org/Top10/A05_2021-Security_Misconfiguration/

## Evidence Requirements
- Provide exact file path and line range.
- Show source-to-sink or trust-boundary reasoning.
- Include exploitability notes and concrete impact.
