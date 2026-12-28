---
name: llm-prof
description: >
  大模型推理 profiling 与 kernel 分类。支持 prof 报告异常扫描（RSI 复核）。聚焦已有 Perfetto 导出 XLSX 分类、trace 路径加起止时间或 step 编号直接生成分类表（支持调用关联定位首设备事件），以及两份已分类窗口的跨硬件性能对比 XLSX，支持 NVIDIA、DCU、太初 T100 及 graph-off 来源映射与 graph-on 耗时分析；也保留非 TecovLLM（如 DCU/SGLang）或旧版自动阶段分析的抓取入口。T100/H100 的 vLLM 常规抓 prof 优先走 tecovllm-workflow 第 7 步；需要 PHASE_GRAPH 阶段/mode 标注走 vllm-phase-profiler。触发词：prof分析、profiling、算子耗时、trace分析、片选区域分类。
---

# LLM Prof

## 先选入口

用户要求扫描历史 prof、排查分类疑点或试行 RSI 时，按[分类异常扫描](references/scan-report.md)操作。已有分类 JSON 直接交给 `scripts/scan_report.py`，新做 step/window/xlsx 分析加 `--scan` 自动检查。复核项须注明规则版本、窗口和证据，不能当成已证实错分。普通分析仍按原流程运行。需要记录已确认的环境、复核未决发现或比较两次扫描时，按同一分册使用 `--capture-meta`、`review_followup.py` 和 `compare_replay.py`。

按用户已提供的输入直接进入对应模式，不需要每次展示菜单或让用户重新选。输入不明确时只询问缺少的模式或关键参数。

| 模式 | 用户提供 | 执行方式 |
| --- | --- | --- |
| 1. 抓取 prof 并分类 | 需要启动服务/运行 profiling（T100/H100 vLLM 常规抓 prof 优先走 `tecovllm-workflow` 第 7 步；DCU/SGLang 或明确需旧版自动阶段分析走此入口） | 读取 [抓取与自动阶段分析](references/capture-and-auto-analysis.md)，仅此模式收集模型、框架、并行、负载、节点/容器等启动参数 |
| 2. 已有 XLSX 分类 | Perfetto 导出的 XLSX，或已有分类表 | `scripts/prof.py xlsx`，保留旧列，在新文件追加分类列和最新汇总 |
| 3. trace 选窗分类 | trace 文件/目录，加起止时间或 step 编号 | 手工时间用 `scripts/prof.py window`；按关联自动选 step 用 `scripts/prof.py step`，无需打开 UI |

## 默认口径与按需分册

