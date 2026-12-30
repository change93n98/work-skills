---
name: remote-dev
description: 通过 SSH 在已指定节点检查设备和容器，准备个人 Docker 开发环境、派发命令、监看进度、读取结果或接入 VS Code。跨节点派发只启动用户的程序。
---

# 远程开发与任务状态

0. 先区分发起机器和执行节点。已给目标就先只读摸底，无节点时列出可选别名。查询止于查询。只在本次授权范围内操作用户自己的容器和进程。禁止影响他人资源，归属不明或权限不足时停在核实步骤。
1. 从发起机器的 `~/.ssh/config` 和 Include 解析别名、用户、端口及跳板，必要时 `ssh -G` 核对。保留原路由，不猜连接参数。跨节点见[派发](references/node-dispatch.md)。
2. 在执行宿主按[摸底](references/probe-details.md)核对 hostname、用户、Docker 权限、设备、驱动、占用、磁盘与挂载。没有 Docker 不代装。共享路径不能证明来源。卡占用用 `who-use-gpu`，不靠容器设备映射推断。
3. 核实属主再按需复用、启动或[创建](references/create-containers.md)。根据实测卡型、空闲设备和可用镜像选择，重名换名，不自动扩大设备或宿主权限。缺关键信息时集中确认。
4. 在容器内同时验证设备健康、可见性与目标框架导入。失败先查当前 Python、驱动兼容和设备映射，未通过不能报就绪。
5. 任务在容器执行。优先 `docker exec` 配合 `bash -ic`，沿用现有初始化，自动化不加 TTY。长任务用[启动模板](references/exec-and-monitor.md)后台运行，关闭 stdin，保存 PID、stderr、退出码及挂载目录日志。等服务实际就绪再跑客户端。
6. 同一宿主、容器和任务内核对进程、日志、产物和两次增量。有结构化记录用[状态核验](../../tools/job-status.md)。僵尸、零增量或进程消失都不证明完成。禁止全盘扫描和擅自清理他人进程。
7. 报告路由、执行节点与容器、镜像、卡号及总线、工作路径、脚本、已用时间、阶段、依据、退出码、日志与产物的宿主和容器路径。缺项标未知，交接时重新解析路由。
8. [VS Code](references/vscode-remote.md) 优先附加到已有容器。远端模型配置用 `remote-agent-config`，测试脚本用 `simple-test-scripts`，专用服务流程用 `tecovllm-workflow`。
