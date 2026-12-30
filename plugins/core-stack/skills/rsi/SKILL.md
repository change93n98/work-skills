---
name: rsi
description: 跨技能的证据复核、精简审计、消融实验、采纳跟踪与效果评估。用于改进技能仓库、评估规则价值和已授权的隔离试验或版本切换。普通执行与投资指标不触发。
---

# RSI · 1.5

先限定生产者、输入、版本、目标、独立判据和保护条件。在仓库或发行包根目录执行 `python -I -B scripts/rsi.py`，只读现役目录，报告写到本机私有目录。不得自动采集其他会话、上传材料、修改或发布技能。

## 按问题选择

- **文字和规则**　用 [reduce](references/reduce.md) 找出重复、可执行或可转知识的候选。按[消融协议](references/ablation.md)运行 `ablate`，控制工具、模型和样本。实际执行反例确认检查能拦错，再考虑移除解释。保护项不退化，字节数不代表 Token 收益。
- **执行与复盘**　依据[统一结果](references/results.md)和[任务反馈](references/workflow.md)关联样本、产物、已知失败和后续结论。[复用与对照](../learn/references/effects.md)分别统计实战、回放和样例。相同步骤按[合并规则](../learn/references/curation.md)去重，保留不同版本与反例。
- **证据复核**　按[通用协议](references/contract.md)核对来源。`review prepare` 生成模板，独立检查直接证据、冲突、适用版本和反例后用 `review finish`。不自动读取报告指向的文件。用户要求复盘时按 [retro](../retro/SKILL.md) 排序，最多三项，缺证据则待审。
- **验证与应用**　获准后按[隔离试验](references/trials.md)复跑基线、单项与组合，再做[跨技能验收](references/portfolio.md)。确认实际部署后才登记采纳。[发布和回滚](references/releases.md)、Git 操作与知识写入分别授权。
- **改进策略**　按[策略学习](references/policies.md)与[影响、成功率、成本](references/utility.md)固定预算和留出集。保护项失败、效果倒退或证据不足时暂停推广，保留原策略。
