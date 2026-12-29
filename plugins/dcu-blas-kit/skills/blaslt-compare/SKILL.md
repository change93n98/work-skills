---
name: blaslt-compare
description: 在获准的 DCU 环境中对比 hipBLASLt GEMM 基线与优化库，解析 hipblaslt-bench 批量、偏置、缩放及激活参数，核对耗时、吞吐和选核结果。
---

# hipBLASLt 对照

在目标运行环境确认命令文件、优化库、基准程序、授权卡范围及新输出目录。只分析已有数据不占卡。公共入口为工作技能仓库或已安装运行时下的 `plugins/dcu-blas-kit/tools/bench.py`。以下命令从工具目录执行。若需在远端使用，两个 Python 文件一起放入获准目录。

```bash
python3 -B bench.py devices inventory.txt --policy first
python3 -B bench.py plan hipblaslt commands.log
python3 -B bench.py compare baseline.log optimized.log
```

复核 VRAM% 和 HCU% 两列，选第一张授权且空闲的卡。输入每行一条可信的 hipblaslt-bench 命令，保留转置、batch_count、偏置、激活与缩放语义。缺少必要字段、含 shell 控制字符或设备信息不明时停止。确认两组使用相同二进制、工作量和计时配置。

仅在明确授权后运行。优化库通过进程内 LD_LIBRARY_PATH 前置，先核实基线环境未加载同一个优化库。程序位置可通过 `--binary` 传入已核实的绝对路径。

```bash
python3 -B bench.py run hipblaslt --input "$commands" --optimized "$library" --cards "$allowed_ids" --out "$new_path" --execute
```

单卡逐例先基线后优化，均开启 --print_kernel_info。默认每条超时 300 秒，仅对明确限流最多尝试 5 次，保留每次日志。不从失败输出提取成功值。吞吐比与反向时延比以 100% 为持平。核对 results.csv、summary.json、comparison_table.md、logs 和 findings.json。汇报可比与失败项、倍数范围、退化形状和路径，缺少独立精度验证时不可推广。收尾将本次命令文件、结果与发现分别作为 sample、artifact、findings 交给 RSI。
