# Playbook: Bug Fix

Use for diagnosing and fixing a defect with reproducible before/after evidence.

## Steps

1. **Align reproduction first**: before forming a fix, capture the exact failing input, environment, flags, and observed symptom. Reproduce the failure on the current target; if it does not reproduce, stop and report rather than guessing.
2. **Isolate root cause**: trace from symptom to the first point the invariant breaks. Do not patch downstream symptoms with defensive guards unless that state is genuinely legitimate.
3. **Apply `Attack the Premise` on repeat failure**: if two fixes sharing one assumption fail the same check, stop patching, write down the shared assumption, and run a direct experiment to test it.
4. **Implement minimal fix + regression test**: make the smallest coherent change at the root cause. Add or update a focused test that fails before the fix and passes after when a practical test path exists.
5. **Verify against real target**: rerun the original reproducer and adjacent regression checks after the final edit. For risky or shared-module fixes, run [interrogate](../../interrogate/SKILL.md) before declaring `COMPLETE`.
