# 算子验收证据

在本技能目录执行 `python -I -B scripts/validate_operator.py evidence.json`。验收器复用[数值检查](correctness.md)和发行包的[受控对照工具](../../../../../scripts/shared/run_comparison.py)，不运行待测代码。下例是字段示意，替换为真实证据后再使用。

```json
{
  "schema":"operator-evidence/1",
  "tensor":{
    "expected":{"shape":[2],"dtype":"float32","values":[1,2]},
    "actual":{"shape":[2],"dtype":"float32","values":[1,2]}
  },
  "tolerance":{"atol":0.000001,"rtol":0.00001},
  "trace":{
    "calls":2,
    "sample_sha256":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "max_errors":{"baseline":0.0000001,"candidate":0.0000002},
    "error_bound":0.000001,
    "baseline":{"expected":["reduce","apply"],"observed":["reduce","apply","reduce","apply"]},
    "candidate":{"expected":["fused"],"observed":["fused","fused"]}
  },
  "comparison":{
    "metric":"latency","unit":"us","direction":"lower","factor":"implementation",
    "baseline":{
      "config":{"scope":"kernel","device":"card","runtime":"build","precision":"fp32","workload":"two","timing":"event/call","warmup":8,"implementation":"old","checksum":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},
      "samples":[4,5,4],"checks":{"correctness":true,"success":true}
    },
    "candidate":{
      "config":{"scope":"kernel","device":"card","runtime":"build","precision":"fp32","workload":"two","timing":"event/call","warmup":8,"implementation":"new","checksum":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},
      "samples":[3,4,3],"checks":{"correctness":true,"success":true}
    }
  }
}
```

1. 先确定预期核序列、数值阈值和允许的单个变化项。小样本保留高精度独立参考。实测大形状还需单独计算两侧最大绝对误差，两个计时配置的 checksum 均绑定该输入。
2. 从独立设备记录提取一次或多次完整调用内、按执行顺序排列的核名。expected 描述一次，observed 覆盖全部 calls。多流交错、事件丢失、无法配对时先拆分窗口。不要复制预期序列充当采样。
3. 计时前完成预热，分离诊断采集与重复测量。退出码 0 表示所列证据可核对，仍要检查收益方向。1 表示数值、分派、控制条件或端到端保护失败。2 表示输入不合格。核验不通过时不输出单核加速数字。
4. 可额外提供与 comparison 同格式、范围为 end_to_end 的整模对照。无独立测量时保持 unmeasured。不要由单核速度推算模型收益。
