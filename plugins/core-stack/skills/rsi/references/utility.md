# V0.6 多目标复核

给定相同名额，从待查问题中选出一组兼顾影响、解决概率和工作量的候选。各技能自行定义可相加的影响单位、正成本单位和解决标准。选项的收益不可重复计算，重叠事项应先合并。目标是选择集合，集合内保持原顺序。保留全部原始条目。

## 1. 历史数据

先写下验收口径和实验计划，再查看验证结果。每个批次的 items 只放决策前能得到的特征。将结果证据和成本记录另行保存。示意格式如下。

```json
{
  "schema":"review-value-history/0.6",
  "skill":"build-check","objective":"verified-repair","scope":"daily-v1",
  "measurement":"observed","budget":2,
  "impact_unit":"blocked-jobs","cost_unit":"minutes",
  "impact_floor":0.95,"cost_weight":0.15,
  "batches":[{
    "batch":"build-103-report","group":"build-103",
    "items":[
      {"id":"a","priority":10,"check":"package","impact":10,"estimated_cost":15,"pinned":true},
      {"id":"b","priority":9,"check":"test","impact":9,"estimated_cost":8},
      {"id":"c","priority":8.5,"check":"lint","impact":8.5,"estimated_cost":3}
    ],
    "outcomes":{
      "a":{"resolved":true,"actual_cost":20},
      "b":{"resolved":false,"actual_cost":12},
      "c":{"resolved":true,"actual_cost":4}
    }
  }]
}
```

- priority 定义旧排序，impact 是可比较且可相加的实际影响。没有单独优先级时可填相同数值。影响和两种成本均须为有限正数。estimated_cost 是事前估计，actual_cost 包括失败的消耗。不能把事后工时偷放进估计字段。可加 V0.5 的 context、size、pinned。
- resolved 应由事先确定的验证方法给出。记录处理失败才可记 false。没有尝试或结果不完整时不能记 false。若只有入选项有结果，先做适当的补测或单列未覆盖数据，不直接训练。证据齐全不能替代真正的解决标签。
- measurement 取 observed（实际开展并观测）、replay（历史重放）或 proxy（替代指标）。后两类禁止启用。任务范围、测量方式、预算、目标、单位和权重不能跨阶段变更。切片和重导出必须用同一 group，每个 batch 唯一。每批名额由 budget 指定。保护最高优先级和所有置顶项。

## 2. 选择和验收

对每项估计解决率。按检查类型，以及包含上下文、规模或二者的组合分桶。每个来源组贡献一次组内平均值，加入一次成功和一次失败平滑。未见组合先回退到检查类型，再回退到全局频率。无数据时为 0.5。输入标签影响训练，不能影响当前批次选项特征。

完整枚举同名额组合，超过 100,000 个组合时停止并要求缩小为有独立意义的批次。保留原第一项和置顶项。组合影响至少是原组合的 impact_floor 倍，预计成本不高于原组合。最大化以下分值：

```text
Σ(影响 × 预测解决率) / 原组合影响 − 成本系数 × Σ预计成本 / 原组合预计成本
```

比较四种分桶、三个候选成本系数（0.05、0.15、0.30）。开发集按独立来源整组交叉验证。评估统一使用预先约定的 cost_weight，以实际解决的影响和实际成本代入。分母仍为原组合影响和事前估计成本。优先满足保护条件，再比具备选择空间的组均净增益，平手优先更小的系数和更简单的分桶。累计影响仅在相同单位和非重叠范围内有意义。跨窗口看平均值和逐个明细。

```bash
python scripts/utility.py learn dev.json --out plan.json
python scripts/utility.py evaluate holdout.json --plan plan.json --pin PLAN_PIN --out evaluation.json
```

分别保存计划摘要与结果，检查 state、reasons 和逐批对比。只用独立验证组判断晋级。任何单批解决数、已解决影响或净值下降，或者总实际成本上升都会阻止晋级。另要求开发集有安全正收益、验证净收益为正、至少 5 个可选择的独立组且 2 个组改善。复用旧实验材料须标为 replay，即使有正收益也不允许启用。不要从本地哈希推导数据真实性或授权。

## 3. 获批后使用

只有已审阅的 observed + ready_for_review 策略才能预览或用于复核。使用通用 skill-findings/0.1 输入，顶层增加 impact_unit、cost_unit，各 finding 增加 impact、estimated_cost 和上面定义的事前特征。输入若提供了额外的预算和范围字段，必须与策略一致。不得包含实际成本或解决标签。

```bash
python scripts/utility.py rank findings.json --policy evaluation.json --objective verified-repair --scope daily-v1 --out selection.json
python scripts/rsi.py prepare findings.json --policy evaluation.json --objective verified-repair --scope daily-v1 --out review-run
```

estimates 中逐项保留预计成功率、影响、成本和得分。推荐清单的总收益需结合约束看，不能只取单项得分最高的几个。省略 --policy 恢复普通复核。下一轮可将已采用的 evaluation.json 传给 learn --incumbent，使用未进入前代训练或验证的新来源与新批次。工具升级与启用某个策略分开。
