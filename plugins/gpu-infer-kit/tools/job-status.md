# 核对同一任务的实际状态

在插件目录执行 `python -I -B tools/job_status.py observation.json`。仅解析显式给出的本地结构化观测。由调用方核实两次采样对应同一节点、容器、任务、阶段与产物，保留退出码和验收依据。不要传入命令、路径、日志正文或凭据。

```json
{"schema":"job-observation/1","process":"active","exit_code":null,"marker":"none","artifact_verified":null,"progress":{"before":2,"after":3,"interval_ms":20000}}
```

- `process` 取 active、gone、zombie、unknown。只对同一任务的最终状态使用 success、failure 或 none 作为 marker。退出码和产物验收未知时填 null。progress 可整体省略，填入时使用同单位的非负计数及正毫秒间隔。
- 退出码、进程和完成标记矛盾时检查数据来源。进程仍在但没有可靠增量时，查等待、锁和同一阶段日志，不能仅凭零增量断定卡死。退出 137 不能单独证明 OOM。
- 工具只在任务已结束、成功证据一致且产物已验证时返回 0。失败、证据不足、进度中或冲突返回 1，非法输入返回 2。服务存活和请求语义另按[服务验收](../skills/tecovllm-workflow/references/smoke.md)核实。