- **默认选窗**：用户给 trace 但未给时间时，先检查阶段标记；decode 默认选关联设备边界的 `step2` 并说明依据；prefill 总范围可选首个 prefill 到首个 decode 的 annotation。旧的 [自动阶段分析](references/capture-and-auto-analysis.md) 仅用于明确需要原主机阶段口径的任务，不作为关联失败时的静默回退。
- **单窗单 rank 原则**：默认每份分类表只导出用户选定的一个时间窗（子表1仅汇总子表2，选窗证据在子表3），不混入全 trace、prefill 或其他 step；多 rank 分开汇总，不跨卡相加。
- **固定模板 v2.1**：统一用 `scripts/export_prof_report.mjs` 与 `assets/report-layout.json` 导出，完整样式与公式见 [分类表模板 v2.1](references/report-layout.md)（`group gemm` 紧跟 `gemm`、`GDN` 紧跟 `FlashAttention` 且明细默认折叠、必显空泡/设备覆盖/窗口总时间，聚合 XLSX 缺逐事件区间时空泡标 `n.a.`）。
- **按需扩展**：需对比两份已分类 JSON 时读 [跨硬件性能对比模板](references/hardware-comparison.md) 并跑 `scripts/prof.py compare`；仅在需要 Python/CPU 来源时读 [graph 双 trace 映射](references/graph-source-mapping.md)，不必为普通分类采双 trace。
- **交付目录收尾**：每组顶层只留原始 trace 与本次要求阶段的最新分类表，其余产物（JSON/CSV/SQL/TXT、日志、脚本、核验记录、旧表）归入“分析辅助资料”；CLI 不会自动搬移，收尾步骤见 [交付目录整理](references/window-and-xlsx.md#交付目录整理)。

## 模式 3：trace 加时间窗口

用户只给 step 时，默认按关联到的首设备事件选窗，而不是用 CPU annotation 的起止时间：

```bash
python3 scripts/prof.py step \
  --trace <trace.json.gz或目录> --stage decode --step 2 \
  --platform teco --label decode-step2-device --output-dir <output_dir>
```

- `--step N` 从 1 开始，窗口为第 N 步到第 N+1 步的**首关联设备事件** `ts`（含 `memcpy` 与 `WAIT/SET`，零耗时 `SET` 也可作边界）；不拿 CPU 起点附近事件代替关联，缺下一步或关联冲突时明确失败，不静默回退主机边界。
- 需自定义 `--annotation-regex`、指定 `--annotation-id` / `--next-annotation-id` 跨阶段选窗、多设备/多 host track 限定或排查关联冲突时，先读 [设备 step 关联选窗](references/device-step-window.md)。

用户明确给定时间时继续沿用原手工窗口：

```bash
python3 scripts/prof.py window \
  --trace <trace.json.gz或目录> \
  --start-us 34860750.232 --end-us 34936572.312 \
  --stage decode --label decode-step2 \
  --platform teco --output-dir <output_dir>
```

- 时间默认单位 µs，原点是 **Perfetto 的 `trace_bounds.start_ts`**，与相对 trace 起点的 UI 时间/用户 SQL 一致。不是 JSON 中的绝对 `ts`。用户给 ns/ms 时先明确换算，禁止凭最早 kernel 推算原点。
- 手工 window 的 `stage` 是用户标签，不自动更改窗口；step 模式按匹配 annotation 序列编号，并记录实际两个 annotation。
- 与原 SQL 一致：只选 `ts >= start` 且 `ts < end` 的 `kernel/gpu_memcpy/gpu_memset`，按 name 分组，保留完整 dur，包括跨越窗口终点的事件。默认不裁剪、不按结束时间筛除。
- 目录只有一个支持的 trace 才自动选取；多个文件必须分别指定，不能默认取第一个或合并不同 rank。
- 默认选该 trace 的全部设备 track，与原 SQL 相同；用户要选某个设备时先查看 track/device 元数据，用重复 `--track-id` 限定，不能把所有 track 当同一张卡。国产 exporter 的其他明确设备类别可用重复 `--device-category` 补充，不能包含 CPU/runtime 类别。
- 实现使用原生 Perfetto Trace Processor，不以 JSON 最小时间近似替代。依赖与完整参数见 [指定窗口与 XLSX 入口](references/window-and-xlsx.md)。

## 模式 2：XLSX 加分类

```bash
python3 scripts/prof.py xlsx \
  --xlsx <perfetto-export.xlsx> \
  --platform teco --label reclassified --output-dir <output_dir>
```

识别第一行含 `name`、`record_count`、`total_duration_us` 的数据页；多个候选用 `--sheet` 选择。保留原文件、所有旧列与旧汇总，追加“最新分类结果”和独立的“最新分类汇总”；已有同名列/页则使用数字后缀，不能覆盖以前的版本。详细匹配证据和歧义写入同名 JSON。只读输入，输出文件必须与源文件不同。

## 三个模式共用的分类和统计约定

- **平台与规则**：`--platform nv|dcu|teco|auto`（已知硬件明确指定）；规则统一来自 `rules/kernel-classification-rules.json`（可用 `--kernel-rules` 覆盖），记录规则版本、SHA256、平台、输入与窗口。
- **列与分母**：模式 3 数据页前六列保持用户 SQL（`name, record_count, total_duration_us, avg_duration_us, kernel_relative_pct, window_absolute_pct`），原始 SQL 相对占比含 `WAIT/SET` 便于对账；分类相对占比仅以当次所有主类别耗时之和为分母（排除 `WAIT/SET`，`group gemm` 与 `GDN` 各计一次，按未舍入耗时计算）。旧 schema1/schema2 覆盖文件保持兼容。
- **MoE 与 `group gemm`**：dense 保持六类；涉及 MoE 专家 `group gemm` 或原生 trace 通用 GEMM 的 `cpu_op` 来源拆分、flow/correlation 冲突及“分类分项”表时，先读 [MoE 分类边界与来源](references/moe-group-gemm.md)（按实测核名与调用证据归类，不因模型名推断；分项次数与耗时与原行守恒）。
- **GDN 分类与跨卡对齐**：涉及 GDN 子项、融合核、graph replay 候选歧义或 T100/H100 `gdn_comparison` 逻辑对齐时，先读 [GDN 分类和跨卡对齐](references/gdn-classification.md)。
- **空泡与总时间**：必显“窗口总时间”与“空泡”（`空泡 = 窗口总时间 − 逐事件去重设备覆盖时长`，含 `WAIT/SET`，多流重叠单列“重叠/边界调整”，不重复扣减）；详见 [空泡和总时间口径](references/report-layout.md#空泡和总时间必须展示的口径)。聚合 XLSX 缺逐事件区间时不计算精确去重空泡。
- **兼容桶与 T100 核实**：`其他elementwise` 是兼容桶（含归约、布局、卷积、采样等），不要笼统描述为逐元素；融合 FFN GEMM 与 activation helper 分开；已实测的 TecoBLAS NN/NT FP16 GEMM allReduce 归 GEMM，未验证变体仍标 `unknown`。

分类规则 API 和优先级见 [独立分类产物](references/kernel-classification.md)。T100 证据见 [API/源码依据](references/tecovllm-t100-kernel-knowledge.md)、[逐核审阅](references/teco-kernel-review-20261012.md)、[allReduce 实测复核](references/t100-allreduce-deep-review-20261012.md)。

## 验证与交付

1. 对齐时间原点、单位、设备范围和 SQL 入窗方式。空结果或越界应明确报错，不自动扩大窗口。
2. 核对原始调用次数/总耗时、六/七类合计与排除项守恒；高耗时 unknown/歧义项保留待确认状态。
3. XLSX 用 `@oai/artifact-tool`（经 `export_prof_report.mjs`）导出，检查汇总与明细并回读。已有表格追加分类时核对旧值/公式/格式，不能只验证文件存在。
4. 按交付目录规则整理并核对文件清单：每组顶层为原始 trace 和本次要求阶段的最新分类表，其余资料归入“分析辅助资料”。说明窗口、分母、未知项及最终路径，确认归档前后内容未改变。

新入口不替换原自动阶段/双 trace 分析器；其输出文件和命令保持兼容。
