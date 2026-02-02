---
name: deep
description: Comprehensive static and dynamic source-code security review
---

# Deep Code Review Mode

Full-depth assessment of the codebase with exhaustive static analysis and robust dynamic validation.

## Phase 1: Architecture Understanding

- Map services, modules, and trust boundaries
- Build call graphs for critical flows (auth, data access, file handling)
- Identify shared utilities and cross-cutting concerns

## Phase 2: Exhaustive Static Analysis

- Trace data flows from sources to sinks across modules
- Validate access control in every handler and service layer
- Inspect query construction and ORM usage for injection risks
- Review file IO and path normalization for traversal or overwrite risks
- Analyze deserialization, template rendering, and dynamic execution
- Check crypto usage, key handling, and token logic
- Review logging and error handling for sensitive data leaks

## Phase 3: Dynamic Validation

- Run the application/tests where feasible
- Build minimal PoCs for high-risk paths
- Validate fixes and regressions

## Output

- Prioritized findings with evidence
- Fixes and diffs for confirmed issues
- Risk assessment per component
