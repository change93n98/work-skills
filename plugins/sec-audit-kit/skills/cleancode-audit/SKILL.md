---
name: cleancode-audit
description: >
  开源框架白盒安全审计与 SAST 扫描工作流：在纯 CPU（0 GPU）容器内执行 CleanCode CLI 在线一键扫描（--phase all）或离线两段式扫描（--phase scan → --phase upload），完成源码分包裁剪、SARIF 告警聚类去重、AI 推理/训练框架白盒调用链深审、Git Tag 精确版本回溯、CVE/GHSA/CNNVD 公开库查重，以及可选多仓库 run_workflow 并行初筛。
  Use when: 扫描开源代码仓库、配置/运行 CleanCode、筛查 SAST/SARIF 告警、白盒源码挖洞与调用链审计、确认漏洞影响版本区间、查重 CVE/GHSA/CNNVD。
  Don't use for: 生成最终 Word 申报报告、压制录屏或打 CNNVD 申报包（转 vuln-report-pack）；编写或执行针对未修复漏洞的自动化利用脚本（严格防御与人工把关边界）。
---

# CleanCode 白盒安全审计工作流 (`cleancode-audit`)

面向开源 AI 推理/训练框架及 Python/C++ 项目的防御性源码安全审计技能。默认以**零 GPU 占用、参数化无硬编码、可审计证据链**为原则。

## 核心硬约束

1. **纯 CPU 执行（0 GPU 占用）**：代码静态分析不依赖任何加速卡。远程容器必须禁用 GPU 映射与 `--privileged`，仅挂载独立工作目录。
2. **凭据最小暴露**：CleanCode Token 仅通过运行时 `--token "$(cat "$TOKEN_FILE")"`（`chmod 600` 临时文件 + `trap 'rm -f ...' EXIT`）注入，**严禁写入 YAML、脚本、日志、飞书或 Git 仓库**。
3. **防御与人工把关边界**：本技能仅负责源码扫描、白盒调用链分析、影响版本回溯、查重与防御性修复建议。隔离环境复现验证、录屏与对外提交均保留人工确认关口；不编写或执行针对未公开漏洞的自动化攻击/利用脚本。
4. **先读参考再排错**：遇到 `cc-scanner` 参数、Token 契约、字符集乱码或规则差异，先读 [cc-scanner-troubleshooting.md](references/cc-scanner-troubleshooting.md)。

## 输入参数（全量参数化）

开始前向用户确认或从环境变量获取以下信息（不要猜内网地址或项目名）：

- `TARGET_REPO`：Git URL 或本地仓库路径（及目标 commit / tag）
- `SCAN_MODE`：`online`（能直连内网 SAST 平台，首选）或 `offline`（隔离机扫描，回内网补传）
- `CLEANCODE_SERVER_URL` / `CLEANCODE_PROJECT`：内网平台地址与归属项目名
- `SCAN_NODE`（如远程执行）：SSH 节点别名（通过 `ssh-skill` / `remote-dev` 访问，不手写裸 `ssh`）

---

## 阶段 1：纯 CPU 容器与源码分包准备

1. **容器准备**（远程执行时配合 `remote-dev` / `ssh-skill`）：
   - 复用或创建无 GPU、非特权的 CPU 容器，挂载持久化工作目录（如 `/workspace`）。
   - 确认容器内已安装对应版本的 `cc-scanner`（如 v2.3.3+，`falma` Python 规则引擎），且执行命令时强制设置 `LC_ALL=C.UTF-8` 防止中文摘要乱码。
2. **源码裁剪与 YAML 生成**：使用内置脚本 [stage_repo.py](scripts/stage_repo.py) 排除测试、文档与 benchmark 噪声，必要时将超大仓库按子模块分包：

```bash
python3 scripts/stage_repo.py \
  --repo /workspace/repos/<repo> \
  --out-dir /workspace/staged/<repo> \
  --yaml-out /workspace/configs/<repo>.yaml \
  --server-url "${CLEANCODE_SERVER_URL}" \
  --project "${CLEANCODE_PROJECT}" \
  --task-name "<repo>-online-<short-sha>" \
  --phase all
```

- YAML 中 `platform.token` 一律保留占位符，实际鉴权只走 CLI `--token` 参数。

---

## 阶段 2：双路径 SAST 扫描（在线首选 / 离线回退）

先探测扫描节点到 `${CLEANCODE_SERVER_URL}` 的 HTTP 连通性，按结果分流：

