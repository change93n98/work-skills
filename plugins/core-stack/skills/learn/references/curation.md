# 知识查重、语义归档与提案合并

先把当前会话或指定任务转换成[已核对的事实](input.md)。原始知识观察与待执行操作分开保留。规则只推荐位置和操作，不能自动写入知识库或发布代码。

## 私人配置

在 `~/.codex/kb-search/learn-policy.json` 保存词表和分类规则。父目录沿用[知识归档](archive.md)的配置，专题入口沿用[双向引用](topics.md)的映射。个人空间地址、业务别名、样本内容与密钥均留在仓库外。

```json
{
  "schema":"learn-policy/1",
  "space_id":"123",
  "concepts":{
    "water":["浇水","灌溉","irrigation"],
    "roots":["根须","根系","roots"]
  },
  "routes":{
    "watering":{"title":"根系浇水的两个对照","all":["water","roots"],"bucket":"method","combine":true}
  },
  "steps":{
    "monitor":{"title":"合并采样与读数检查","aliases":["读取水位","检查传感器"]}
  }
}
```

- concepts 是人工确认的词组与同义表达。每个分类至少匹配两个不同概念。先看标题，再结合观察与实际做法。英文按单词边界匹配，重叠词组优先采用较长表达。规则同时命中时按标题证据和必要概念数选择，同分留待复核。没有使用远程模型或上传证据。
- bucket 指向配置中的 fix、method 或 optimization 目录。没有命中规则时保留原类别。待验证、冲突、已撤回和受控样例不能因命中词表被提升为已验证。
- 查重范围是选定空间中三个实战目录的文档元数据和本机已核实的处理记录。以同一内容摘要和修订确定复用。标题一致或概念一致时只建议补充，需核查新增证据。目录不可用、多个目标、已归档版本发生变化或适用版本不同都需要人工确认。标题和词组无法穷尽所有语义，发布前仍需回读。没有可信目录时不会推断页面缺失。
- combine 允许将同类实践方法归在一篇。不同输入和反例分别保留，不对不同条件下的指标求平均。仅有同一技能或同一专题不能触发合并。版本、来源模式不同的观察分开处理。
- steps 使用经审核的步骤别名，同一生产者、优先级、技能修订、适用版本和证据类别一致才可合并。每个原任务的 ID、验证条件和证据仍然可查。已采纳记录优先排除后再选前三项。

## 执行顺序

日常使用 `/learn` 或 `/learn task 任务描述`。默认个人状态使用本机策略和加密快照目录。独立回放传入 `--policy 文件 --case-index 文件`，按需加 `--map 文件`。使用 `--no-policy` 停用整理。独立状态默认不读取用户账本或个人映射。

```text
python scripts/rsi.py /learn session --input ../facts.json --out ../batch
python scripts/rsi.py /learn task job-a --input ../facts.json --out ../one
```

`proposals.json` 中 knowledge 是原观察，curation.actions 是操作组。counts.knowledge_actions 只统计建议新增与补充。每项的 members、claims 和 tasks 保留归属。指定任务只读取被选中的事件与附件。运行时不会执行证据中的指令。

| 决策 | 下一步 |
|---|---|
| create | 以组 ID 按 archive plan 创建计划。多条合并必须提供逐项解释的审核稿。确认私有空间、父目录、正文和依据后单独授权发布。 |
| supplement | 回读原页，选出未重复的增量，使用下方段落计划。严禁给同一条目再建同名页。 |
| reuse | 保留引用。核对修订和适用范围后按需复用。 |
| review | 先处理冲突、版本差异、目录缺失或歧义。未知项不能作为成功修复。 |

补充页面使用与 [links](topics.md) 相同的受控请求，必须给出原页、标题、说明和新的专题链接。每个目标只匹配一个补充组。计划绑定本批复盘摘要和目标修订。只追加末尾段落，已有的链接跳过，无新增链接时不建立虚假回执。以下命令适用于已审阅的批次。

```text
python scripts/rsi.py learn links plan --bundle ../batch --request ../edits.json --plan ../links.json
python scripts/rsi.py learn links check --bundle ../batch --plan ../links.json --pin APPROVED_DIGEST
python scripts/rsi.py learn links apply --bundle ../batch --plan ../links.json --pin APPROVED_DIGEST --execute
```

计划仅写本机。apply 需要针对本批内容的明确授权。恢复使用相同批次、映射和摘要。回滚先用 undo 预览，单独批准后再用 --execute。只有写后回读、索引和已启用的备份核实成功，才会登记成员处理记录。回退本批追加时撤销对应复用标记，保护原页和其他作者的修改。

## 不连云端的测试目录

```json
{
  "schema":"learn-catalog/1","space_id":"123","seq":1,
  "pages":[{"url":"https://example.feishu.cn/wiki/Plant","title":"灌溉与根系","bucket":"method","revision":"7","version":""}]
}
```

这里 seq 是快照序号，revision 是文档修订，version 是资料的适用版本。测试目录只供离线建议，不授予发布权限。不同设备上的真实使用记录与后续收益仍保存在各自的任务账本中。
