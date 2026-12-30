# 阶段显存对照

在本技能目录执行 `python -I -B scripts/memory_phases.py events.json`。按原始观测的时间顺序输入。每条记录用同一单位。分配失败时的空闲量只与当时的申请放在一起。缺少同时点读数时省略字段。

```json
{"schema":"memory-phases/1","runs":[
  {"id":"first","max_context":4096,"samples":[
    {"phase":"startup","rank":"r0","workload":"setup-a","unit":"GiB","kv_budget":1.5,"peak":2},
    {"phase":"prefill","rank":"r0","workload":"batch-a","unit":"MiB","allocated":400,"reserved":600,"free":96,"request":128,"oom":true}
  ]},
  {"id":"second","samples":[
    {"phase":"startup","rank":"r0","workload":"setup-a","unit":"MiB","kv_budget":1200,"peak":2304}
  ]}
]}
```

支持 B、KiB、MiB、GiB、MB 和 GB，输出按字节计。max_context 单位为词元。peak 是本次实测或启动测算的峰值，kv_budget 是单独记录的预算，均由调用方注明采集阶段。reserved 通常已包含 allocated，分别汇总。只对相邻运行的同一阶段、rank 与明确相同 workload 计算差值。报告的第一处 OOM 按输入顺序决定，跨设备时先对齐时间。

退出码 0 表示未记录 OOM，1 表示捕获到失败，2 表示输入无效。不能仅凭空闲读数推断分配能否成功。重放前核对设备、版本、实际输入、并发、缓存状态及首次失败边界。
