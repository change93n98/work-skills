# Playbook: Experiment & Performance Loop

Use for performance optimization, accuracy comparisons, A/B evaluations, or scientific hillclimbing toward a measurable target.

## Steps

1. **Ground workload & freeze harness**: identify the real workload that exhibits the target metric. Build or select the measurement script, verify it can distinguish good vs bad cases, and freeze it before changing code.
2. **Lock variables & collect baseline**: invoke [verify-numbers](../../verify-numbers/SKILL.md) to declare the locked variable table (hardware, versions, flags, cache/warmup, input shape) and record a clean baseline.
3. **Define stop predicate**: set an explicit target metric and, for iterative hillclimbing, a minimum attempt/repeat floor so random variance or a warm cache cannot trigger a false win.
4. **Iterate one variable at a time**: formulate one hypothesis → make one isolated change → measure against the frozen harness → keep only verified wins (one clean commit per kept win) and revert or log failures. Never stack untested changes.
5. **Vet final numbers**: before reporting any speedup, regression, or parity claim, run the full checklist in [verify-numbers](../../verify-numbers/SKILL.md) and confirm correctness did not regress.