### 路径 2A：在线一键扫描（直连内网，推荐首选）

```bash
LC_ALL=C.UTF-8 cc-scanner \
  --config /workspace/configs/<repo>.yaml \
  --phase all \
  --token "$(cat "$CLEANCODE_TOKEN_FILE")"
```

- 单步完成源码分析与自动上传；执行完成后确认退出码为 `0`、`lastStage=UploadStep`，并立即清理临时 Token 文件。

### 路径 2B：离线两段式扫描（无法直连内网平台时回退）

1. **离线扫描**（不连接平台，可用任意非空占位 token）：
   ```bash
   LC_ALL=C.UTF-8 cc-scanner \
     --config /workspace/configs/<repo>.yaml \
     --phase scan \
     --token "offline-placeholder"
   ```
2. **回内网补传**（将工作目录打包/同步到可连平台的内网机器，注入真实 Token）：
   ```bash
   LC_ALL=C.UTF-8 cc-scanner \
     --config /workspace/configs/<repo>.yaml \
     --phase upload \
     --token "$(cat "$CLEANCODE_TOKEN_FILE")"
   ```

---

## 阶段 3：SARIF 告警聚类初筛

对本地产出或平台导出的 SARIF / JSON 结果运行 [parse_sarif.py](scripts/parse_sarif.py)，自动过滤测试目录误报、按 `severity + rule + file` 聚类去重并输出优先审计清单：

```bash
python3 scripts/parse_sarif.py \
  --input /workspace/work/<task> \
  --top 40 \
  --format md \
  --output /workspace/work/<task>/triage_top40.md
```

优先保留顺序：
1. **外部网络可达入口**（HTTP/OpenAI 兼容 API、RPC/ZeroMQ/gRPC、WebUI/Proxy、Webhook）
2. **文件/路径/命令/反序列化汇聚点**（`open`/`write`/`tarfile`/`pickle`/`torch.load`/`subprocess`/`eval`/动态模块加载）
3. **鉴权与边界缺失**（管理面接口无鉴权、类型判断绕过、SSRF）

---

## 阶段 4：白盒深审、版本回溯与公开库查重

严格对照 [ai-framework-audit-checklist.md](references/ai-framework-audit-checklist.md) 逐条核验高优候选，每条最终保留的候选都必须具备完整证据链：

1. **完整调用链证据**（`file:line`）：
   - Source（外部可控输入）→ Transform/Validation（缺失或可绕过的校验）→ Sink（危险操作）→ 默认配置/启动条件（说明是否默认暴露、是否需额外开关或权限）。
2. **Git Tag 精确版本区间回溯**：
   - 使用 `git log -S` / `git blame` / `git tag --contains <introducing-commit>` 定位引入 commit 与当前最新 tag / `main` 状态。
   - 若上游 `main` 已修复，精准记录修复 commit / PR 与最后一个受影响 tag。
3. **公开漏洞库交叉查重**（必须三源核验，避免重复申报）：
   - GitHub Security Advisories (`github.com/<org>/<repo>/security/advisories`) 与对应 PR/Issue
   - NVD / CVE 数据库
   - CNNVD 公开检索
   - 明确结论：`Net-New（未公开）` / `Duplicate（附已有 CVE/GHSA 编号）` / `Won't-Fix（设计预期）`。
4. **分级输出**：按 `P0`（默认/常见配置下远程可触发 RCE/任意文件读写/鉴权绕过/SSRF）、`P1`（需特定参数或内网条件）、`P2`（低影响/防御纵深）汇总。

---

## 多仓库并行初筛（可选 `run_workflow`）

当一次性审计 3 个以上开源框架时，参考 [workflows/batch_audit.py](workflows/batch_audit.py)，通过 `run_workflow` 工具传入仓库列表与预算上限，并行执行白盒风险面初筛与 CVE 查重，再统一聚合排序。

---

## 阶段 5 衔接与台账同步

- **人工验证关口**：将 P0 候选的调用链、默认暴露条件、防御性检查要点交付给用户，在独立隔离靶机中由人工确认可复现性并完成录屏留证。
- **台账同步**：经用户确认后，可通过 `lark-doc` 将筛选结果同步到团队飞书漏洞主表（状态流转：`待验证 → 已申报 → 研判通过`）。
- **进入打包申报**：一旦某条漏洞完成人工验证，切换到 **`vuln-report-pack`** 技能生成规范 Word 报告、压制录屏并完成 CNNVD / GitHub Advisory 申报打包。
