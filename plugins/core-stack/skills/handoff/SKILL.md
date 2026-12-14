---
name: handoff
description: >-
  Compress a long or interrupted session into a compact, self-contained resume
  snapshot so a fresh session (or another agent) can continue in seconds without
  losing facts, state, or open items. Use when invoking /handoff, pausing work,
  yielding a shared environment, or before starting a fresh chat.
---

# Handoff

Turn in-flight work into a tight, zero-fluff state snapshot that lets a clean session resume immediately without rereading a 100-turn transcript.

## When to Capture

- Conversation is long and context quality is degrading
- Work must pause mid-flight (end of day, shared machine needed by someone else, waiting on external CI/review)
- Switching tools, machines, or handing a branch to another session

## Steps

1. **Inspect live ground truth** (do not write from memory): check current `git status -sb`, branch/HEAD commit SHA, modified files, running background jobs/processes, and latest fresh test/command output.
2. **Cleanup check**: if pausing because a shared resource must be yielded, confirm any temporary processes/services owned by this task are cleanly stopped (never touch others' processes).
3. **Write the snapshot**: output in chat AND optionally save to a concise file if the user asks or the task is Extended (e.g. `.handoff/<date>-<slug>.md` or scratch dir—never commit temporary handoff files unless requested).

## Snapshot Template (Keep Under 50 Lines)

```markdown
# Handoff: <short task title>

- **Goal & Done Bar:** <1-2 lines: exact observable outcome + acceptance check>
- **Workspace State:** repo/path, branch, HEAD SHA, uncommitted files (clean/dirty), container/host/env if relevant
- **Verified Facts (Evidence-Backed):**
  - <fact + exact file:line or command result>
- **Ruled-Out / Invalidated Assumptions:**
  - <what already failed and why, so the next session never repeats it>
- **Open Items (In Order):**
  1. [ ] <next concrete action>
  2. [ ] <remaining unverified dimension or blocker>
- **Exact Resume Command / Entry Point:**
  `<single copy-pasteable command or first step to resume>`
```

## Rules

- Distinguish **verified facts** from **unverified hypotheses** explicitly.
- Never paste raw logs; link to saved log/artifact paths instead.
- Never include secrets, tokens, or private keys in saved handoff files.
