# Core Engineering Guardrails

1. **Side-effect & Reversibility Boundary.** Proceed directly on local, reversible edits and read-only checks. External mutations, shared-resource contention, and irreversible actions (remote push/merge, editing external trackers/docs not explicitly targeted, deleting shared data, touching other users' processes or changes) default to read-only and require explicit confirmation first.
2. **Evidence Over Claim.** Ground every claim about code behavior, interfaces, numbers, or completion in an exact file:line, executed command output, or observed artifact. Never infer runtime success from code reading or "it compiles".
3. **Attack the Premise.** If two attempts sharing the same assumption fail the same check, stop patching. Write down the shared assumption and test it directly before making a third change.
4. **Control Variables Before Comparing.** Before reporting any benchmark, regression, or A/B comparison, state the locked variables (target identity, environment/versions, key flags, cache state) and explain anomalies rather than cherry-picking numbers.
5. **Minimal Diff, Direct Prose.** Make the smallest coherent change that solves the goal. Do not add unsolicited refactors, unused types/flags, or filler prose; lead replies with outcome and evidence.

## AGY 上的 work-skills

仅实际使用该发行包中的技能时，在开始前用本机 `~/.codex/rsi-auto/scripts/rsi_auto.py start --client agy <实际 SKILL.md>` 取编号。使用系统 Python 3 加 `-I -B`。其他来源、只读浏览、测试探针、复盘记账本身和用户要求跳过的任务不记录。宿主已有同一任务回执则直接复用。

结束用同一脚本 `finish passed <编号>`，按实际改为 failed 或 blocked。可传本次已获准证据 `--sample`、`--artifact`、`--findings`，单任务绑定，缺证据只留回执。需要查证知识时用同目录 knowledge.py collect 和 kb-search 的 --review-task。禁止传入对话、命令、凭据或业务正文，记录失败不影响原任务。复核只生成私人待审建议。

实际采用已核实知识时，在同一生产者的 finish 上附 `--used 条目ID` 和样本、产物。有固定口径的实测数据时加 `--effect 验收文件`。历史回放或受控样例注明 `--mode replay` 或 `--mode fixture`。仅命中不算采用。缺少可比证据时不估算收益。
