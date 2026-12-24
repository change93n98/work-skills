# V0.5 用反馈改进 RSI 的复核顺序

目标是把有限的复核名额用在更有价值的候选上。生产者决定什么算“成功”，RSI 只改变检查顺序。所有候选和证据仍然保留。每个批次都将原优先级最高项和显式 pinned 项留在预算内，放不下则报错。试验不能修改原有评分器、批准条件、回滚检测或用户配置。

## 1. 先确定目标与评价口径

确定一个技能、一种任务范围、一个可核实的目标和固定名额。先写清目标、反例和风险，例如“前 3 项中有多少后来获得完整证据”。证据齐全不代表有错误，也不代表修复收益。重要程度、耗时、人工成本等应按业务再检查，不能用命中数替代。优先级为非负数，越高越优先，平手按 ID。不要混合不同任务范围、不同预算和标签定义。不要只标注已选中的候选。

### 从完整 V0.2 复核单采集

在本技能目录运行。每一组 --batch 后依次传入独立来源组名、packet.json 与 review.json。可以重复该选项。原始 finding 必须带数值 priority，若生产者未提供应先定义可重复的基线。capture 验证复核单与证据包，生成最小化的反馈，不收集正文、设备名或路径字段。默认目标为 review-supported-v1，只有 supported 计一次完整证据。其他状态在此指标下计零，不能解释为误报。

```bash
python scripts/policy.py capture --batch run-A a/packet.json a/review.json --batch run-B b/packet.json b/review.json --scope build-v1 --budget 3 --out dev.json
```

### 由领域工具提供其他反馈

也可以直接生成如下格式。每个 batch 使用稳定的唯一 ID。同一实验的切片、重导出和多个视图使用相同的 group，例如原始输入内容哈希。各批次须有完整的布尔 outcomes，未知结果保留在待补证队列，不要强行填 false。输入来源、查证方式和标签含义由领域适配器单独留档。

```json
{
  "schema":"review-history/0.5",
  "skill":"build-check",
  "scope":"ci-build-v1",
  "objective":"confirmed-failure-v1",
  "budget":2,
  "batches":[{
    "batch":"build-17-results",
    "group":"build-17",
    "items":[
      {"id":"a","check":"test","priority":9,"pinned":true},
      {"id":"b","check":"lint","priority":6,"context":"release","size":2},
      {"id":"c","check":"missing","priority":4,"context":"release","size":1}
    ],
    "outcomes":{"a":true,"b":false,"c":true}
  }]
}
```

排序仅读取 id、check、priority、可选的 context（事前已知的粗分类）、size（正整数规模）和 pinned。保持训练与调用字段同义。不要把结论、未来证据、项目路径、单次实验 ID 编成特征。ID 仅用于对齐与平手排序。规模按 2 的幂划档，64 以上共用一档。每类历史命中率先在独立组内取均值，每组权重相等，加一个成功、一个失败作平滑。未见组合按 0.5 处理。

## 2. 学习、冻结和留出验证

```bash
python scripts/policy.py learn dev.json --out plan.json
python scripts/policy.py evaluate holdout.json --plan plan.json --pin PLAN_PIN --out evaluation.json
```

- learn 仅用开发集。逐次留出一整个 group，比较原排序、按 check 的命中率、加上下文或规模、同时考虑三者、优先覆盖不同 check。每轮只拿其余组拟合。先比同预算命中增量，再比退步批次数，最后按固定候选顺序打破平局。没有正增量即保留原策略。
- 把输出的计划校验码独立记录为 PLAN_PIN。冻结之后才能看验证集。evaluate 校验计划，不允许与训练或上代已用的 group 或 batch 重叠。仅使用独立最终验证集一次做晋级决定，子集和异版本重放仅供诊断。看过失败案例后要重新收集验证材料。校验码用于发现漂移，不能证明身份。
- 默认最低条件为验证中至少 5 个具备排序空间的独立组，至少 2 组改善，无单批退步。输出 no_change、needs_evidence、rejected 或 ready_for_review。命令成功只表示评分完成。必须读取 state、逐批 before/after、指标和副作用，不得只报开发集。原本就能审完的批次不能用来证明排序更好。

## 3. 审核后使用与下一轮

只有经用户选择的、来自受信任本地来源的 ready_for_review 结果可作为 --policy。只读预览和实际复核分别运行下列入口。参数必须匹配当时的适用范围与目标。新输入仍用 V0.2 的 skill-findings/0.1，特征放在每个 finding 顶层。

```bash
python scripts/policy.py rank findings.json --policy evaluation.json --objective review-supported-v1 --scope build-v1 --out queue.json
python scripts/rsi.py prepare findings.json --policy evaluation.json --objective review-supported-v1 --scope build-v1 --out review-run
```

输出中的 recommended 表示建议先看的项目，order 是完整顺序。复核包保留排序依据和全部 ID；finish 仍检查逐项决定。省略 --policy 即回到原输入流程。领域自定义指标应按原规则重新测量，不能擅自替换为 supported。

下一轮在全新、完整标注的批次上运行 `learn next-dev.json --incumbent evaluation.json --out next-plan.json`，再用另一批新资料验证。比较对象换为已经选用的上代策略。所有代的已用来源和批次都会保留摘要，避免循环复用。技能代码升级仍走隔离试验和本地发布流程。
