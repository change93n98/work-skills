# CleanCode CLI (`cc-scanner`) 实操与排错手册

基于实测验证总结（覆盖 `cc-scanner 2.3.3` / `falma 2.1.0` 规则引擎及早期版本差异）。

## 1. CLI `--token` 与 `--phase` 契约

- `scan`、`all`、`upload` 三个阶段都要求命令行传入**非空** `--token` 参数。
- YAML 配置文件中的 `platform.token` 字段仅为结构保留，**不用于实际鉴权**，因此 YAML 中一律保留占位符（如 `"REPLACE_AT_RUNTIME"`），绝不填写真实令牌。
- `--phase scan` 完全离线，不会访问平台服务器，传入任意非空占位字符串即可；`--phase all` 和 `--phase upload` 必须传入有效的平台 Token。

## 2. 安全注入与销毁 Token（推荐范式）

```bash
# 仅限当前用户可读的临时文件，退出自动删除
TOKEN_FILE="$(mktemp)"
chmod 600 "$TOKEN_FILE"
trap 'rm -f "$TOKEN_FILE"' EXIT

# 交互输入或由安全通道写入，避免出现在 shell history 与 ps 参数之外的持久化文件
read -rsp "CleanCode Token: " _tok; printf '%s' "$_tok" > "$TOKEN_FILE"; unset _tok; echo

LC_ALL=C.UTF-8 cc-scanner \
  --config /workspace/configs/target.yaml \
  --phase all \
  --token "$(cat "$TOKEN_FILE")"
```

验证零残留：检查配置文件、日志目录和工作目录确认无 Token 字串落盘。

## 3. 常见问题速查

| 现象 | 根因 | 处理方式 |
|---|---|---|
| 终端摘要中文显示为 `?????` | 精简 Linux 容器默认 `LANG=POSIX` | 执行命令前显式设置 `LC_ALL=C.UTF-8`（或在容器 `docker exec -e LC_ALL=C.UTF-8`） |
| 平台连接超时或拒绝连接 | 当前节点无法直连内网平台端口 | 先 `curl -sI --max-time 5 "$CLEANCODE_SERVER_URL"` 探测；不通则切至路径 2B（`--phase scan` 离线扫 + 内网机 `--phase upload`） |
| 超大仓库扫描过慢或告警噪声明显 | 包含 `tests/`、`docs/`、`benchmarks/`、`third_party/` | 先用 `scripts/stage_repo.py` 裁剪非核心目录，或按 `--subpaths` 拆分子包分别扫描 |
| 旧版 Pysa 引擎在超大 Python 函数卡死 | 早期 `v2.1.0` 使用 Pyre/Pysa（38 规则） | 优先升级至 `cc-scanner 2.3.3+`（`falma 2.1.0`，251 Python 规则，无需 `PYSA_PIP_INSTALL_PROJECT=0`）；若只能用旧版则对超大单函数临时排除或分包 |
| 容器误占加速卡影响他人训练/推理 | 复用了带 `--gpus` / `--device` 的开发容器 | SAST 为纯 CPU 静态分析，务必创建独立无 GPU、非特权容器 |

## 4. 在线 / 离线 / Web 三模式对比

| 模式 | 适用场景 | 是否需真 Token | 优点 |
|---|---|---|---|
| **CLI 在线 (`--phase all`)** | 扫描节点可直连内网平台（**首选**） | 是（运行时注入） | 单步完成扫描 + 自动上传，无需人工搬运产物 |
| **CLI 离线 (`scan` → `upload`)** | 扫描节点在隔离区，无法直连内网平台 | `scan` 不需要；`upload` 需要 | 适配断网/隔离环境，可本地留存完整产物 |
| **Web 界面上传** | 小体积源码包偶发单次扫描 | Web 登录态 | 无需部署 CLI，但不适合大仓裁剪和自动化批处理 |
