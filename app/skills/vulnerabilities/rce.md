---
name: rce
description: Source-code focused RCE analysis for command execution, deserialization, template injection, and dynamic evaluation
---

# RCE (Code Review Only)

Remote code execution arises when untrusted input reaches code execution primitives. This skill focuses on static review and minimal dynamic validation in codebases.

## Code Review Targets

**Command Execution**
- `os.system`, `subprocess.*`, `exec`, `eval`, `popen`, `Runtime.exec`
- Shell invocation via string concatenation or unsafe formatters
- Indirect command construction (config, env, or user input flows)

**Dynamic Evaluation**
- Template engines executing untrusted strings
- Expression languages that allow method/property access
- Custom interpreters or script runners

**Deserialization**
- Unsafe deserializers and gadget chains
- Auto-deserialization hooks in caches/queues
- User-controlled type resolution or class loading

**File/Document Pipelines**
- Converters/renderers invoked with user-controlled paths or arguments
- Build tooling or plugin hooks executing input-derived commands

## Static Analysis Checklist

1. Identify all code execution sinks (commands, eval, template render, deserialization).
2. Trace data flows from untrusted sources (HTTP, files, env, queues) to sinks.
3. Verify sanitization/allowlists applied at the boundary closest to input.
4. Confirm parameters are passed as arrays (no shell) when possible.
5. Ensure templating renders data, not code (no dynamic template compilation).
6. Check deserialization uses safe APIs or restricts types explicitly.

## Validation Guidance (Minimal)

- Prefer deterministic, minimal tests (e.g., controlled output or error behavior).
- Avoid broad exploitation steps; focus on proving execution reachability.
- Validate that a proposed fix blocks the data flow to the sink.

## Fixing Guidance

- Replace shell invocation with safe library calls.
- Pass command arguments as arrays (no shell).
- Use parameterized APIs and strict allowlists.
- Disable or restrict dynamic evaluation and deserialization.
- Add unit tests around the boundary checks.

## Summary

RCE is a property of the execution boundary. Find the sink, trace untrusted data to it, and enforce strict validation or safe APIs at the boundary.
