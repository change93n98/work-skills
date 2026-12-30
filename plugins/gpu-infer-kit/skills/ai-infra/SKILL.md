---
name: ai-infra
description: 跨层 AI Infra 故障分诊与模型优化，覆盖启动、请求、OOM、量化精度和首字或吞吐回退。已有明确算子、训练或 trace 问题时优先专用技能。
---

# 先定位第一处分歧

从用户目标和失败样本出发。核实运行构建、设备、权重、并行方式、工作量和正常对照。仅分析时只读。参考仓库只查对象或源码，构建与插桩限已授权的目标或隔离目录。

- [请求失败](references/request.md) 看实际加载路径和相邻层输入输出。[精度回退](references/accuracy.md) 对齐输入前缀，找首个分歧。
- [显存](references/memory-phases.md) 分开核对启动预算、请求峰值和失败分配。仅比较同负载、阶段和 rank。[性能](references/performance.md) 分开核对 TTFT、TPOT、吞吐及有效输出。
- 已定位算子或训练时交给 `kernel-dev` 或 `train-debug`。已有 trace 用 `llm-prof`，隔离阶段标注用 `vllm-phase-profiler`，托管服务采集用 `tecovllm-workflow`。

知识查证优先用明确符号。症状含糊或检索无关时，将脱敏短句经标准输入交给 `scripts/plan_lookup.py`，按阶段选建议。用 `kb-search` 只查获准的短技术词并核对版本，范围不明时不扩大。缺资料可用现场证据继续，不能由案例推断根因。

先复现，后用原样本、正常和边界用例复验。优化先定保护指标，再做[单因素对照](references/comparison.md)。缺必要证据不报生产收益。交付定位、依据、反例、未排除原因、下一步和撤销方式，分清静态、回放与设备实测。只向 `/learn task` 提交去敏事实，发布、改技能和推送分别授权。
