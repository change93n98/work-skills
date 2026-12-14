# Playbook: Long-Run & Multi-Workstream

Use for Extended tasks spanning multiple deliverables, parallel subagents, external dependencies, or risk of session interruption.

## Steps

1. **Split into workstreams**: if the request has multiple independently verifiable outcomes, list numbered workstreams with explicit goal, dependencies/gates, acceptance criteria, and verification commands.
2. **Isolate parallel work**: assign independent read-only sweeps or non-overlapping slices to parallel subagents (or `run_workflow` for structured fan-out). Never let two writers edit the same file or checkout concurrently; use isolated workspaces/branches when writing in parallel.
3. **Enforce worker discipline**: start every subagent prompt with `Read <abs-path-to-change-mode>/worker.md before anything else.` and keep main-thread state limited to concise summaries and verified gates.
4. **Protect against context bloat & interruption**: whenever the session grows long, a shared resource must be yielded, or work pauses mid-flight, invoke [handoff](../../handoff/SKILL.md) to write a clean resume snapshot before stopping.
5. **Final reconciliation**: verify every workstream's fresh evidence separately, resolve cross-workstream gates, and report overall `COMPLETE`, `PARTIAL`, or `BLOCKED`.
