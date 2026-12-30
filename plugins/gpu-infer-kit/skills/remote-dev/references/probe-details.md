# 节点摸底细则（按需读取）

配合 `SKILL.md` 第 2 节使用：仅在需要查询卡占用与驱动、挂载映射/容器归属，或确认跨节点共享存储时读取。

## 按卡型查占用与驱动（只跑探测到的分支）

```bash
# 太初系（teco-smi 存在时）
ssh <别名> '/opt/tecoai/bin/teco-smi 2>&1 | head -80'
ssh <别名> '/opt/tecoai/bin/teco-smi --query-device driver_version --format csv -i 0 2>&1; dpkg -l 2>/dev/null | grep -i tecodriver || rpm -qa 2>/dev/null | grep -i tecodriver'

# NVIDIA（nvidia-smi 存在时）
ssh <别名> 'nvidia-smi --query-gpu=index,name,memory.used,memory.total,driver_version --format=csv,noheader; docker info 2>/dev/null | grep -i nvidia; command -v nvidia-ctk'
```

卡号口径：监控工具 Index 从 **0** 开始（`teco-smi` 的 Index 1 = 第二张物理卡），回答时同时给 `Bus-Id` 和 `Index` 避免歧义。

## 挂载与归属推断

```bash
# 容器内路径 ↔ 宿主路径——汇报路径时必须两边都给
docker inspect -f '{{range .Mounts}}{{.Source}} -> {{.Destination}}{{println}}{{end}}' <容器名>

# "哪些容器是我的"——docker 不记录创建者，靠两处对齐推断：
#   a) 容器名带用户名前缀   b) 挂载路径落在该用户目录下（$HOME 或集群的用户目录）
for c in $(docker ps -a --format '{{.Names}}'); do
  printf '%-28s %s\n' "$c" "$(docker inspect -f '{{range .Mounts}}{{.Source}} {{end}}' $c \
    | tr ' ' '\n' | grep -oE "/(home|data|mnt|sdata|nfsdata)/[a-z0-9_.-]+" | sort -u | tr '\n' ',')"
done
```

归属结论要标注是**推断**（命名前缀 + 挂载点两处对上才可信），不要当成 docker 记录的创建者。

## 存储是否跨节点共享

决定“这个路径能不能在别的节点上直接看”：

```bash
ssh <别名> 'df -h <路径>; findmnt -no SOURCE,FSTYPE <路径>; hostname'
```

同一路径在多台节点上落在同一个文件系统（gpfs/nfs/ceph 等）时，**同一路径在多节点可见**——不能用路径推断结果出自哪台节点，必须用 `hostname` 确认。

## 远端身份及 Docker 只读检查

```bash
ssh -o BatchMode=yes -o ConnectTimeout=15 <别名> '
  echo "=== 卡型 ==="; command -v nvidia-smi; command -v teco-smi; ls /opt/tecoai/bin/teco-smi 2>/dev/null
  echo "=== docker ==="; docker --version 2>&1
  echo "=== 身份 ==="; hostname; whoami; echo "$HOME"
  echo "=== 容器 ==="; docker ps -a --format "table {{.Names}}\t{{.Image}}\t{{.Status}}" 2>&1 | head -40
  echo "=== 进程概览 ==="; ps -eo pid,etime,pcpu,comm --sort=-pcpu 2>/dev/null | head -12
'
```

Docker 无权限时仅在已有授权范围内检查可用的非交互权限，不代装软件。容器里验证 NVIDIA 环境时，在已选 Python 环境检查 CUDA 可用性、卡数与实际设备编号，保留容器端退出码。
