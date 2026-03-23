---
name: dependency_rules
description: Dependency and supply-chain checks derived from DeepAudit rules
---


# Dependency Risk Audit Rules

Use this skill for vulnerable/outdated component checks, patch status review, and third-party risk in build and runtime dependencies.

Usage mode:
- Use as a focused checklist for a dedicated subagent.
- Report only issues with concrete code evidence.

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

## Reporting Notes
- Prioritize high/critical first.
- Avoid duplicate findings across related rules.
