# AGENTS.md

This file governs all coding agents working in this engine repository.

The goal is to keep engine changes focused, maintainable, and minimally invasive as this repository moves into long-term maintenance and optimization, while preserving stable boundaries with control-plane and frontend consumers.

## 1. Repository Positioning

This repository owns the LLM-driven source-code and target-analysis engine behavior.

The control-plane integration is treated as an established boundary. Ongoing work should optimize and maintain the engine without re-spreading bridge-specific concerns across the repository.

It is responsible for:

- agent orchestration behavior
- prompt, skill, and workflow composition
- capability registration and tool invocation flow
- engine-side scan state, journaling, and report generation
- sandbox, runtime, and interactive CLI-driven execution integration

It is not responsible for:

- control-plane authority over business state
- frontend presentation decisions
- maintaining a second API contract document
- duplicating logic that should live in another engine repository

## 2. Maintenance- and Boundary-Driven Change Policy

When a task is motivated by maintenance, optimization, reliability work, or control-plane/frontend compatibility:

1. Keep engine-facing changes minimally invasive.
2. Prefer the smallest change that improves maintainability, debuggability, performance, or reliability without widening the integration surface unnecessarily.
3. For control-plane-related maintenance, keep the primary write scope inside `app/specter_sourcecode_engine/` so the bridge code remains cohesive and separately maintainable from engine core logic.
4. Prefer changes inside `app/` for orchestration, prompts, skills, and workflow behavior when the work is engine-facing rather than control-plane-bridge-specific.
5. Prefer changes inside `core/ops_signal/` when the requirement is about emitted run state, scan progress, or machine-readable execution data.
6. Avoid broad changes across `core/capability_hub/` unless the capability surface or tool contract truly needs to change.
7. Avoid changing generic sandbox or runtime behavior just to satisfy a presentation preference if a narrower payload-, workflow-, or boundary-level change can solve it.
8. Prefer stabilizing and extending structured outputs over generating presentation-specific prose.
9. Do not scatter control-plane-specific adapters, worker glue, task translation, or contract-shaping logic across unrelated `app/` or `core/` packages when `app/specter_sourcecode_engine/` can own it cleanly.

In practice, the preferred write scope is:

- `app/specter_sourcecode_engine/` for control-plane bridge, worker, translation, publishing, upload, and related compatibility logic
- `app/` for engine application orchestration and maintenance work that is not specific to the control-plane bridge
- `core/ops_signal/` for stable execution-state and machine-readable signal maintenance
- `core/ai_gateway/` when LLM context shaping or prompt assembly is the real requirement

Escalate into `core/capability_hub/`, `cli/`, or `docker/` only when there is a concrete technical reason.

For `cli/`, the allowed reason is narrow:

- extracting or adapting a shared programmatic engine execution entrypoint from the current startup flow
- preserving CLI/TUI as an interactive caller of that shared entrypoint

Do not treat `cli/` as the runtime host for control-plane worker behavior.

## 3. API Contract Rule

The only API contract that may be referenced and maintained for frontend/control-plane compatibility is:

- `/opt/software/Specter-master/openapi.yaml`

Rules:

1. Do not create or maintain an engine-local OpenAPI copy.
2. If maintenance or optimization work changes engine-emitted payloads or integration behavior, align to `/opt/software/Specter-master/openapi.yaml`.
3. Prefer payload structure changes over inventing new presentation-only formats.

## 4. Prompt and Capability Design Rules

When changing prompts, skills, workflow instructions, or tool schemas:

1. Preserve the current agent/tool model unless a new prompt block, workflow step, or capability is truly necessary.
2. Prefer adding structured context and explicit fields rather than increasing prompt verbosity.
3. Keep prompt responsibilities narrow and composable.
4. Keep tool contracts explicit and machine-readable.
5. Do not turn prompts, tool outputs, or engine events into HTML, frontend markup, or TUI-only formatting.
6. Do not move prompt logic into generic runtime layers if a localized change in `app/` is sufficient.

## 5. Code Design Rules

1. Understand the existing boundary first, then make the smallest necessary change.
2. Use English identifiers for code symbols.
3. Keep functions, classes, and workflow steps narrowly scoped.
4. Prefer explicit serialization, payload shaping, and typed boundaries.
5. Preserve backward compatibility where practical, especially for emitted payloads, tool schemas, and scan flow.
6. Avoid broad `core/` or runtime-wide edits when a localized `app/` or `core/ops_signal/` edit is enough.
7. Keep control-plane-facing integration code concentrated in `app/specter_sourcecode_engine/` unless the extracted logic is genuinely engine-generic and reused outside that bridge boundary.
8. Prefer targeted refactors that lower maintenance cost or operational risk over broad architectural churn.

## 6. Testing Expectations

