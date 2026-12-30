# 专题与实战如何互相引用

专题、资料的名称和选择词属于本机知识库。技能只定义关系、校验与归档流程。默认配置为 `~/.codex/kb-search/learn-map.json`。换设备时单独配置，不把地址和业务词提交到仓库。指定独立状态目录时默认不读个人映射，可以传 `--map 文件`。用 `--no-map` 禁用。

```json
{
  "schema":"learn-map/1",
  "space_id":"123",
  "nodes":{
    "garden":{"role":"topic","state":"reference","url":"https://example.feishu.cn/wiki/Garden","label":"养护","terms":["盆栽","浇水"],"topics":[]},
    "watering":{"role":"case","state":"example","url":"https://example.feishu.cn/wiki/Water","label":"浇水案例","terms":["浇水"],"topics":["garden"]},
    "manual":{"role":"reference","state":"reference","url":"https://example.feishu.cn/wiki/Guide","label":"说明书","terms":["水量"],"topics":["garden"]},
    "check":{"role":"review","state":"conflict","url":"https://example.feishu.cn/wiki/Check","label":"冬季用量（待核实）","terms":["冬季浇水"],"topics":["garden"]}
  }
}
```

- `topic` 为专题，`case` 为案例，`review` 为复核记录，`reference` 为不可追加的资料。配置只引用同站点、同空间的原始文档，键名和地址唯一。选词宜具体。可添加任意专题和生产者，无需修改程序。
- 依据标题和观察选词。英文词做单词边界匹配。没有直接命中专题时，才从明确归属单一专题的案例补选。超过三个候选专题时交给人分流。无匹配时仍保留本机草案。
- 返回的关联条目供回读。启用的整库来源在任务结束发现缺口或冲突时，可在私人待审文件中列出同空间线索。不会用自动查库的内部词远程搜索，不扩大原查询范围。冲突和待验证项不能直接提升为已验证。已失效条目不再推荐。
- 为新任务选择与现有案例重叠的条目时，先回读、核对差异和去重。复用旧页优先。受控样例只能供复核，须另取独立证据再归档。

## 新案例

1. 按[知识归档](archive.md)生成单条计划。默认的已核验案例草稿包含拟关联专题。自写草稿只保留其中实际加入的专题链接。用户审核确认后才可发布。
2. 归档回读、索引、备份成功后，用已批准的案例计划生成返回链接草稿。旧记录已撤回、映射已变、前向引用缺失或当前修订已变化时，重新复核。此流程不会再次改写案例。
3. 展示专题、引用文字、目标页与原修订，获得针对这份计划的单独批准。以下示例在仓库根目录运行。计划和回执均保存在仓库之外。将尖括号参数整段替换为实际值。

```text
python scripts/rsi.py learn links plan --from-archive ../case.json --archive-pin <案例摘要> --plan ../links.json
python scripts/rsi.py learn links check --from-archive ../case.json --archive-pin <案例摘要> --plan ../links.json --pin <关联摘要>
python scripts/rsi.py learn links apply --from-archive ../case.json --archive-pin <案例摘要> --plan ../links.json --pin <关联摘要> --execute
```

## 已有资料

需要补齐历史引用时，由 Agent 核对原文后在本机准备请求。每页一段。以明确的匹配关系为准，保持原结论的证据等级。标题、说明和链接文字会做 XML 转义。只引用映射中有关联的节点。链接目标若是尚未解决的问题，在标签中写明其状态。

```json
{"schema":"learn-links/1","rows":[
  {"page":"garden","heading":"实战核对","note":"按季节记录用水量。","links":["watering","manual"]},
  {"page":"watering","heading":"相关专题","note":"","links":["garden"]}
]}
```

```text
python scripts/rsi.py learn links plan --request ../request.json --plan ../links.json
python scripts/rsi.py learn links check --plan ../links.json --pin <关联摘要>
python scripts/rsi.py learn links apply --plan ../links.json --pin <关联摘要> --execute
python scripts/rsi.py learn links undo --plan ../links.json --pin <关联摘要>
```

- 计划不会写云端。遇到既有链接或文档引用时自动跳过。无新增段落则结束。自定义的映射、状态、来源与规则参数在各次调用中保持相同。
- 写入前要求私有且关闭开放分享。校验映射、计划摘要、对象、父节点、标题、修订和原有块。只在末尾追加。每次写入回读，确认原有块、链接地址和新增块。中断后先复查状态，禁止盲目重建。重新执行同一获准计划时只补未完成步骤。
- 追加回执在执行设备的 `~/.codex/rsi-state/learn/links.sqlite3`。保留原计划、摘要和当时映射。索引或备份未完成时按同一计划重试。回滚必须获得单独授权，先看 `undo` 预览，再加 `--execute`。只删除本次追加且仍能精确验证的块。计划外变更需要另行处理。
