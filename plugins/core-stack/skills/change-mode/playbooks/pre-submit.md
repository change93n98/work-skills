# Playbook: Pre-Submit Quality Gate

Use before pushing to a remote, opening a PR/CL, requesting code review, or merging a change.

## Steps

1. **Define exact scope**: identify the merge base, branch commits, and uncommitted changes included in the submission.
2. **Run local deterministic gates**: run repository-native checks first—formatting, pre-commit/lint, typecheck, build, and focused/regression tests. If the target branch has moved, check cleanly whether rebasing onto latest base causes conflicts or regressions (without force-pushing).
3. **Run adversarial diff review**: invoke [interrogate](../../interrogate/SKILL.md) with a clean independent subagent to challenge the diff for real bugs, missing includes/imports, unused changes, or cross-module blast radius.
4. **Resolve proven findings only**: fix verified issues, rerun affected checks after the final edit, and explicitly list any dismissed noise or unverified dimensions.
5. **Prepare concise handoff/PR summary**: summarize `Why`, `What changed`, `Blast radius`, and exact `Verification` evidence; pause for explicit confirmation before any remote push or merge.
