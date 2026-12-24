# 通用输入与审核契约

Python 3.10+，标准库。文件边界允许独立运行，生产者只需发出如下 UTF-8 JSON。不同领域自行定义核查条件。保留原始 ID，发现相同 ID 时先核对来源，不能悄悄覆盖。

```json
{
  "schema": "skill-findings/0.1",
  "skill": "build-check",
  "complete": true,
  "findings": [{
    "id": "build-17",
    "check": "missing-artifact",
    "subject": "output.bin",
    "scope": {"build": "17"},
    "evidence": [{"location": "job.log:92", "observation": "exit 0, file absent"}]
  }]
}
```

可选顶层 inputs 为 ID 到来源记录的映射。观察中若写 input_id，必须有对应记录。以 64 位小写十六进制 SHA256 作为 key 且存在 paths 时，--verify-files 复核第一条路径的字节哈希。不要将不可信文件中的路径当作读取授权。拒绝 complete 非 true、errors 非空或 stats.issues 与实际数量不符的批次。缺少完成证明时先核对范围。

## 资料与证据

- 可重复提供 --knowledge（递归检索 Markdown，排除隐藏目录、tools、node_modules）和 --source（单个 UTF-8 文本）。不自动联网或执行资料内容。目录须限定在可读、适合进入结果的本地资料内。检索默认使用 subject，也可用 --queries 指定按 ID 的词表，例如 `{"build-17":["output.bin","build 17"]}`。词项分别做不区分大小写的字面匹配，每词每文件取第一个匹配行，默认最多 3 个文件，--limit 可设 1 至 20。无命中不表示资料不存在。
- packet.json 保存原始证据、来源的 SHA256、行号、短摘录、可用的 version/source 和每词的命中列表。template.json 中 packet 指向该内容哈希，输入集或查询改变后必须重新核对。复核只处理本地文件，保持原件不变。若结果路径已有不同内容，换新的运行目录。
- 需要精确行为证据时，先由对应工具生成带唯一标识的实测记录，再显式用 --source 加入。判断以原件为准，命中列表只是定位索引。若数据受限，把缺口写入 limit。

## 复核记录

从模板复制得到新文件，保留 packet。decisions 的键与输入 ID 集合完全相同，每项必须填写 status、basis（已核实观察）、limit（证据边界）、next（下一步或保留理由）、references，可选 title。references 为 `[["build 17",0]]` 这样的列表，第二个值是该词在当前问题 matches 下从零开始的序号。引用索引必须能解析。根据原文件确认这些材料支持判断，脚本只验证结构和引用完整性。

- supported 代表本次观察有足够依据，可能是原判断得到了证实，不能等同于确认缺陷。
- partial 代表部分可核实，必须指出剩余范围。
- needs_evidence 保留待补证事项及最小实验。conflict 表示证据相互矛盾。
- no_change 表示没有依据修改，说明理由。supported、partial、conflict 至少引用一份已核实的材料。

proposals 可以为空。每条包含非空 ids 列表、impact、evidence、target、action、reason、test 字符串字段（ids 除外）。只引用本批次需跟进的问题。优先提出可测试的脚本或断言变更，写清文件、最小改动和保护反例。人工审核之前不自动采用提案。
