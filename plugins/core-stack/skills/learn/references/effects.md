# 任务跟踪与对照

日常使用沿用宿主已有的开始、结束回执。Agent 在同一次收尾里交付本次获准的证据。用户无需另开复盘任务，也不用手写验收文件。普通查询、技能使用、审核采纳和确认有效分别留痕。仅浏览文件、记账本身及隔离测试不登记到日常账本。

## 日常查看

在发行包或仓库根目录执行。用真实的技能名或任务编号替换示例值。

```text
python -I -B scripts/rsi.py effects report
python -I -B scripts/rsi.py effects report --skill example
python -I -B scripts/rsi.py /learn task auto-任务编号
python -I -B scripts/rsi.py /learn session --include auto-任务甲 --include auto-任务乙
```

- `activity` 按技能、来源、构建和技能修订汇总完成状态、耗时中位数、带观察的任务数、命中、实际采用、独立测量以及已知的重试和纠正。未知值保持空，任务总耗时可能包括等待、并行工作和人工确认，不能相加当作节省工时。
- `followups` 按采用的知识条目与修订、已登记生效的技能改进分别观察后续任务。一个任务可以涉及多条记录。总量以 `activity` 为准。旧版无结构化结果的回执和包自检不计入效果。
- `observed_pairs` 只在选中范围内寻找同生产者、同检查、同来源、同输入及相同验收产物的成功任务。列出版本或采用关系变化时的原始差值。相同产物仍可能出错，不能用此差值归因。没有这些证据时仍可查看活动汇总。
- `comparisons` 给出实测的对照和保护条件。正的时间差表示缩短，负值表示增加。`summaries` 在同一来源、目标、协议和版本路径内去重。`waiting` 表示仍缺基线。按 `--task` 查看候选时只引用已经绑定的基线。回放与实战分别计算。

## 核实知识复用

开始回执提示有反馈时，按生产者查询 `python -I -B scripts/rsi.py learn impact brief --skill example --task auto-任务编号`。其中 `references` 只提示曾用过的条目，仍需阅读原页确认适用性。已知条目可通过已配置的整库别名读取。一般问题先用普通检索。只向知识服务发送已获准的检索词。

```text
python -I -B plugins/core-stack/skills/kb-search/scripts/kb_search.py --source 空间别名 --reuse-item 条目ID --review-task auto-任务编号
python -I -B scripts/rsi_auto.py finish passed auto-任务编号 --sample input.dat --artifact result.json --used 条目ID
```

直达只允许原空间在线核验通过的原始文档。核对节点、对象、标题、修订和正文完整性。普通在线结果仅在对应唯一旧条目时给出 `reuse_item`。修订变化、权限异常或离线时停止直达，按原范围重新查证，离线引用明确注明快照。重复 `--used` 可以确认同一产物实际采用的多个方法。冲突、离线、待验证、同一任务新建的内容不能计作已验证复用。仅命中时省略该选项。

只有实际运用过的方法才能标记为已采用。采用本身不证明帮助。后续有证据再按[跨任务反馈](impact.md)给出有帮助、中性或有害的结论。知识提案、技能修改和发布继续分开审批。

## 有独立验收的任务

先固定检查项、正确答案、环境、计时起止、预热和轮数。区分 `live` 实战、`replay` 历史回放和 `fixture` 模拟样例。没有独立判据时只保留日常记录。重复执行仅限获准且可安全重复的只读检查，不自动重放任意命令、写入或生产操作。

生产者可以在已有验收脚本中使用 `plugins/core-stack/skills/learn/scripts/learn_effects.py` 的 `measure`。下面的 `check` 是调用方已审核的只读函数，返回与独立答案相同键集合的离散判断。保留的验证产物应与实际判定相符。由调用方在可信代码中传入路径、控制条件和判断依据。两侧分别调用，不能从导入的文件查找函数、命令或路径。

```python
import json
from learn_effects import measure

record = measure(
    check, task=task_id, skill=producer, mode="replay",
    sample=original, artifact=result_file, judge=frozen_judge,
    target="workflow", protocol="validate-v1", controls=controls,
    expected=answers, guards=quality_checks, repeats=7,
)
measurement_file.write_text(json.dumps(record, allow_nan=False), encoding="utf8")
```

回执的生产者、编号、来源、原始样本和产物必须一致。对照每侧使用独立的任务编号。若使用历史计时，在本地用相同协议导出实际记录。支持自动收尾、普通 `rsi.py end --effect` 及对已结束回执的补录。补录沿用已绑定的样本和产物，先登记真实应用，再封存对照。重复提交相同记录不增加次数。修正已封存测量需要新的任务编号。

```text
python -I -B scripts/rsi_auto.py finish passed auto-任务编号 --mode replay --sample input.dat --artifact result.json --effect acceptance.json
python -I -B scripts/rsi.py effects attach --task auto-任务编号 --sample input.dat --artifact result.json --effect acceptance.json
```

### skill-effect/1 字段

| 字段 | 含义 |
| --- | --- |
| schema、task、skill、mode | 固定为 `skill-effect/1` 及本次真实回执中的编号、生产者和来源 |
| target、role、protocol | 对照目标、角色，以及约定的阶段名和计量版本，短标识仅用小写字母、数字、点、下划线或连字符 |
| sample_sha256、artifact_sha256 | 两个独立非空文件的内容摘要 |
| controls_sha256、judge_sha256 | 固定控制项的规范摘要与预先冻结的独立判据文件摘要。环境、数据规模、缓存状态或验收逻辑变化要更新摘要 |
| expected、observed | 相同检查项到预期和实际分类的映射。键和值均为短标识。不能删掉失败项 |
| guards | 保护项标识到布尔值的非空映射，失败时保留反例 |
| times_ns | 同一阶段的 3 至 1001 个原始正整数纳秒数。不要重复填入单次计时 |

`role=auto` 自动找此前已结束的最近合格对照。固定实验可用 `before` 和 `after`。两侧技能、入口、来源、样本、协议、控制项、判据、预期、保护项集合和轮数一致。不同目标还有额外条件。

- `knowledge` 保持技能修订与构建一致，对照侧没有采用记录，候选侧有且仅有一条已核实的应用。确认其他条件未变。
- `skill` 对应同一项已采纳的技能版本变更，须有[部署记录](impact.md)，前后修订与登记相符，采用的知识相同。回滚后停止配对。
- `workflow` 用于已安装发行包的整体对照。两个构建不同且知识应用相同。结论限于所测阶段，不归功于其中某个单独改动。

每侧以中位数和中位绝对偏差衡量时间。波动范围取基线中位数的 5% 和两侧中位绝对偏差各两倍中的最大值。这是工程阈值，不能作统计显著性判断。分开统计修复项和新增项。新增错误、变慢、保护项失败和未完成的对照进入复核。保护失败、未完成或重复输入出现相互矛盾的结果不计入合计。汇总的时间差保留减速与波动范围内的数据，只有越过阈值且质量合格才记作提速。对照只能验证给定样本和计时范围，不能直接外推年化收益。

证据保存在本机 `~/.codex/rsi-state`。效果表保存版本、标识、摘要、错项摘要、计时统计和计数。对话、命令、正文、原始路径和凭据不进入效果表。离线实验用独立的 `--state`，例如 `python -I -B scripts/rsi.py effects --state 私有实验目录 report`。实验文件和个人账本留在仓库外。
