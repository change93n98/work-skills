# Core Engineering Guardrails

1. **Side-effect & Reversibility Boundary.** Proceed directly on local, reversible edits and read-only checks. External mutations, shared-resource contention, and irreversible actions (remote push/merge, editing external trackers/docs not explicitly targeted, deleting shared data, touching other users' processes or changes) default to read-only and require explicit confirmation first.
2. **Evidence Over Claim.** Ground every claim about code behavior, interfaces, numbers, or completion in an exact file:line, executed command output, or observed artifact. Never infer runtime success from code reading or "it compiles".
3. **Attack the Premise.** If two attempts sharing the same assumption fail the same check, stop patching. Write down the shared assumption and test it directly before making a third change.
4. **Control Variables Before Comparing.** Before reporting any benchmark, regression, or A/B comparison, state the locked variables (target identity, environment/versions, key flags, cache state) and explain anomalies rather than cherry-picking numbers.
5. **Minimal Diff, Direct Prose.** Make the smallest coherent change that solves the goal. Do not add unsolicited refactors, unused types/flags, or filler prose; lead replies with outcome and evidence.
