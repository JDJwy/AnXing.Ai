# 📚 Specter Skills

## 🎯 Overview

Skills are focused knowledge packages that enhance Specter agents with deep expertise in vulnerability analysis and source-code review methodology. Each skill provides techniques, practical examples, and validation methods for static and dynamic code analysis.

---

## 🏗️ Architecture

### How Skills Work

When an agent is created, it can load up to 5 specialized skills relevant to the specific subtask and context at hand:

```python
# Agent creation with specialized skills
create_agent(
    task="Test authentication mechanisms in API",
    name="Auth Specialist",
    skills="authentication_jwt,business_logic"
)
```

The skills are dynamically injected into the agent's system prompt, allowing it to operate with expertise tailored to specific vulnerability types or code review depth profiles.

---

## 📁 Skill Categories

| Category | Purpose |
|----------|---------|
| **`/vulnerabilities`** | Core vulnerability analysis and remediation guidance |
| **`/scan_modes`** | Source-code focused review depth profiles (quick/standard/deep) |
| **`/coordination`** | Code review orchestration guidelines for root agents |

---

## 🎨 Creating New Skills

### What Should a Skill Contain?

A good skill is a structured knowledge package that typically includes:

- **Advanced techniques** - Non-obvious methods specific to the task and domain
- **Practical examples** - Working payloads, commands, or test cases with variations
- **Validation methods** - How to confirm findings and avoid false positives
- **Context-specific insights** - Environment and version nuances, configuration-dependent behavior, and edge cases
- **YAML frontmatter** - `name` and `description` fields for skill metadata

Skills focus on deep, specialized knowledge to significantly enhance agent capabilities. They are dynamically injected into agent context when needed.

---

## 🤝 Contributing

Community contributions are more than welcome — contribute new skills via [pull requests](https://github.com/usespecter/specter/pulls) or [GitHub issues](https://github.com/usespecter/specter/issues) to help expand the collection and improve extensibility for Specter agents.

---

> [!NOTE]
> **Work in Progress** - We're actively expanding the skills collection with specialized techniques and new categories.
