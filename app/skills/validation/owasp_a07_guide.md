---
name: owasp_a07
description: OWASP Top 10 A07 focused source-code audit playbook
---


# OWASP A07 Source Audit

This skill focuses on `A07 身份认证失效` during white-box review.

When to use:
- A source-audit subagent is assigned to a security hotspot.
- You need strict checks and fix guidance for this OWASP category.

## A07 身份认证失效
- Category: security
- Severity: critical
- Description: 检测弱密码、会话管理问题、凭证泄露

### Detection Checklist
- 检查是否存在身份认证问题：弱密码策略
- 会话固定
- 凭证明文存储
- 缺少多因素认证

### Fix Guidance
- 实施强密码策略
- 使用MFA
- 安全的会话管理
- 防止暴力破解

### Reference
- https://owasp.org/Top10/A07_2021-Identification_and_Authentication_Failures/

## Evidence Requirements
- Provide exact file path and line range.
- Show source-to-sink or trust-boundary reasoning.
- Include exploitability notes and concrete impact.
