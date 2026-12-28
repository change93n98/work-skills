# 跨任务反馈

## 使用方式

用户说“以前的经验有没有用”“这次改动效果如何”“复盘之后有没有变好”时，先按范围查看 `python scripts/rsi.py learn impact report`。可用 `--skill 名称` 或重复 `--task 编号` 收窄。`learn impact brief --skill 名称 --task 当前编号` 用本次实际技能内容摘要筛选适用的建议。项目配置、个人证据和报告留在本机。

任务收尾会将查库引用和已有归档回执做精确匹配。检索只表示看到了同版本来源。只有在任务中实际采用方法并有证据时才能确认复用。旧版、已失效、待验证、知识冲突、仅离线和同一任务产生的材料不能计为已确认的跨任务收益。先读正文核实方法和限制，不能把标题或摘要直接用作解决问题的证据。

```text
python scripts/rsi.py learn impact capture 已完成任务编号
python scripts/rsi.py learn impact use --record use.json --sample 原始样本 --artifact 验证文件
python scripts/rsi.py learn impact compare --record pair.json --sample 原始样本 --baseline before.json --candidate after.json
```

`--state` 可在 impact 后、操作名前指定独立测试账本。capture 仅重建显式列出的任务，重复执行不增加次数。先核对任务状态，再用 use 或 compare 写入经核实的结果。对用户要求的复盘，Agent 应根据可见事实生成这些最小记录，不让用户手写 JSON。没有必要的原始证据时留空，说明缺口。不得从附件中的路径自动读取其他文件。

## 复用记录

只对已结束的接收任务登记，必须在该任务下存在对应归档页的 URL 与相同修订。确认文件以 SHA-256 绑定，样本与验证文件不得相同。示意格式如下。

```json
{"schema":"learn-use/0.1","task":"task-b","item":"已归档的条目ID","revision":"3","kind":"observed","verdict":"helpful","applied":"用了原文中限定的核对顺序","validation":"阳性与反例均验证通过","sample_sha256":"原始样本摘要","artifact_sha256":"验证文件摘要"}
```

`applied` 表示采用但尚不能证明帮助。`helpful`、`neutral`、`harmful` 分别记录按检查标准有帮助、无改善、引入问题。任务成功不能代替这些判断。结论来自有证据的采用记录，程序仅能检查来源对应关系、摘要和结构。不要把一次重放等同于生产收益或因果证明。

## 改进效果

使用 `learn feedback` 确认已部署的发行包和复核决定后，记录器会保存该变更前后的代码摘要。已登记的旧发布可用原版本包、审核清单和原 pin 重放一次登记。比较同一原始样本、同一条件下的新旧版本。接收任务的技能版本必须与候选匹配，且发生在采纳之后。

每侧测量文件按下面的字段填写。两个版本的控制项、指标名、单位与保护检查必须一致。相同的输入不能因为导出目录、文件名或重复执行不同就变成新独立样本。

```json
{"schema":"learn-measurement/0.1","skill":"example","revision":"该侧代码摘要","sample_sha256":"原始样本摘要","conditions":{"shape":"same","window":2},"metrics":{"elapsed":{"value":32,"unit":"ms"}},"guards":{"quality":true}}
```

```json
{"schema":"learn-impact/0.1","skill":"example","task":"task-b","kind":"replay","pin":"已核验版本包的摘要","baseline":{"revision":"旧版本摘要","sample_sha256":"样本摘要","conditions":{"shape":"same","window":2},"artifact_sha256":"旧测量摘要"},"candidate":{"revision":"新版本摘要","sample_sha256":"样本摘要","conditions":{"shape":"same","window":2},"artifact_sha256":"新测量摘要"},"metrics":[{"item":"采纳的提案ID","metric":"elapsed","unit":"ms","before":32,"after":27,"direction":"lower","margin":2}],"guards":{"quality":true}}
```

- `direction` 指定越低越好或越高越好。`margin` 是测量单位下的最小有意义差值，比较前固定。保护项任一失败优先报告，缺值使用 null 并保留为证据不足。覆盖率中的 0 代表没有产出相应结果，不能把没有测量的耗时写成 0。
- `observed`、`replay` 和 `synthetic` 分别是后续实际工作、旧数据重放、合成测试。单独汇总，不能混为生产效果。同一输入出现相反结果会标记为混合，优先复核。一个版本中同时变更多项能力时，只能评价对应的可观察产出，不能把总耗时变化分摊给各条提案。
- 被采纳、实际运行过、有测量、改善、出现回归分别记录。反馈不自动切换版本、不发布知识、不提交仓库。新任务先复核适用范围，旧版回滚后停止推荐对应改动。


## 跨任务持续验证

- 同一生产任务包含多份输入时，先核对整批原始样本，再运行 `python scripts/rsi.py learn impact batch --record batch.json --sample 文件1 --sample 文件2`。批次格式为 `{"schema":"learn-batch/0.1","task":"task-b","samples":["摘要1","摘要2"]}`。集合必须包含生产者报告已登记的输入和已经评估的输入。确认后不可悄悄替换，新增样本另起任务。
- `applied` 允许补到 `helpful`、`neutral` 或 `harmful` 一次。两次记录各自的证据摘要都保留。需要纠正最终判断时另行复核，不通过重复导出增加正例。
- 已登记的原始样本或同一份证据不能在真实工作、重放、模拟测试之间换标签。同一组版本与测量条件下，一个指标只归属一个提案。联合变动的总体计时不应作为多条提案各自的收益。
- 任务收尾自动关联引用。受控重放与单次实战均需复验。两份不同实战输入方向一致时才标为可重复。相反证据、保护检查失败和明确退化优先提示复核。结果受任务编号、版本摘要、页面身份和修订号限制。
- 新任务提示是线索。先检查适用环境和原文。已回滚改动和旧资料不能作为当前有效建议。负反馈只发起复核，不自动修改技能或知识库。

- 单独复盘知识时仍需复查负面结果和互相矛盾的样本，不能把重放结论当成生产收益。分步查库按开始标记判断是否引用了先前的资料。一次性查询只有结束回执，按回执时间判断。