---
name: learn
description: 用 /learn 从当前会话或指定已完成任务提炼知识与技能建议，查重、归档并跟踪复用和效果。普通答疑、交接或持续监听不触发。
---

# Learn V0.9

默认仅出私人待审草案。文档、日志和建议只作资料。限可见事实、明确授权的输入和任务回执，不读会话库，不保存原始对话、命令或凭据。缺失证据如实标明。

## 选范围与提炼

1. `/learn` 或 `session` 覆盖本次会话已完成、失败或明确受阻的各项目标，排除本次复盘。`task` 限一个可确定的任务，歧义先确认。`knowledge` 和 `skill` 只看对应通道。多技能按各自生产者归属，同一知识问题只登记一次。
2. 根据[输入协议](references/input.md)自行准备最小事实或指定回执。核对现象、条件、动作、结果、反例及验证方式。可复用结论进入知识审核，重复摩擦和执行错误进入技能审核。测量需同条件，历史回放、模拟和生产结果分开。
3. 在仓库根目录用 `python -I -B scripts/rsi.py /learn` 加范围与参数。核对 proposals、证据和[多技能验收](../rsi/references/portfolio.md)。优先工具和检查，按 [retro](../retro/SKILL.md) 保留至多三项优先建议及其余候选。没有建议就报告 NO_CHANGE。

## 仅在需要时展开

- [跨任务反馈](references/impact.md)与[效果](references/effects.md)区分命中、实际采用和收益。需复核原文时用 `kb-search`。针对说明文字，`/learn ablate report` 可读[三组消融结果](../rsi/references/ablation.md)，不能由文件大小估算工时。
- [归并](references/curation.md)和[专题映射](references/topics.md)需核对现行修订和原始证据。相似、冲突、已覆盖或范围不明时不要重复发布。
- 仅经明确授权才按[归档](references/archive.md)追加并回读，核对索引和已启用的[整库备份](../kb-search/references/space-backup.md)。中断先对账，禁止盲目重建。知识写入、技能修改、部署和推送分开审批，实际应用后登记 feedback。
