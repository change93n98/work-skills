---
name: interrogate
description: >-
  Adversarial, evidence-only pre-submit review of a diff, branch, or technical
  conclusion. Runs repo checks and dispatches an independent subagent to try to
  break the change, keeping only findings proven by code or execution. Use when
  invoking /interrogate or vetting changes before push/PR/merge. Do not use for
  editing code unless the user asks to apply fixes.
---

# Interrogate

Skeptical pre-submit gate. Default mode is **read-only**: report proven findings without modifying files unless the user explicitly asks to fix them.

## 1. Frame Scope & Intent

1. Identify exact scope: user-specified files/commits, or the branch diff from merge base with the target branch through the working tree (`git diff <base>...HEAD` + uncommitted changes).
2. State the intended behavior in 1–2 sentences from the user's request and commits. If intent is ambiguous, clarify before reviewing.

## 2. Deterministic Local Checks First

Run cheap repository-native checks applicable to the touched files (skip only if unavailable, and report what was skipped):
- Formatter / linter / pre-commit on touched files
- Typecheck / compile / missing headers or imports
- Focused unit/regression tests covering the touched paths
- Dry-run check whether rebasing onto latest base branch introduces conflicts (read-only check; never force-push)

## 3. Independent Adversarial Subagent Pass

Spawn a clean independent subagent (`research` or isolated `self`) with no prior bias from your implementation thread. Start its prompt with `Read <abs-path-to-change-mode>/worker.md before anything else.` (if `worker.md` exists) and give it:
- The exact scope/diff and stated intent
- This explicit brief:
  > Try to break this change. Look specifically for: (a) behavioral bugs or regressions, (b) subtle edge cases or broken invariants, (c) cross-module / cross-caller blast radius, (d) unnecessary or dead edits (unused types, debug leftovers, unintended scope creep). **Every finding MUST be proven by an exact `file:line` trace or a real command/test run.** Do not report stylistic nitpicks or speculative "might fail" guesses.

## 4. Filter & Report

Keep **only** findings backed by concrete code-path proof or execution output. Return:
- **Verdict**: `READY` / `ISSUES FOUND` / `BLOCKED`
- **Deterministic checks**: table of command → pass/fail/skipped
- **Proven findings**: ordered by severity (`HIGH` / `MEDIUM`), each with `file:line`, reproduction or proof, and minimal fix direction
- **Dropped / unverified**: brief note of what was ruled out or could not be executed locally
