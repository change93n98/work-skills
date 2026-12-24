---
name: retro
description: >-
  Post-task retrospective that audits session friction and proposes minimal,
  evidence-backed improvements to skills, scripts, checks, or rules without
  auto-editing. Use ONLY when the user explicitly invokes /retro or asks for a
  post-task retrospective to improve the agent setup or work-skills repo. Do not
  trigger automatically during ordinary tasks.
---

# Retro

Audit a completed task to improve the **agent's environment and skills**—not to patch application code or keep a session diary. Default mode is **read-only / propose-only**: never modify files, switch branches, commit, or push until the user explicitly approves.

## 1. Gather Evidence (Current Session or Target Log)

For a tracked skill, the [RSI task queue](../rsi/SKILL.md) can supply prior failures, retries and corrections. Check the source evidence before proposing a change. After an accepted change is actually deployed, record the verified adoption or later rollback separately from the proposal.

When the user requests a retrospective on an RSI review, use the supplied case IDs and verified sources. Keep unresolved cases explicit. Use the [RSI contract](../rsi/references/contract.md) for structured proposals, including a regression check. Reviewing a batch does not authorize applying its proposals.

Review the current session (or a user-specified `transcript.jsonl` / log path) for concrete friction:
- Repeated retries, dead ends, or wasted tool/context loops
- Explicit user corrections or preference clarifications that recur
- Stale, ambiguous, or missing instructions in a skill, playbook, or project `AGENTS.md`
- Missing deterministic checks, helper scripts, or navigation pointers

Skip one-off transient failures (network blips, upstream outages, one-time ad-hoc pivots). If no durable, evidence-backed improvement exists, stop and report **`NO_CHANGE`**.

## 2. Classify Using the Fix Hierarchy

Before proposing any edit, push each fix to the **highest deterministic layer** (never default to appending prose):

1. **Script / Lever / Tool** — turn repeatable multi-step commands or error-prone work into a small rerunnable script.
2. **Deterministic Check / Hook / Lint / Test** — make the mistake fail fast automatically with a clear error message.
3. **Domain Skill or Playbook** — fix stale commands, wrong paths, or missing verification steps in the specific skill (e.g. `gpu-infer-kit` or a `change-mode` playbook).
4. **Always-On Rule (`AGENTS.md`)** — **last resort**; only when cross-domain and recurring, and prefer tightening/replacing over growing length.

Audit for **subtraction** too: flag bloated, duplicated, or obsolete skill text that should be trimmed or deleted.

## 3. Present Proposals (Max 3, Ranked by Impact)

For each proposal, output:
- **ID & Impact** (`#1 HIGH`, `#2 MEDIUM`, …)
- **Observed Friction (Evidence)**: exact step, failed command, error, or user correction from this session
- **Target Layer & File**: exact path (project repo or `work-skills` repo)
- **Minimal Diff / Action**: exact replacement, deletion, or script addition (prefer replacing/pruning over appending)
- **Why Not Lower/Higher Layer**: 1 sentence justifying why prose is needed (if editing a skill/rule)

End by asking which proposal IDs to apply (or none).

## 4. Apply Only After Explicit Approval

When the user approves specific proposals targeting `work-skills`:
1. **Protect live symlinks**: `~/.gemini/config/plugins/*` symlinks directly to the `work-skills` working tree.
   - For small, approved edits: apply the exact approved diff directly, then show `git diff`.
   - For multi-file or experimental changes (or when the user asks to stage for review first): create an isolated `git worktree` branch (`retro/<YYYYMMDD>-<slug>`) outside the live working tree, apply there, validate, and show `git diff` before merging.
2. **Validate**: run `agy plugin validate <plugin-dir> --strict` for every touched plugin (plus any relevant script dry-run).
3. **Gate Git mutations**: never `git commit`, `git merge`, or `git push` unless the user explicitly confirms.

## Rules

- **Not a memory dump**: never record project trivia, ticket numbers, or one-off fixes into global skills or `AGENTS.md`.
- **Evidence or drop**: if you cannot cite a concrete failure/correction from the session, do not propose it.
- **Earn every line**: adding lines to an always-on rule or skill should be rare; deleting or sharpening existing lines is preferred.
