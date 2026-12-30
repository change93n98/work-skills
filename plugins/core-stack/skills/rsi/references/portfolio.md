# 多技能复验

先列受影响的技能、固定输入、预期输出、允许偏差和保护条件。检查按生产者划分，通用工具的验证至少覆盖两类不同生产者。对单项技能直接指定该技能。保留正常输入、反例和证据不足的任务。没有真实样本时显示缺口。

## 绑定本次证据

按 [Learn 事实输入](../../learn/references/input.md) 的方式整理一个会话或单个任务。需要验证实际结果时，由 Agent 运行各领域的检查器，根据真实观测生成下面的本机小文件。每项检查必须有独立依据。不能以程序退出成功代替数值、语义或业务检查。

```json
{
  "schema":"learn-checks/1",
  "task":"job-a",
  "skill":"importer",
  "mode":"replay",
  "sample_sha256":"原始输入字节的摘要",
  "artifact_sha256":"验收产物字节的摘要",
  "checks":{"row-count":true,"rejected-malformed-input":true}
}
```

三个文件由命令分别指定，脚本只对样本和验收产物计算摘要。检查声明不能提供路径或命令。样本、产物和检查声明必须不同。账本任务还要与它原先的模式和摘要一致。单任务模式只接受该任务的附件。

```text
python scripts/rsi.py /learn session --input ../facts.json --sample job-a=../sample.csv --artifact job-a=../result.json --checks job-a=../checks.json --out ../batch
python scripts/rsi.py portfolio --bundle ../batch --bundle ../other --require importer --require exporter --min-skills 2
```

多项任务可重复三组参数，每组用对应任务 ID。只有真实历史资料的复核用 `replay`。合成样例用 `fixture`，即便在真实硬件上执行也要与历史任务分开。保护项失败时暂缓当前案例的推广，保留待复核依据。命令核对摘要和检查声明，证据本身由验收者核实。

## 读取结果

- 每个生产者有独立的 `regressions/<技能名>.json`，包括验收条件及待补证边界。优先建议总数最多三条。同一优先级内优先轮到不同生产者。没有实际建议的技能不虚构修改。
- `portfolio` 动态列出当前仓库的技能。相同输入只计一次，重复导入不能提升覆盖数。同一技能同一输入既有通过也有失败时，保留复核信号。缺少指定技能、独立输入或覆盖数时退出 1，输入不合法时退出 2。空白回执、受控样例和安装检查不计入历史验证。
- 需要附带实战证据时，传入 `--impact-state` 指向已有 [跨任务反馈](../../learn/references/impact.md) 的本机状态根。它按版本和指标列出后续实测记录。历史回放不会进入生产效果。负面反馈优先复核。通过本检查不会自动发布。
