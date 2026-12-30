# 输入、证据与复核

事件可以附上已核实的短版本标识 `version`。不同版本分别提案与验收。自动整理采用[本机词表与归档策略](curation.md)，原始观察和操作组分开计数。

## 当前会话

由 Agent 从可见上下文提炼事实。下例中的值仅用于说明格式。对用户明确给出的会话导出也先在当前上下文中完成相同筛选。脚本接受事实包，不自动访问其他会话。

```json
{
  "schema": "learn-session/0.1",
  "tasks": [{
    "task": "job-a",
    "skill": "importer",
    "status": "passed",
    "events": [{
      "kind": "fix",
      "topic": "多行字段导入丢失",
      "scope": "带引号的分隔文本",
      "observation": "跨行字段被拆成两条记录，复现两次",
      "action": "改用支持引号和换行的解析器",
      "result": "复测输出包含两条完整记录",
      "verification": "保留双行字段与普通单行两个用例，逐字段对比结果",
      "boundary": "未验证混合编码",
      "evidence": "验收用例 2 的前后输出",
      "repeatable": true,
      "step": "导入前校验"
    }]
  }]
}
```

- 自定义任务用简短的 ASCII 标识。生产者填实际技能名。普通对话没有技能时可用 `general`，不得虚构仓库文件。状态为 `passed`、`failed` 或 `blocked`。子步骤的经验必须有独立验证。任务没有可用事件时传空列表。
- `fix`、`optimization` 和 `method` 生成知识草案。`repeatable` 默认关闭，开启并给出具体 `step` 时才同时产生可重复操作的技能建议。`manual`、`retry`、`failure`、`correction` 仅用于有证据的执行摩擦，附实际步骤、已验证做法和回归方法。未满足证据要求的记录待补证。所有事实字段只用简短单行文本，`evidence` 用用户能复核的观察位置或摘要，不放业务原文、路径或密钥。脚本不执行字段内容。
- 优化事件要额外提供 `"comparison":{"metric":"响应耗时","before":40,"after":25,"unit":"ms","direction":"lower","comparable":true}`。方向可用 `lower` 或 `higher`。只有相同口径、指标方向确实改善且验证明确时才建议沉淀。不能把未复测、只报占比或负优化写成优化成果。`manual` 和 `retry` 需显式确认 `repeatable` 为真，单次偶发情况保留待补证。
- 计算机不能自动看到某个聊天客户端的全部历史。Agent 负责从任务过程挑选和核对事实，程序负责限定范围、检索已授权账本、关联证据、分流、去重和构建复核包。仅凭最小回执无法还原成功做法，不得捏造。
- 仅向脚本传入已筛选的事实。`--input -` 从标准输入读入。`--input facts.json` 适用于已有的本机事实包。用 `task job-a` 选择其中一项，或使用 `session` 处理整组。

## 已跟踪的任务

```text
python -I -B scripts/learn.py task ID
python -I -B scripts/learn.py session --include ID1 --include ID2
python -I -B scripts/learn.py session --receipts completed.json
python -I -B scripts/learn.py task ID --receipts completed.json --findings ID=scan.json --review ID=review.json
```

- `--receipts` 只接受本次指定的收尾回执数组，每条至少有 task。技能与状态如有提供，必须和只读账本一致。`--include` 可重复指定本次会话的回执 ID。不自动选择最近若干次使用。`--state` 可明确指定另一个合法的本机 RSI 状态目录。只有本机实际存在的已结束回执才能按 ID 回放。跨设备应在原回执所在端运行，或提交脱敏事实包。
- 将事实补充到真实回执时，显式使用上述回执选择器和 `--input`。`task ID --input ...` 仅选择事实包中该任务；历史 auto 或 direct 任务请同时给出回执数组。用 `--findings` 附加 `skill-findings/0.1`，用 `--review` 附加 `skill-decisions/0.2`，每项用任务 ID 绑定。账本任务要求有相符的历史来源摘要；仅手工事实任务的发现报告以用户显式指定的配对为准。旧复核只接受在历史观察中有摘要的对应发现。不得根据报告中的路径继续打开其他文件。
- `--out` 指向新的私人输出目录；不同内容不覆盖现有结果。回执和知识提案库均以只读方式打开。`linked` 表示引用原有待审项，不重复排队。`draft` 是新草案，仍需检查库中同义内容。`held` 和 `deferred` 分别保留待补证与超出前三的建议。相同输入应复用结果；跨任务的近义去重和自动发布不属于本版本。
- 每个有入选建议的生产者单独生成 `rsi/技能名/`，内含发现、证据摘要、复核包和空白决策模板。审阅原始证据后用独立文件填写决策，再由 RSI 复核。证据摘要只作定位，不能自证真实。
