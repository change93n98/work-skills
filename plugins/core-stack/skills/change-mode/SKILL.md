---
name: change-mode
description: >-
  Single-entry universal engineering workflow for rigorous coding, debugging,
  investigation, experiments, pre-submit checks, and multi-step work. Use when
  the user invokes /change-mode or asks for disciplined end-to-end engineering
  execution. Do not use for trivial one-line questions or casual chat.
---

# Change Mode

Default engineering router. Keep the main thread focused on goals, decisions, and verified outcomes; delegate bulk reading and skeptical checks to clean subagents.

## Start Contract

Before editing or running heavy work:

1. **Restate the goal** in your own words: observable outcome, material non-goals, and the smallest change or check that proves completion (2-4 lines for Quick work).
2. **Load local context**: check for project-root `AGENTS.md` and `GLOSSARY.md`; honor repository boundaries and conventions.
3. **Select risk tier** (by risk, uncertainty, reversibility, and verification cost—not file count):
   - **Quick**: local, reversible, single focused check. Keep overhead minimal.
   - **Standard**: multi-step change, regression surface, or controlled comparison.
   - **Extended**: ambiguous, cross-module/cross-session, high-risk, or multi-agent work. Split independent deliverables into numbered workstreams with explicit gates.
4. **Pick one playbook** from the router below, read only that file, and copy its concrete steps into the live step checklist.

## Playbook Router

Read only the single matching file under `playbooks/`:

| Task Type | Playbook | Routes to Sub-Skill |
|---|---|---|
| Read-only code, architecture, or root-cause analysis | [investigate.md](playbooks/investigate.md) | — |
| Reproduce, root-cause, fix, and verify a defect | [bug-fix.md](playbooks/bug-fix.md) | — |
| New behavior, module change, or safe refactor | [feature.md](playbooks/feature.md) | — |
| Benchmark, speedup, accuracy, or A/B optimization loop | [experiment.md](playbooks/experiment.md) | [verify-numbers](../verify-numbers/SKILL.md) |
| Pre-merge / pre-review diff & CI readiness gate | [pre-submit.md](playbooks/pre-submit.md) | [interrogate](../interrogate/SKILL.md) |
| Multi-workstream, parallel, or cross-session task | [long-run.md](playbooks/long-run.md) | [handoff](../handoff/SKILL.md) |

All sibling sub-skills (`verify-numbers`, `interrogate`, `handoff`, `retro`, `rsi`) also work standalone when invoked directly.

When the user requests iterative improvement or task tracking, follow the [RSI workflow](../rsi/SKILL.md) for the skill being exercised. Capture the initial task before measurement, then record verified outcomes, retries and costs when known. Re-run the same acceptance check after changes. Keep unverified outcomes pending and stop once the agreed acceptance checks pass.

## Core Principles (Apply When Triggered)

- **Inspect before theorizing**: read the actual code, config, or error before adopting a theory (including the user's hunch).
- **Minimal diff (`laziness`)**: bias toward deletion and the smallest coherent change; never slip in unused types, compatibility shims, or unrelated cleanups.
- **Build the lever**: for non-trivial edits, migrations, or checks, write a small rerunnable script/check instead of doing repetitive work by hand. A deterministic script beats fan-out.
- **Prototype empirical forks**: when a design choice can be settled cheaply by running a throwaway test or small prototype, run it instead of debating abstract plans.
- **Attack the premise**: after two failed fixes sharing one assumption, stop and test the assumption directly before writing fix #3.
- **Prove it works (fresh evidence)**: verify against the real target after the final relevant edit. Never substitute a weaker mock, different device/env, or "it compiles" unless equivalence is proven.
- **Guard the context window**: route bulk file sweeps, huge logs, or adversarial diff review to clean subagents; keep concise summaries in the main thread.

## Subagent Delegation

When spawning any subagent inside a playbook step:

1. Start its prompt with: `Read <abs-path-to-this-folder>/worker.md before anything else.`
2. Provide a self-contained brief: goal, exact scope/files/commits, acceptance bar, verification method, and required return format (`PASS` / `ISSUES` / `BLOCKED` + evidence).
3. Keep the acceptance bar strict and bounded—never ask a subagent to "improve anything else you notice".

## Completion & Reporting

Before claiming done:

1. Reconcile original goal, actual diff, and fresh post-edit verification.
2. State explicitly: outcome, key changes, exact checks run with results, and any unverified dimensions or limitations.
3. End implementation work with an honest status: `COMPLETE` (every mandatory acceptance criterion verified), `PARTIAL`, or `BLOCKED`.
4. For `Standard`/`Extended` tasks where concrete friction occurred (repeated retries, user corrections, or stale skill/playbook guidance), add one short line at the end offering `/retro`; skip for clean runs or `Quick` tasks.
