# 复核与飞书归档

启用了[归档策略](curation.md)时，先检查 `curation.actions`。新增只接受指定组的完整 ID，补充必须指向原文并通过单独的段落预览。原始成员仍用于证据追溯。

运行 `python scripts/rsi.py /learn archive --help` 查看独立的归档入口。也可在技能目录运行 `python -I -B scripts/learn.py archive --help`。

## 查重和分类

使用现有的 `~/.codex/kb-search/automation.json` 和 `sources.json`。没有归档配置仍可生成本机提案。新增以下字段时保留其他规则。示例地址仅说明格式，须换成同一私有知识空间内已核实的 Wiki 节点。`source` 是主来源名，别名表按采集证据的来源隔离。

```json
{
  "manual_aliases": {"garden": {"old-herbs": "herbs"}},
  "learn": {
    "source": "wiki",
    "space_id": "123",
    "parents": {
      "fix": "https://example.feishu.cn/wiki/Repairs",
      "method": "https://example.feishu.cn/wiki/Methods",
      "optimization": "https://example.feishu.cn/wiki/Benchmarks",
      "pending": "https://example.feishu.cn/wiki/Questions",
      "conflict": "https://example.feishu.cn/wiki/Conflicts",
      "verified": "https://example.feishu.cn/wiki/Verified",
      "retired": "https://example.feishu.cn/wiki/Retired"
    }
  }
}
```

先看原文、手册和版本，明确两个标识属于同一本手册才加映射。别名只能直接指向正式名。知识队列和 Learn 采用相同的别名表，历史回执、原 ID、出处和样本保留。去重不会把未知或不同软件版本合并。采集不足不能作为“库内不存在”的证据。

## 发布一次

1. 先看 proposals.md 和结构化结果，选择一项的完整 ID。回查目标目录和已有同义内容。对照冲突时应同时给出两方出处、适用版本、判别实验与尚缺证据。
2. 为读者编写精简的 DocxXML，先用 lark-doc 的创作与检查流程核实草稿。允许 title、p、h1 至 h3、ul、ol、li、b、a，引用只用同空间的 Wiki URL。不要放入命令正文、样本文件路径、鉴权信息或整份内部日志。未传草稿时使用本机候选字段生成初稿，必须审阅内容再发布。
3. 用下列命令准备计划。`--status verified` 只用于已核实的故障、方法或优化，缺口用 `pending`，冲突用 `conflict`。计划不写云端。向用户说明来源、状态、父目录和具体内容，只有授权范围明确时执行下一步。

```text
python scripts/rsi.py /learn archive plan --bundle 本地批次目录 --item 完整ID --status verified --basis "已核实对照条件和结果" --draft draft.xml --out plan.json
python scripts/rsi.py /learn archive publish --plan plan.json --pin 审核时得到的摘要 --execute
python scripts/rsi.py /learn archive status
```

4. 读取发布结果和修订号。系统按私有、关闭开放分享的空间和管理员配置的父节点限制范围，先比对标题与已有记录。相同计划重试会回读现有文档。标题相同而正文不同、正文已漂移、疑似重复或无法确认写入结果时不覆盖，不盲目再次创建。已创建但索引失败时，用同一计划重新验证和补索引。文档回读成功后按现行知识库规则核验增量更新。离线不发布。
5. 需要消解或撤回历史结论时，先核实新增证据，使用同一条目的原始批次和 `--previous 上次归档的Wiki地址`。传入带原记录链接和验证依据的新草稿，`--status resolved` 归到已验证，`--status retired` 归到已失效。采用追加式记录，不删除或静默覆盖原文。归档记录和本地提案分开管理。查阅时以最新有证据的结论为准。
6. 跨空间复制、同义词推测合并和覆盖他人的正文不属于该工具。跨机器操作先核对云端已有页面和本机归档记录。`KB_REVIEW_OFFLINE=1` 下只能生成草案。

## 让下一次复盘识别已经做过的改进

归档回执位于本机状态目录的 `learn/archive.sqlite3`。相同候选会带上已归档地址、状态及当时的修订号。状态仅代表历史记录，引用前仍应回读。别名映射保留旧提案 ID。待验证和冲突项目即使已归档，也不能当作已解决。

技能建议需要先经 RSI 分别复核、试验和发布。确认发布状态后，使用下面的独立入口记录采纳。

```text
python scripts/rsi.py learn feedback --bundle 本机学习批次 --target 实际技能目录 --package RSI版本包 --pin 已保存的发布摘要 --review 已核验的review.json --record
```

此入口不改动目标代码。它核对目标文件指纹、发行包、复核摘要、生产者和已通过的提案 ID，只有对应任务的建议才会被列入已采纳。遇到代码漂移或中断中的版本会拒绝记录。完成实际回滚后，用同一命令记录回退。已回退的建议可再次进入复盘。历史回执存放在本机 `learn/feedback.sqlite3`。新任务、其他技能和新增证据不会仅因标题相同就自动采纳。

## 归档标题与检索

经审核的实践页在索引时登记原提案标题摘要。它只用于当前目录中的精确短标题补查。在线查询必须再次验证可见性与修订，不能用旧标题绕过授权。旧计划或重建索引后，可用 `python scripts/rsi.py learn archive bind --plan plan.json --pin 已审核摘要 --bundle 原始批次 --execute` 重新核实已归档页并登记本机别名。只接受本机已有、仍为当前且已验证的归档回执，不写云端。

## 整库备份确认

开启整库备份后，在批准的空间归档时会依次检查页面修订号、索引和最新恢复点。已写入云端但尚未生成相符备份时，回执保留在核验阶段。请重试原计划，不要另建同名页。既有历史回执没有版本号时不能推断它们已经在备份中，按实际清单验证。

```text
python scripts/rsi.py learn backup --source wiki list
python scripts/rsi.py learn backup --source wiki sync --full
python scripts/rsi.py learn backup --source wiki check
python scripts/rsi.py learn backup --source wiki restore --out 新目录
```

独立恢复、回滚和定时条件见[整库备份](../../kb-search/references/space-backup.md)。
