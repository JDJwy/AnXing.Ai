---
name: owasp_router
description: Router skill for selecting OWASP and source-audit rule skills
---


# Source Audit Router

Use this skill to decide which source-audit skill(s) to load for a child agent.

Routing policy:
- Start with the smallest relevant skill set (1-3 skills).
- Prefer `owasp_aXX` skills for security findings.
- Use `code_quality_rules` for maintainability/readability defects.
- Use `config_rules` for misconfiguration and hardening gaps.
- Use `dependency_rules` for vulnerable or outdated components.

OWASP index:
- A01: `owasp_a01` | severity `critical` | 访问控制失效
- A02: `owasp_a02` | severity `critical` | 加密机制失效
- A03: `owasp_a03` | severity `critical` | 注入攻击
- A04: `owasp_a04` | severity `high` | 不安全设计
- A05: `owasp_a05` | severity `high` | 安全配置错误
- A06: `owasp_a06` | severity `high` | 易受攻击和过时的组件
- A07: `owasp_a07` | severity `critical` | 身份认证失效
- A08: `owasp_a08` | severity `critical` | 软件和数据完整性失效
- A09: `owasp_a09` | severity `medium` | 安全日志和监控失效
- A10: `owasp_a10` | severity `high` | 服务端请求伪造(SSRF)

Subagent creation templates:
- Injection hotspot:
  create_agent skills: `owasp_router,owasp_a03`
- Access-control hotspot:
  create_agent skills: `owasp_router,owasp_a01`
- Misconfiguration hotspot:
  create_agent skills: `owasp_router,owasp_a05,config_rules`
- Dependency hotspot:
  create_agent skills: `owasp_router,owasp_a06,dependency_rules`

Execution constraints:
- Do not load all OWASP skills at once.
- Keep child-agent scope narrow and evidence-driven.
