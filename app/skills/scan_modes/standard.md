---
name: standard
description: Balanced static + dynamic source-code security review
---

# Standard Code Review Mode

Balanced review with static analysis and targeted dynamic validation.

## Phase 1: Code Mapping

- Map repository structure and entry points
- Identify trust boundaries and key data flows
- Locate critical security modules (auth, access control, crypto, storage)

## Phase 2: Static Analysis

- Trace user input to sinks
- Verify authorization on every data access path
- Inspect query building, command execution, templating
- Review file IO for path traversal and unsafe writes
- Check deserialization and dynamic execution sites

## Phase 3: Dynamic Validation

- Run the app/tests if possible
- Validate suspected issues with minimal PoCs
- Confirm fixes remove the issue

## Output

- Clear findings with root causes
- Targeted fixes and diffs
