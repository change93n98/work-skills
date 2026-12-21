# Core Engineering Stack (`core-stack`)

Universal, domain-agnostic engineering workflow plugin—inspired by the single-entry router and evidence-first discipline of `pstack`, and the composable clarity of `mattpocock/skills`.

## What's Inside

- **`rules/AGENTS.md`** — Minimal always-on guardrails (<30 lines): external/shared read-only boundary, evidence over claim, attack-the-premise after 2 failures, control variables before comparing, minimal diff.
- **`skills/change-mode/`** — Single main entry point (`/change-mode`) with 6 universal playbooks (`investigate`, `bug-fix`, `feature`, `experiment`, `pre-submit`, `long-run`) and a `worker.md` contract for delegated subagents.
- **Directly callable sub-skills** (invoked automatically by `/change-mode`, or standalone anytime):
  - **`/verify-numbers`** — Variable-lock matrix, harness sensitivity check, and bottleneck attribution before trusting any benchmark or A/B number.
  - **`/interrogate`** — Deterministic local checks + independent subagent adversarial review of a diff (evidence-only findings).
  - **`/handoff`** — Compact <50-line state snapshot to cleanly resume long or interrupted work in a fresh session.
  - **`/retro`** — Post-task, propose-only retrospective that turns concrete session friction into minimal, hierarchy-vetted improvements to scripts, checks, skills, or rules.

## Usage

- **90% of work:** start with `/change-mode <goal>` and let it pick the playbook, track progress, and pull in sub-skills as needed.
- **10% targeted checks:** invoke `/verify-numbers`, `/interrogate`, `/handoff`, or `/retro` directly.
- **Project customization:** place a thin `AGENTS.md` and optional `GLOSSARY.md` at any repository root; `core-stack` reads them automatically without hardcoding project details.
