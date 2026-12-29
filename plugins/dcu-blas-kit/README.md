# DCU BLAS 对照工具

`blas-compare` 负责容器内的 rocBLAS 四轮执行，`blaslt-compare` 在目标环境逐行运行 hipBLASLt。共同的 [CLI](tools/bench.py) 使用 [设备、命令行与指标解析器](tools/blas_common.py)。只依赖 Python 3.10+ 标准库。默认可选，AGY 按实际配置启用。

在本插件目录做离线核验。设备表需要设备编号、VRAM% 与 HCU% 表头，一次只读取一个表。每行结果需与表头对齐。设备资格、实际授权和执行时的占用状态仍需核对。

```bash
python -I -B tools/bench.py devices inventory.txt --policy all
python -I -B tools/bench.py devices inventory.txt --policy contiguous --count 2
python -I -B tools/bench.py plan rocblas commands.log
python -I -B tools/bench.py plan hipblaslt commands.log
python -I -B tools/bench.py compare baseline.log optimized.log
```

plan 预览每行参数和轮次。要求明确 m/n/k、转置、输入输出与计算类型，支持可信命令中的字面标量，不执行 shell 表达式。compare 检查单条记录的工作量和单位，两种比值均以 100 为持平。格式未知、数据含多行、缺失单位、形状不一致、零值或非有限值会被拒绝。支持的输入格式以项目测试样例为准。

真实运行限受信任的目标环境、指定设备和已确认的命令文件。run 需要 --execute、--cards、--optimized、--input 和新输出目录。容器方式还需 --container。工具不会改权限、清理容器或申请设备。先核实基线库解析和优化库加载，再评估实测结果。退出 0 仅表示计时对照可用，仍需检查 findings.json 和数值正确性。退出 1 表示没有合格设备或部分计时不可用，退出 2 表示参数、环境或输入错误。

[rocBLAS 工作流](skills/blas-compare/SKILL.md) · [hipBLASLt 工作流](skills/blaslt-compare/SKILL.md) · [统一证据协议](../core-stack/skills/rsi/references/results.md)
