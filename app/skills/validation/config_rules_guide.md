---
name: config_rules
description: Configuration and hardening checks derived from DeepAudit rules
---


# Security Configuration Audit Rules

Use this skill to review default settings, exposed debug surfaces, missing hardening controls, and environment-specific misconfigurations.

Usage mode:
- Use as a focused checklist for a dedicated subagent.
- Report only issues with concrete code evidence.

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

## Reporting Notes
- Prioritize high/critical first.
- Avoid duplicate findings across related rules.
