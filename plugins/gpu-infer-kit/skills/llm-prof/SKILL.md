---
name: llm-prof
description: 分析 Perfetto trace、按 step 或时间选窗、分类 XLSX、核对 kernel 耗时、跨硬件对照及异常扫描。支持 NVIDIA、DCU、T100、graph 来源映射和旧版阶段抓取。
---

# LLM Prof

按已有输入选路径。只追问影响判断的缺项。

- 常规 vLLM 采集优先 `tecovllm-workflow` 第 7 步。图模式标注用 `vllm-phase-profiler`。其他框架或明确的旧口径见[采集与主机阶段](references/capture-and-auto-analysis.md)。
- 已有表格按[窗口与 XLSX](references/window-and-xlsx.md)用 `scripts/prof.py xlsx` 在新文件追加分类与汇总，保留旧值、公式和样式。多个候选明确工作表，禁止覆盖。
- 已有 trace 只给步号用 `step`。按[设备关联](references/device-step-window.md)取连续两步首关联设备事件，步号从 1 开始。缺边界或冲突即停，不能猜主机时间。未给时间先查标记，decode 默认说明并选设备 step 2，prefill 可取首个 prefill 到首个 decode 标记。
- 明确时间用 `window`，相对 Perfetto 起点换算微秒。左闭右开按开始时间入窗并计完整时长。空窗、越界或多文件歧义不扩大范围。每份表单窗单 rank，设备范围显式记录，跨卡不相加。
- 两份分类 JSON 走[跨硬件对比](references/hardware-comparison.md)。需要 CPU 来源才做[双 trace 映射](references/graph-source-mapping.md)。按[异常复核](references/scan-report.md)选择 `--scan` 或已有 JSON 的扫描入口，候选不直接判错。

## 交付检查

记录平台、输入与窗口、[规则版本及摘要](references/kernel-classification.md)。分类占比排除 WAIT/SET，原始 SQL 对账保留。核对调用次数、未舍入耗时和排除项守恒。按[专家分派](references/moe-group-gemm.md)、[GDN](references/gdn-classification.md)和[实测证据](references/t100-allreduce-deep-review-20261012.md)分类，不凭名称推断通信。未验证变体保留未知。

按[报告模板](references/report-layout.md)导出回读。精确空泡依赖逐事件去重覆盖，聚合表无区间时标缺失。按[交付清单](references/window-and-xlsx.md#交付目录整理)保留原始 trace 与要求的最新表，其余归入分析辅助资料，核对清单和内容。
