---
name: tecovllm-workflow
description: 在授权节点用 T100 或 H100 准备 TecovLLM / vLLM、启动服务、跑性能及精度、提测基准、采集 prof 和 T100 dump size，整理已有性能结果。
---

# TecovLLM 工作流

从用户指定阶段进入，先验前置条件。仅计划时只读，仅写脚本时做静态核验。Git 及子模块优先 HTTP(S) 和 Git 凭据通道，地址与脚本不放凭据。实际执行和每次重试都按[任务日志](references/logging.md)记录时间、输出和退出状态。

1. 用 `remote-dev` 核对目标、权限、实际设备、物理到逻辑卡映射、占用、挂载、空间与端口。启动前重查。仅复用适用的已有环境。
2. [T100 构建或更新](references/prepare-container.md)先查分支、镜像和挂载，换版前确认旧任务已结束，记录 commit、变更、日志和恢复点。[H100 准备](references/prepare-h100-container.md)核实镜像、运行时与 UUID。交付实际版本、容器、卡和环境。
3. 用 `simple-test-scripts` 按指定原生命令准备脚本。按[用途核对服务](references/start-service.md)，授权启动后核验[最小请求](references/smoke.md)的内容、可选能力和调用后存活。就绪与语义合格分别报告。
4. [性能与 Excel](references/run-performance.md)使用普通服务，每轮固定预热后跑矩阵。第 4、5 步共用无采集参数的服务，串行运行，核实测试工具版本。
5. [精度测试](references/run-precision.md)区分简单、多模态和正式提测。提测按[基准及独立环境](references/precision-submission-baseline.md)执行。
6. 仅 T100 [采集尺寸](references/dump-size.md)，隔离启动、预热和正式请求。
7. [采集 prof](references/capture-prof.md)使用诊断服务。预热后按开始、单批目标请求、停止的顺序运行，默认输出 20 token。阶段与图模式用 `vllm-phase-profiler` 隔离标注，已有 trace 用 `llm-prof`。
