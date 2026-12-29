# 对照检查器

在本技能目录运行 `python -B scripts/compare_runs.py pair.json`。Python 3.10+，只读本机 JSON。使用同一统计量的原始重复值，每侧至少三次，事先剔除预热，分开核对成功请求数、错误和截断。一次压测的三个不同分位数不算三轮。以下为模拟的单算子样例。

```json
{
  "metric": "latency", "unit": "us", "direction": "lower", "factor": "implementation",
  "baseline": {
    "config": {"scope":"kernel","device":"device-A","runtime":"build-A","workload":"1024x1024 contiguous","precision":"fp32","timing":"device event / call","warmup":10,"implementation":"original"},
    "samples":[10,12,11], "checks":{"correctness":true,"success":true}
  },
  "candidate": {
    "config": {"scope":"kernel","device":"device-A","runtime":"build-A","workload":"1024x1024 contiguous","precision":"fp32","timing":"device event / call","warmup":10,"implementation":"fused"},
    "samples":[7,9,8], "checks":{"correctness":true,"success":true}
  }
}
```

- 将实际变更项作为 `factor`，每个设置单列一个标量。可选增加并发、卡数、图模式、提交、缓存、长度分布、rank 和数据集版本。改变工作量、计时、范围或预热时分组统计。不要把多个变量藏在同一个标签里。
- 每个 `checks` 都要有证据。除数值正确和执行成功外，按任务加入 `tail_latency`、`accuracy` 等布尔验收。失败、未知、请求遗漏和未测条件不能填 true。不要根据工具输出倒填条件。
- 退出 0 表示按声明条件可比较。示例中位数为 11 和 8，延迟降低 27.27%，倍数为 1.375。吞吐用 `higher` 方向。MAD 是相对中位数的绝对偏差中位数。退出 1 表示被条件挡住，不报告倍数。退出 2 表示输入不合法。
- 比值只描述给定样本。样本少、噪声大或顺序影响明显时交错运行并增加重复。改善时的 `comparison` 可供 Learn 事实包复用，仍要独立核对因果、样本、误差和反例。工具不会读取原始 trace、判断证据真实性、计算显著性或发布。
