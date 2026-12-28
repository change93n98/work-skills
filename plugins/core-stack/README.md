# Core Engineering Stack (`core-stack`)

Universal, domain-agnostic engineering workflow plugin—inspired by the single-entry router and evidence-first discipline of `pstack`, and the composable clarity of `mattpocock/skills`.

## What's Inside

- **`rules/AGENTS.md`** — Minimal always-on guardrails (<30 lines): external/shared read-only boundary, evidence over claim, attack-the-premise after 2 failures, control variables before comparing, minimal diff.
- **`skills/change-mode/`** — Single main entry point (`/change-mode`) with 6 universal playbooks (`investigate`, `bug-fix`, `feature`, `experiment`, `pre-submit`, `long-run`) and a `worker.md` contract for delegated subagents.
- **Directly callable sub-skills** (invoked automatically by `/change-mode`, or standalone anytime):
  - **`/verify-numbers`** — Variable-lock matrix, harness sensitivity check, and bottleneck attribution before trusting any benchmark or A/B number.
  - **`/interrogate`** — Deterministic local checks + independent subagent adversarial review of a diff (evidence-only findings).
  - **`/handoff`** — Compact <50-line state snapshot to cleanly resume long or interrupted work in a fresh session.
  - **[`/kb-search`](skills/kb-search/SKILL.md)** searches [configured local and Feishu Wiki sources](skills/kb-search/references/sources.md) with versioned citations, per-source status and optional excerpt verification.
  - **[`/learn`](skills/learn/SKILL.md)** turns a session or one selected task into local knowledge drafts and per-skill RSI review packets. Review [inputs and scope](skills/learn/references/input.md) before replaying receipts. [Knowledge archiving](skills/learn/references/archive.md) separates read-only drafts from reviewed publication, alias reconciliation and verified indexing.
  - **`/retro`** — Post-task, propose-only retrospective that turns concrete session friction into minimal, hierarchy-vetted improvements to scripts, checks, skills, or rules.
  - **[`/rsi`](skills/rsi/SKILL.md)** — Review findings using a [shared contract](skills/rsi/references/contract.md), test changes in [isolated trials](skills/rsi/references/trials.md), manage [local releases](skills/rsi/references/releases.md), [learn from feedback](skills/rsi/references/policies.md), and [balance impact, resolution probability and cost](skills/rsi/references/utility.md). Each skill supplies its own evidence, units, and acceptance checks.

[Space backup and offline recovery](skills/kb-search/references/space-backup.md) can include the whole authorized Wiki. The local backup job follows changes and the archive receipt records the verified recovery version.

[Cross-task feedback](skills/learn/references/impact.md) links applied knowledge to the page revision, evaluates named release changes against matched samples, and flags regressions for review. A completed task alone never proves an improvement.

## Usage

Use the [RSI repository workflow](skills/rsi/references/workflow.md) to register work, review repeated friction, validate candidate changes, and track confirmed outcomes. From the repository root, `python scripts/rsi.py doctor` inspects all plugin packages without executing their workflows.

- **90% of work:** start with `/change-mode <goal>` and let it pick the playbook, track progress, and pull in sub-skills as needed.
- **10% targeted checks:** invoke `/verify-numbers`, `/interrogate`, `/handoff`, or `/retro` directly.
- **Project customization:** place a thin `AGENTS.md` and optional `GLOSSARY.md` at any repository root; `core-stack` reads them automatically without hardcoding project details.
