---
name: owasp_a06
description: OWASP Top 10 A06 focused source-code audit playbook
---


# OWASP A06 Source Audit

This skill focuses on `A06 易受攻击和过时的组件` during white-box review.

When to use:
- A source-audit subagent is assigned to a security hotspot.
- You need strict checks and fix guidance for this OWASP category.

## A06 易受攻击和过时的组件
- Category: security
- Severity: high
- Description: 检测使用已知漏洞的依赖库

### Detection Checklist
- 检查是否使用了已知漏洞的组件：过时的依赖库
- 未修补的漏洞
- 不安全的第三方组件

### Fix Guidance
- 定期更新依赖
- 使用依赖扫描工具
- 订阅安全公告

### Reference
- https://owasp.org/Top10/A06_2021-Vulnerable_and_Outdated_Components/

## Evidence Requirements
- Provide exact file path and line range.
- Show source-to-sink or trust-boundary reasoning.
- Include exploitability notes and concrete impact.
