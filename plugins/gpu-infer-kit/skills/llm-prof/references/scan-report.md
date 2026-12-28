# 分类异常扫描 V0.1

只读检查阶段。普通 `prof.py` 默认不扫描。用户要求在新的分析中启用检查时，将 `--scan` 加在 `step`、`window` 或 `xlsx` 命令后。成功导出后自动生成同目录的 `<label>.findings.json`，同样支持 `--no-xlsx`。放在分析辅助资料中。已有同名 findings 时换标签或单独扫描，`--overwrite` 不覆盖复核结果。

## 已有报告

在本技能根目录执行。只接收带有 `kernels[].classification`、`classification_rules` 和 `busy_total_duration_us` 的分类报告。原始 trace 和 XLSX 先走对应的分类入口。不给分类器回传报告生成的结论。

```bash
python scripts/scan_report.py prefill.json decode.json --output run1/findings.json
python scripts/scan_report.py --manifest reports.txt --threshold-pct 1 --output run2/findings.json
```

清单为 UTF-8，一行一个报告文件，支持绝对路径和相对清单所在目录的路径。不要把原始 trace、历史 findings 和辅助 JSON 混入。输出是对本次输入集的完整快照。追加新报告时，用原清单加新路径重新扫描，写入新的运行目录。完全相同的输入和输出允许重跑，内容有差异时拒绝覆盖。

## 如何解读

1. 先看 `complete`、`errors` 和 `stats`。缺字段、非有限值、分项或汇总不守恒、计时分母为零等情况，隔离该文件，保留其余文件结果，退出码为 2。无错误时即使有命中也返回 0。
2. 单窗内按完整核名聚合不确定分项。置信度 low/unknown 或存在多个主类别时纳入。分项替代父行，已确认部分不分摊到未决部分。只有模式不明而主类唯一的中高置信度项不触发，见 `notes_only`。分母为当前报告非排除项总耗时，不是窗口墙钟。默认门槛为 1%，可指定 0 至 100。只计算正耗时。
3. 相同路径和字节完全相同的文件不重复计数。按平台、规则版本及哈希、可用的库标识、graph 模式、核名、候选类别和规则 ID 合并同类问题。不同报告仍保留独立观察。排名用最高单窗占比，不能跨窗口或 rank 相加。重复导出或不同规则版本可能对应同一原始窗口，不能以报告数代替独立实验数。环境缺失为 null，分组不代表环境一致。
4. `skill-findings/0.1` 的通用字段为 `skill / inputs / stats / errors / findings / recommended`。每项带稳定 ID、check、subject、scope、state、priority 和 evidence。推荐前三项，保留其余线索。这里的 priority 是百分比。用 `evidence[].input_id` 找 `inputs` 下的源报告及路径。每个 `parts[].at` 为从零开始的 [kernels 行号, category_parts 序号]，无分项时第二项为 null。
5. 先复核同窗口、同 rank、同平台下的最新结果。多类别要查 CPU 调用关联或 graph-off 证据，不能按核名强行改类。低置信度与未知项查符号、版本和实验。输出不构成事实标签，不自动触发 retro、改规则、写知识库、占用 GPU 或发布。含私有路径的清单和结果只在本机保存。

本地的 `scripts/review_findings.py` 仅负责 V0.1 扫描结果的汇总与落盘。用户要求结合知识库复核时，向独立的 `core-stack/skills/rsi` 提供 findings JSON。按完整 ID 关联报告、窗口、调用证据和手册。图回放只能定位到整张图时，记录候选子集与整行的区别。没有明确的逐核调用证据时不跨平台或跨版本移用结论。扫描器本身不依赖 RSI，其他技能自行生成通用输入即可。


## 补充来源与复核交接

在 `prof.py step`、`window` 或 `xlsx` 中可选传入 `--capture-meta capture.json`，例如 `{"rank":0,"library_version":"v1.2"}`。只填写已证实的 rank、graph_mode、library_version、library_sha256 和 source_sha256。启用后自动计算实际输入文件的摘要，显式提供的摘要必须一致。缺失值不从文件名推断，矛盾值报错。未指定元数据文件时，`prof.py step` 与 `window` 加 `--scan` 会将原始文件摘要与可核实的 rank 写入扫描结果的 inputs，分类报告保持兼容。仅在这次显式选择的 trace 头部、事件数组前最多 1 MiB 的顶层 distributedInfo 中查找 rank，找不到时保留未知。独立扫描现成报告不会沿报告路径打开其他文件。外部声明的 rank 与头部矛盾时拒绝输出矛盾的结果。运行库信息和图模式仍需独立证据。启动扫描时会列出待补充的字段。

```text
python scripts/review_followup.py --scan new.findings.json --packet packet.json --review review.json --out open.json
python scripts/compare_replay.py a.findings.json b.findings.json --out comparison.json
```

第一条命令使用审查过的本机 RSI 复核包，要求内容摘要、发现编号、主题和作用域相符。只输出未决项的既有证据、边界和下一步验证，不推断新分类。第二条命令比较单输入扫描结果，唯一忽略项是报告存放位置 `inputs.*.paths`。原始摘要、阶段、rank、时间窗、平台和规则缺失时不能确证相同。不同导出内容、窗口、证据或规则触发差异。退出码 0 表示相同，1 表示有差异，2 表示身份待核实。不要将同一条 trace 的重放算作新增独立实验。
