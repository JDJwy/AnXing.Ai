---
name: owasp_a02
description: OWASP Top 10 A02 focused source-code audit playbook
---


# OWASP A02 Source Audit

This skill focuses on `A02 加密机制失效` during white-box review.

When to use:
- A source-audit subagent is assigned to a security hotspot.
- You need strict checks and fix guidance for this OWASP category.

## A02 加密机制失效
- Category: security
- Severity: critical
- Description: 检测弱加密、明文传输、密钥管理不当等问题

### Detection Checklist
- 检查是否存在加密问题：使用弱加密算法(MD5/SHA1/DES)
- 明文存储密码
- 硬编码密钥
- 不安全的随机数生成

### Fix Guidance
- 使用强加密算法(AES-256/RSA-2048)
- 使用安全的密码哈希(bcrypt/Argon2)
- 妥善管理密钥

### Reference
- https://owasp.org/Top10/A02_2021-Cryptographic_Failures/

## Evidence Requirements
- Provide exact file path and line range.
- Show source-to-sink or trust-boundary reasoning.
- Include exploitability notes and concrete impact.
