# 手工兜底步骤（仅脚本失败或输出异常时使用）

优先使用 `scripts/who-use-gpu.sh`。仅当脚本不可用、失败或需要逐项复核时按以下四步手工执行。

## 1. 连接节点

1. 先在 `~/.ssh/config`（含 `Include`）里查找该 IP 对应的 Host 块，用**别名**连接（别名自动携带 `Port` / `ProxyJump` / `IdentityFile`，裸 IP 直连可能漏掉端口或跳板机）。
2. 找不到别名时才用 `ssh -o BatchMode=yes <ip>` 兜底。
3. 若 `~/.ssh/config` 保留了端口转发配置，stderr 出现 `Warning: remote port forwarding failed ...` 属正常，按退出码和输出判断连接是否成功。

## 2. 找占用卡的进程

先探测卡类型：

```bash
ssh -o BatchMode=yes <别名> 'command -v nvidia-smi; ls /opt/tecoai/bin/teco-smi 2>/dev/null; command -v sdaa-smi'
```

**太初卡节点**（有 `/opt/tecoai/bin/teco-smi`）：

```bash
ssh -o BatchMode=yes <别名> '/opt/tecoai/bin/teco-smi 2>&1 | head -80'
```

解析输出两段：上半段是各卡 `Index`/`BusId`/显存总量，下半段 `Processes:` 表是 `Device | PID | Process name | Memory Usage`——`Device` 即卡 Index。若报 `Permission denied`，改试 `sudo -n /opt/tecoai/bin/teco-smi`。

**NVIDIA 节点**：

```bash
ssh -o BatchMode=yes <别名> 'nvidia-smi --query-gpu=index,gpu_uuid --format=csv,noheader; nvidia-smi --query-compute-apps=gpu_uuid,pid,used_memory --format=csv,noheader'
```

用 `gpu_uuid` 把进程对回卡 index。目标卡没有任何进程（或 `0MB`）→ 直接回答“无占用”并列出各卡占用概览，不必查容器。

## 3. PID 反查容器名

对每个 PID（注意嵌套引号，整段单引号包住，内部 `awk` 用转义）：

```bash
ssh -o BatchMode=yes <别名> 'PID=<目标PID>; for c in $(docker ps -q); do n=$(docker inspect -f "{{.Name}}" $c | sed "s#^/##"); docker top $c 2>/dev/null | awk -v P=$PID "{print \$2}" | grep -qx "$P" && echo "$n"; done'
```

- 一个 PID 通常只属于一个容器。`docker top` 不可用时的兜底：`grep -o "docker[-/].*" /proc/<PID>/cgroup`，从 cgroup 路径取容器 ID，再 `docker ps --no-trunc | grep <容器ID前12位>` 得到名字。
- `docker ps` / `docker top` 报 `permission denied` → 整段改用 `sudo -n docker ...` 重试（同 `remote-dev` 约定）。不重试会把容器内进程误判成“宿主机进程”；cgroup 兜底也依赖 `docker ps` 把容器 ID 映射成名字。
- 查不到所属容器 → 如实标注“宿主机进程，不属于容器”。
