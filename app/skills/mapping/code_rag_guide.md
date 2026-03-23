---
name: code-rag
description: AST-aware semantic code search workflow for white-box security analysis
---

# AST-RAG Code Recon

Use this skill whenever source code is available and an AST-RAG knowledge base exists for the scan.

## Primary Goal

Turn the codebase into a navigable map before validation work begins.

## Search Order

1. `rag_query`
   Use for natural-language search such as:
   - request parsing and user-controlled input handling
   - authentication and authorization logic
   - route registration and controller dispatch
   - file IO, process execution, SQL, templates, deserialization
   - unsafe C/C++ memory operations

2. `security_search`
   Use for vulnerability-oriented sweeps such as:
   - sql_injection
   - xss
   - command_injection
   - path_traversal
   - ssrf
   - deserialization
   - auth_bypass
   - hardcoded_secret
   - buffer_overflow
   - format_string
   - integer_overflow
   - use_after_free

3. `route_to_handler_search`
   Use to map framework routes, controllers, RPC handlers, REST endpoints, and request dispatchers.

4. `function_context`
   Use once you have a suspicious symbol and need its likely callers and callees.

5. `sink_reachability_search`
   Use to find dangerous sinks that may be reachable from user-controlled data.

## White-Box Workflow

- Start by mapping entry points and exposed handlers.
- Then map auth, validation, serialization, template rendering, command execution, database, file, and memory-unsafe operations.
- Use the highest-scoring hits to create focused validation agents.
- Keep passing compact references to children: file path, line range, chunk id, sink type, and why it matters.
- Only fall back to terminal keyword search when AST-RAG does not answer the question.

## C and C++ Focus

For native-code projects, prioritize searches around:

- `strcpy`, `strncpy`, `strcat`, `sprintf`, `vsprintf`, `gets`
- `memcpy`, `memmove`, `memset`
- `malloc`, `calloc`, `realloc`, `free`, `delete`, `delete[]`
- length arithmetic, integer truncation, signed/unsigned conversion
- protocol parsers, packet decoders, file parsers, IPC handlers
- configuration loaders and management endpoints

These searches should be paired with route/handler mapping and function context to approximate source-to-sink reachability quickly.
