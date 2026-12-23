---
name: who-use-gpu
description: 查询远程节点上"哪张加速卡被哪个容器占用"。当用户问"XX节点占用物理卡N的容器叫什么"、"谁占用了某张卡"、"GPU/卡 反查容器"、"某节点卡的使用情况/哪张卡在用"时使用；支持太初卡节点（teco-smi，/dev/tcaicard*）和 NVIDIA 节点（nvidia-smi）两类，自动 SSH、按卡找进程 PID、用 docker top 反查容器名。用户没给节点 IP 时必须先询问节点 IP。
---

# 查询占用加速卡的容器

目标：回答“节点 X 的物理卡 N 被哪个容器占用”。思路是 **卡 → 占用进程 PID → 反查容器名**。
不要靠 `docker inspect` 的设备映射判断——实际节点上的容器几乎全是 privileged 且 `HostConfig.Devices`/`DeviceRequests` 为空，看不出来；只能按进程反查。

## 1. 确认参数

- **节点**：IP 或 SSH 别名。用户请求里没写节点时，直接向用户询问一次；已写明则不要再问。
- **卡号**：可选。给了就只查该卡；没给或问法是“哪些卡在用/使用情况”，则扫全部卡输出完整映射。
- **卡号口径**：监控工具 Index 从 **0** 开始（`teco-smi` 的 Index 1 = 第二张物理卡）。回答时同时给出 `Bus-Id` 和 `Index`，避免歧义。

## 2. 优先运行固化脚本

本技能已固化为 `scripts/who-use-gpu.sh`。**脚本路径要相对本 `SKILL.md` 所在目录解析**（不要相对用户项目 CWD 写 `scripts/who-use-gpu.sh`）：

```bash
S="<当前加载的 who-use-gpu SKILL.md 所在目录>"
bash "$S/scripts/who-use-gpu.sh" <节点IP或ssh别名> [卡Index ...]
```

脚本自动完成：裸 IP 匹配 `~/.ssh/config` 别名（自动携带 Port/ProxyJump/IdentityFile）、探测卡型（teco/nvidia）、按卡找进程 PID、`docker top` + `/proc/<PID>/cgroup` 反查容器名，并输出结论行和证据表。

脚本失败、权限受限或输出异常时，读取 [手工兜底步骤](references/manual-fallback.md) 逐步执行并核对。

## 3. 回答格式

直接给结论 + 一张证据表：

| 卡 Index | Bus-Id | 显存占用 | PID | 进程 | 容器名 |
|---|---|---|---|---|---|
| 1 | 00000000:34:00.0 | 14318MB | 3730222 | VLLM | vllm0251-alice-dev |

- 其余卡 `0MB` 可一句话带过（“其余卡均为空”）；同卡多进程、多容器共卡时逐行列出；查不到所属容器时标明“宿主机进程，不属于容器”。
- 末尾附一句口径说明（Index 从 0 起），消除“物理卡 1”的歧义。
