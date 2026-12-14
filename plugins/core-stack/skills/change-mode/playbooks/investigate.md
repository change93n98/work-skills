# Playbook: Investigate (Read-Only)

Use for questions about how a system works, why something behaves a certain way, or verifying technical facts before making changes. Do not edit tracked files.

## Steps

1. **Frame the question**: restate the exact question and what evidence would definitively answer it. Keep unverified hypotheses separate from observed facts.
2. **Trace primary sources**: inspect the actual code, config, git history, or runtime logs—not summaries or filenames alone. For broad sweeps or huge logs, delegate to a read-only `research` subagent with `worker.md`.
3. **Cross-check numerical or interface claims**: if answering about types, supported flags, stride/indexing math, or bandwidth/memory formulas, verify directly against the implementation or run a tiny check script.
4. **Report with evidence**: lead with the direct answer, cite exact `file:line` / commit / command output for every factual claim, clearly label inferences vs verified facts, and note what the record does not answer.
