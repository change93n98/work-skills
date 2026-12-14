# Playbook: Feature or Refactor

Use for adding new behavior, modifying module interfaces, or behavior-preserving structural changes.

## Steps

1. **Settle data shapes and boundaries first**: inspect callers, types, and module seams before writing logic. Prefer narrow interfaces hiding complexity; avoid bolting special cases onto existing branches.
2. **Settle empirical forks cheaply**: if an architectural or behavioral choice depends on observable runtime behavior, build a tiny throwaway prototype or probe to decide from evidence rather than debating abstract plans.
3. **Sequence vertical slices**: break multi-part work into small, independently verifiable slices (one coherent outcome per slice). Remove dead code or redundant layers before adding new logic.
4. **Implement minimal diff**: write the smallest clean change that meets the contract; do not leave unused types, debug scaffolding, or compatibility shims unless explicitly required.
5. **Verify & review**: run focused tests, build/lint, and adjacent regression checks on fresh post-edit state. Before submitting or merging significant changes, run [interrogate](../../interrogate/SKILL.md).
