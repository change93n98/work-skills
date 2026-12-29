---
name: blas-compare
description: 在已授权的容器内对比 rocBLAS GEMM 基线与优化库，检查设备、解析 rocblas-layer3 命令并分别采集性能与 kernel。处理 rocblas-bench 单测与原始结果复核。
---

# rocBLAS 对照

需要运行时确认容器、容器内命令文件与优化配置目录、宿主输出目录及获准的物理卡范围。只要求方案或解析时只读本地副本。公共工具在工作技能仓库或已安装运行时的 `plugins/dcu-blas-kit/tools/bench.py`，命令从该目录执行。远端只需部署同目录的两个 Python 文件到获准的独立目录。

```bash
python3 -B bench.py devices inventory.txt --policy all
python3 -B bench.py plan rocblas commands.log
```

按表头核对 HCU 编号、VRAM% 与 HCU%。只挑两个占用值均为零且属于授权范围的卡。字段缺失、布局有歧义、无可用卡或权限不明时停止。卡占用会变化，执行前再核对。命令必须来自用户确认的清单。可带次数前缀，保留原生函数、转置、类型、尺寸和输入顺序。次数前缀不用于重放权重。

确认容器在运行，命令文件、优化目录、基准程序和计时环境均已核实。仅经授权运行下列命令，使用新目录，不自动改权限、启动容器或释放他人资源。

```bash
python3 -B bench.py run rocblas --container "$container" --input "$commands" --optimized "$library" --cards "$allowed_ids" --out "$new_path" --execute
```

先跑全量基线，再跑全量优化，最后单独跑两轮 kernel 采集。正式计时隔离 TENSILE_DB，诊断轮才启用该变量。仅优化组指定 ROCBLAS_TENSILE_LIBPATH。需要覆盖程序位置时使用已核实的绝对路径 `--binary`，每条默认超时 300 秒。

核对 results.csv、分轮日志、comparison_table.md、summary.json 和 findings.json。吞吐百分比为优化值除基线值，时延百分比为基线值除优化值，两者以 100% 为持平。缺项不算收益。记录实际设备与版本、最大最小和平均倍数、退化形状及失败项。需要报告真实收益时另核正确性、多轮噪声及工作量。持有逐字节一致的本机命令文件时才同时提交 --sample 和 --findings。仅有远端输入时，收尾只交 --artifact 和已确认的短问题码，保留待核实状态。