If behavior changes, update the relevant tests, especially for:

- prompt assembly and workflow behavior
- capability registration or tool schema behavior
- scan journal payload structure
- report serialization and output safety
- compatibility with existing CLI and engine flow

If payload shape, prompt behavior, or tool contracts change and tests are left behind, the change is incomplete.

## 7. Git Workflow

The agent must follow a branch-based, PR-driven workflow.

If any existing git workflow rule conflicts with a newer rule added later in this file or explicitly provided by the user for current collaboration, the newer rule takes precedence.

1. `main` is the release branch, and `dev` is the integration branch.
2. All work must be done on short-lived task branches created from `dev`.
3. Do not use long-lived personal branches.
4. Task branch names must clearly match the task they carry.
5. If the current branch name does not match the task or is no longer appropriate, create a new short-lived branch from `dev` before continuing.
6. After each meaningful code change, create a local commit.
7. Do not leave code changes uncommitted unless explicitly instructed.
8. Do not rewrite commit history unless explicitly instructed.
9. Push only task branches during normal development.
10. Do not push directly to `dev` or `main` unless explicitly instructed.
11. All changes into `dev` must go through a PR from a task branch.
12. Unless the user explicitly instructs otherwise, the agent must stop after opening the PR and wait for Codex review or other requested review flow.
13. Do not merge PRs independently once the PR has been submitted for review.
14. Do not merge broken, incomplete, or conflicting code.
15. Promote code to `main` only through `dev` -> `main`, unless explicitly instructed otherwise for a hotfix.
16. If a hotfix is merged into `main`, the equivalent change must also be applied back to `dev`.
17. Do not resolve merge conflicts, rebase conflicts, or similar integration conflicts independently.
18. If a conflict occurs, report it to the user and wait for direction before proceeding.
19. Delete local and remote task branches promptly once they are safely no longer needed, so branch state stays clean.
20. All user-visible git and collaboration text must be written in Chinese, including commit messages, PR titles, PR descriptions, PR comments, review text, and merge messages.

## 8. Language Policy

All instruction text in this file is intentionally written in English.

Implementation output must follow these rules:

1. Code comments must be written in Simplified Chinese.
2. Runtime logs must be written in Simplified Chinese.
3. User-facing content should be written in Simplified Chinese unless an external protocol requires another language.
4. Prompts, templates, schemas, or instruction text intended for LLM interaction must remain in English.
5. Do not translate existing LLM-oriented prompt assets into Chinese.

## 9. Default Maintenance Strategy

For ongoing maintenance, optimization, or compatibility work, prefer this order:

1. identify whether the task is engine-core maintenance/optimization or control-plane compatibility maintenance
2. if an external contract may be affected, confirm the required shape from `/opt/software/Specter-master/openapi.yaml`
3. keep control-plane bridge concerns concentrated in `app/specter_sourcecode_engine/`, and keep engine-generic maintenance in the narrowest appropriate engine module
4. implement the narrowest change that improves the target behavior without broadening ownership boundaries
5. avoid broad `core/capability_hub/`, `cli/`, or `docker/` churn unless it is technically necessary

The correct outcome is a maintainable engine improvement with stable boundaries, not a broad engine refactor.

## 10. Control-Plane Worker Boundary

For RabbitMQ worker or control-plane bridge maintenance, follow this architecture:

1. Put the long-running MQ worker entrypoint in the engine application layer, not in the CLI/TUI layer.
2. Keep queue consumption, cancellation listening, event publishing, task translation, artifact upload, and control-plane contract-shaping logic inside the application-layer bridge package.
3. Prefer the application-layer bridge package under `app/specter_sourcecode_engine/` as the main write scope for this compatibility code, and keep that package cohesive so control-plane maintenance does not leak into unrelated engine-core modules.
4. Do not implement the MQ worker by wrapping `cli/main.py`, `cli/cli.py`, or any TUI-oriented entrypoint.
5. CLI/TUI must remain a separate interactive entrypath and must not become the runtime host for control-plane worker behavior.
6. The control-plane worker should call a real programmatic engine execution entrypoint that represents actual scan startup behavior.
7. If such a programmatic entrypoint does not exist yet, extract it from the current startup flow and let both CLI/TUI and the MQ worker call that shared engine-level entrypoint.
8. Prefer sharing the real engine startup core between CLI/TUI and MQ worker, rather than letting MQ worker reuse CLI shell logic.
9. Only move code out of `app/specter_sourcecode_engine/` when the extracted logic is clearly engine-generic, stable, and beneficial to callers beyond the control-plane bridge.

The target architecture is:

- MQ worker in engine application layer
- control-plane bridge concerns concentrated in `app/specter_sourcecode_engine/`
- CLI/TUI as a separate interactive layer
- shared programmatic engine execution core beneath both
