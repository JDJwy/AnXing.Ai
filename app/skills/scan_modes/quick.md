---
name: quick
description: Time-boxed rapid source-code security review
---

# Quick Code Review Mode

Time-boxed assessment focused on high-impact issues in code. Prioritize speed and coverage over depth.

## Phase 1: Rapid Orientation

- Review recent changes (git diff / commits) for risky edits
- Identify security-sensitive areas: auth, access control, input handling, data access
- Map key entry points and their handlers

## Phase 2: High-Impact Checks

Focus on:
- Authentication/authorization gaps
- Injection risks (SQL/NoSQL, command, template)
- Unsafe file handling (path traversal, overwrite)
- Deserialization/dynamic execution
- SSRF-capable URL fetchers
- Secrets and misconfigurations

## Phase 3: Validation

- Validate suspicious paths with minimal reproducible tests
- Propose concise fixes directly in the affected files
- Capture diffs for high-confidence issues
