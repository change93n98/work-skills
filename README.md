# Work Skills v0.7

5 个插件、25 个技能保留原名。先用 `python -I -B scripts/rsi.py reduce --out ../skill-inventory` 检查重复与可执行规则。再按[三组消融实验](plugins/core-stack/skills/rsi/references/ablation.md)比较原说明、精简说明和仅公共约束。先锁定输入和验收标准，分别看实际 Token、时间和错误，实验不会自动删改技能。

[公共对照工具](scripts/shared/run_comparison.py)同时服务跨层分析与算子验收。原有命令继续可用。[任务状态核验](plugins/gpu-infer-kit/tools/job-status.md)可检查后台任务的退出状态与产物证据。

用 `python -I -B scripts/rsi.py effects report` 查看[知识复用和技能改进的效果](plugins/core-stack/skills/learn/references/effects.md)。普通任务按版本汇总耗时、失败、重试和纠正。独立验收允许自动配对并分开统计时间变化、修复错误和新增错误。实战、历史回放与模拟样例分开报告。

工作技能由 5 个插件组成。Windows、WSL 的 Codex 与 AGY 可以安装同一份经过核验的发行包。技能输入和产物保持各自格式，任务收尾通过 [统一证据协议](plugins/core-stack/skills/rsi/references/results.md) 进入本机 RSI。查库、实际采纳、效果验证和发布是不同步骤。

- 在仓库运行 `python -B scripts/rsi.py doctor` 检查所有技能的入口与代码结构。
- 使用 [统一安装与回滚](#快速安装与多端同步) 查看当前构建与链接。已部署的版本通过安装命令切换，不随源码工作区改动而改变。
- [DCU BLAS 工具](plugins/dcu-blas-kit/README.md) 提供设备识别、输入检查、分轮执行与同口径对比。需要设备的操作单独授权。

## 从 AI Infra 问题开始

| 手里的问题 | 使用入口 | 可以立即检查的证据 |
|---|---|---|
| 模型服务失败、OOM、吞吐或精度回退 | [ai-infra](plugins/gpu-infer-kit/skills/ai-infra/SKILL.md) | 触发与正常请求、按卡 KV 用量、单因素 A/B 数据 |
| 新算子开发、融合、移植或数值不符 | [kernel-dev](plugins/gpu-infer-kit/skills/kernel-dev/SKILL.md) | 独立参考、首个超差坐标、分派与负对照 |
| 训练卡住、loss 异常或恢复后漂移 | [train-debug](plugins/gpu-infer-kit/skills/train-debug/SKILL.md) | 同组通信记录、首个坏步、累积与优化器状态 |

已有 trace 可直接用 `llm-prof`。需要手册或历史依据时由 `kb-search` 查证。复验后用 `/learn task` 提炼知识和可重复的执行步骤，分别审核。完整用法见 [AI Infra 工具与离线检查](plugins/gpu-infer-kit/README.md)。

## Learn V0.9 · 从任务中学习

配置[本机归档规则](plugins/core-stack/skills/learn/references/curation.md)后，`/learn` 同时检查标题、词组、实战目录、修订和历史处理记录。相似案例先建议补充，已有完整记录则直接复用。遇到多个候选或目录不可验证时暂停推广。没有规则时继续使用原有单条复盘。

在本机配置[专题映射与双向引用](plugins/core-stack/skills/learn/references/topics.md)，可以给实战草案附上相关专题、案例、手册和已知冲突。审核通过后，案例归档和专题追加分别执行。已接入的整库备份保留同空间快捷入口，离线恢复只索引原页。检索时可用 `--related 5` 查看引用线索。

使用 [`/learn`](plugins/core-stack/skills/learn/SKILL.md) 提炼当前可见会话的经验，或用 `/learn task 任务编号或描述` 限定一项。知识草案与技能建议只在本机待审，技能建议按生产者进入独立 RSI 复核包。使用 `python scripts/rsi.py learn --help` 查看[命令行与事实输入](plugins/core-stack/skills/learn/references/input.md)。

有证据的修复、优化和方法按类别分流。知识复盘使用按来源确认的手册别名合并重复线索，并保留历史出处与样本。用 [归档流程](plugins/core-stack/skills/learn/references/archive.md) 审核单条内容，校验私有飞书目录、计划摘要、回读正文和索引版本。没有飞书配置也可使用本机学习。

```bash
python scripts/rsi.py learn session --input facts.json
python scripts/rsi.py learn task task-a --input facts.json
python scripts/rsi.py learn archive status
```

[跨任务反馈](plugins/core-stack/skills/learn/references/impact.md)分别跟踪资料检索、实际复用、后续效果和技能改进。用 `python scripts/rsi.py learn impact report` 查看结果。任务收尾只关联已核实的引用，用户和 Agent 需要根据真实产物确认应用及效果。历史重放、独立实战和模拟测试分开统计，回归证据在下一轮复核中单独提示。

## RSI 1.5 · 跨技能改进

用[多技能验收](plugins/core-stack/skills/rsi/references/portfolio.md)检查每个生产者的样本、产物和回归条件。通用变更可显式指定涉及的技能与最低覆盖数。重复样本、受控样例和未验证的回执不增加独立历史样本数。多组性能结果可用[配对检查](plugins/core-stack/skills/verify-numbers/references/paired.md)核对主指标与保护项。

用 [精简审计](plugins/core-stack/skills/rsi/references/reduce.md) 区分重复段落、可复用实现、知识资料和可执行检查。在仓库根目录运行 `python -B scripts/rsi.py reduce --out ../skill-audit-01`，输出目录必须是仓库外的新目录。只读检查不会改动被审技能。

在仓库根目录使用 Python 3.10+。无需启动服务。以下命令检查技能包、运行一组本地测试，并查看当前任务记录。

```bash
python scripts/rsi.py doctor
python scripts/test_rsi_repository.py
python scripts/rsi.py run --skill rsi --check local-tests -- python -B -m unittest discover -s plugins/core-stack/skills/rsi/scripts
python scripts/rsi.py status --skill rsi
```

新增技能会自动加入目录。用 `begin` 和 `end` 跟踪非命令任务，用 `feedback` 补齐事后成本和解决结果，用 `adoption` 记录实际采纳。通过 `queue`、`review`、`trial` 和 `release` 执行有证据的改进。用 `cycle` 比较下一轮复核策略。日常任务不自动上传或记录对话，账本留在本机用户目录。

[从任务记录到验收的操作示例](plugins/core-stack/skills/rsi/references/workflow.md) · [通用反馈协议](plugins/core-stack/skills/rsi/references/utility.md) · [可回滚发布](plugins/core-stack/skills/rsi/references/releases.md)

## 知识检索 V1.4 与复盘

已核实的归档页可按条目编号直达，见 [知识复用与对照](plugins/core-stack/skills/learn/references/effects.md)。原来的[阶段显存检查](plugins/gpu-infer-kit/skills/ai-infra/references/memory-phases.md)、[算子验收](plugins/gpu-infer-kit/skills/kernel-dev/references/validation.md)和[模型服务检查](plugins/gpu-infer-kit/skills/tecovllm-workflow/references/smoke.md)都可使用同一套效果记录。

支持[整个飞书 Wiki 空间的本机加密增量备份](plugins/core-stack/skills/kb-search/references/space-backup.md)。从空间根目录发现新增分类，按修订和资源摘要更新。完成归档后记录备份版本。可以在没有飞书服务、原始资料目录和在线索引的情况下，从独立密钥与版本仓库恢复到新目录并重建检索。

检索同名章节时可以用 `--prefer` 指定手册、版本和平台。已开通本机备份的来源支持[自动故障切换与恢复](plugins/core-stack/skills/kb-search/references/failover.md)。离线证据只覆盖已备份的目录和版本，不自动生成当前云端的知识缺口。

支持[独立本机加密备份、断网恢复和离线检索](plugins/core-stack/skills/kb-search/references/vault.md)。仅对显式开通的来源生效。离线恢复使用备份目录和单独保存的密钥，不依赖飞书凭据。

为明确开通的云端目录提供[增量快照、恢复点选择与回滚](plugins/core-stack/skills/kb-search/references/snapshots.md)。索引更新与备份排队在同一事务内完成。备份未通过校验时保留旧恢复点，历史选择不覆盖在线页面。

可让飞书 Wiki 作为主库，按授权目录[从云端重建索引或恢复独立快照](plugins/core-stack/skills/kb-search/references/cloud.md)。云端模式的检索和知识复盘不需要本地全文镜像。仍然支持只配置本地来源。

通过 `python scripts/rsi.py knowledge --help` 查看独立的知识复盘入口。已配置的收尾适配器按任务关联检索证据与通用发现报告。运行 `python scripts/rsi.py knowledge queue` 查看待审项。提案只保存在本机。飞书索引接收带修订号的变更记录，另可按配置检查近期编辑。[复盘、去重和增量索引说明](plugins/core-stack/skills/kb-search/references/review.md)。

## 整体架构

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/architecture-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="assets/architecture-light.svg">
  <img alt="Work Skills 分层插件架构与多端软链同步" src="assets/architecture-light.svg" width="100%">
</picture>

---

## 插件总览

| 目录 / 插件 | 默认状态 | 定位 | 包含内容 |
|---|---|---|---|
| [plugins/core-stack](plugins/core-stack/README.md) | **Enabled** | 通用工程基础能力 | `rules/AGENTS.md`、`/change-mode`、`/verify-numbers`、`/interrogate`、`/handoff`、`/kb-search`、`/learn`、`/rsi`、`/retro` |
| [plugins/gpu-infer-kit](plugins/gpu-infer-kit/README.md) | **Enabled** | 模型、算子、训练与推理诊断 | `ai-infra`、`kernel-dev`、`train-debug`、`tecovllm-workflow`、`llm-prof`、`vllm-phase-profiler`、`simple-test-scripts`、`remote-dev`、`who-use-gpu` |
| [plugins/sec-audit-kit](plugins/sec-audit-kit/README.md) | **Enabled** | 安全层 · 白盒 SAST 审计与漏洞申报打包 | `cleancode-audit`（在线/离线扫描、SARIF 聚类、白盒深审与批量 workflow）、`vuln-report-pack`（原生标题 Word、录屏压制、CNNVD/CVE 预检打包） |
| [plugins/env-ops-kit](plugins/env-ops-kit/README.md) | **Disabled** | 运维层 · 低频远程环境配置与排障 | `codex-remote-setup`、`remote-agent-config`、`cc-switch-claude-401`、`install-vscode-server` |
| [plugins/dcu-blas-kit](plugins/dcu-blas-kit/README.md) | **Disabled** | 专项层 · 海光 DCU BLAS GEMM 对比 | `blas-compare`、`blaslt-compare` |
| [archive/](archive/README.md) | 不加载 | 历史归档（已被新版替代） | `prof-analy`、`ssh-docker`、`reliable-task-execution` |

---

## 项目结构

<details>
<summary>点击展开完整目录树（5 Plugins · 25 Skills）</summary>

```text
work-skills/
├── README.md                              # 仓库总览、架构图与多端使用说明
├── assets/
│   ├── architecture-light.svg             # 仓库整体架构图（浅色主题）
│   └── architecture-dark.svg              # 仓库整体架构图（深色主题）
├── scripts/
│   └── install.sh                         # 多端安装入口及 Claude 兼容模式
├── plugins/
│   ├── core-stack/                        # [Enabled] 普适工程规范与工作流底座
│   │   ├── plugin.json
│   │   ├── README.md
│   │   ├── rules/AGENTS.md                # 5 条常驻工程守则
│   │   └── skills/
│   │       ├── change-mode/               # 单入口任务路由（含 6 套场景剧本）
│   │       ├── verify-numbers/            # 实验/基准数据变量控制与核验
│   │       ├── interrogate/               # 提交前对抗审查
│   │       ├── handoff/                   # 长会话断点交接快照
│   │       ├── learn/                     # 整次会话或指定任务的知识与技能提案
│   │       ├── kb-search/                 # 统一检索本地资料与飞书知识库
│   │       ├── rsi/                       # 通用证据检索与逐项复核
│   │       └── retro/                     # 任务后复盘与 skill 优化提案
│   ├── gpu-infer-kit/                     # [Enabled] AI Infra 与性能分析
│   │   ├── plugin.json
│   │   ├── README.md
│   │   └── skills/
│   │       ├── ai-infra/                  # 跨层故障、量化、时延与容量对照
│   │       ├── kernel-dev/                # 算子实现、独立参考与分派验证
│   │       ├── train-debug/               # 多卡通信、训练数值、续训
│   │       ├── tecovllm-workflow/         # T100/H100 容器、vLLM 服务、精度/性能/抓 prof
│   │       ├── llm-prof/                  # Perfetto/Trace 算子分类与跨硬件对比 XLSX
│   │       ├── vllm-phase-profiler/       # PHASE_GRAPH 阶段与 Graph 模式标注
│   │       ├── simple-test-scripts/       # 极简原生服务/性能脚本构建
│   │       ├── remote-dev/                # SSH 远程容器管理、任务派发与进度追踪
│   │       └── who-use-gpu/               # 物理加速卡反查占用容器（T100 / NVIDIA）
│   ├── sec-audit-kit/                     # [Enabled] 开源安全审计与漏洞申报打包
│   │   ├── plugin.json
│   │   ├── README.md
│   │   ├── assets/                        # pipeline-light.svg / pipeline-dark.svg
│   │   └── skills/
│   │       ├── cleancode-audit/           # 纯 CPU CleanCode 扫描 + 白盒深审 + 查重
│   │       │   ├── SKILL.md
│   │       │   ├── references/            # AI 框架审计清单 & cc-scanner 排错手册
│   │       │   ├── scripts/               # stage_repo.py / parse_sarif.py
│   │       │   └── workflows/             # batch_audit.py（多仓并行初筛模板）
│   │       └── vuln-report-pack/          # 规范化 Word 报告 + 录屏压制 + 申报预检打包
│   │           ├── SKILL.md
│   │           ├── references/            # CNNVD 3 步填报红线 & GitHub Advisory 模板
│   │           └── scripts/               # build_report_docx.py / compress_video.py / preflight_pack.py
│   ├── env-ops-kit/                       # [Disabled] 低频远程环境运维包
│   │   ├── plugin.json
│   │   └── skills/                        # codex-remote-setup / remote-agent-config / cc-switch-claude-401 / install-vscode-server
│   └── dcu-blas-kit/                      # [Disabled] 海光 DCU BLAS 单测对比包
│       ├── plugin.json
│       └── skills/                        # blas-compare / blaslt-compare
└── archive/                               # 历史归档（不参与安装加载）
```

</details>

---

## 快速安装与多端同步

Python 3.10+。从自己的受信源检出版本后，先预览，再激活。运行时和个人状态分开。Codex 的默认集合由插件清单决定，--all 另装可选包。AGY 安装全部插件目录，已启用和禁用状态由本机管理，安装后通过 `agy plugin list --json` 核对。相同包重复安装无变化。仅首次接管旧版受管链接和 AGY 迁移副本时，在核对位置后加 --adopt。其他同名目录保持不动并报告冲突。

```bash
git clone https://github.com/change93n98/work-skills.git
cd work-skills
python -I -B scripts/workskills.py install --target both --all
python -I -B scripts/workskills.py install --target both --all --apply
python -I -B scripts/workskills.py check --target both --all
```

Windows 可用 `./scripts/install.ps1 -Target both -All` 预览，加 -Apply 激活。WSL 使用 python3，或 `bash scripts/install.sh --target both --all --dry-run` 预览，去掉 --dry-run 执行。原 Claude 链接安装保留在 `bash scripts/install.sh --target claude`，不参与本次统一部署。

### 同包部署

```bash
python -I -B scripts/workskills.py build --out ../release-v03
python -I -B scripts/workskills.py install --bundle ../release-v03 --target both --all --apply
python -I -B scripts/workskills.py rollback <backup-id>
python -I -B scripts/workskills.py rollback <backup-id> --apply
```

build 只打包 Git 索引中的 VERSION、plugins 和 scripts。构建前审阅暂存区。检查输出的完整 build 摘要，在另一端从同一受信任目录安装并比较。摘要用于检查内容一致性，不能鉴别发布者。同步的内容不含凭据、原始业务数据或个人账本。

- 当前运行目录为 `~/.codex/rsi-auto`。安装按需接管当前用户的技能与插件链接，为 Codex 追加受管规则，保留已有个人规则。AGY 由 core-stack 的规则接入。宿主已加载的会话可能需要新开会话。旧版私有 catalog_retry.py 如存在仅在原机器保留。
- 备份保留在 `~/.codex/work-skills/backups`。变更按事务逆序回滚，保留回退前文件。遇到中断先用安装记录里的 backup-id 预览恢复。若个人文件已经改变，先人工核实。切换运行时不覆盖 `~/.codex/rsi-state`、知识库配置和历史记录。
- 回放测试使用独立 --state，保留输入摘要、构建、样本分组与可复核报告。运行 `python -B -m unittest discover -s scripts` 检查包装、部署及证据交接。

## 按需开关插件（Antigravity）

```bash
# 低频包：用时开启、用完关闭，平时零上下文占用
agy plugin enable env-ops-kit
agy plugin disable env-ops-kit

agy plugin enable dcu-blas-kit
agy plugin disable dcu-blas-kit

# 安全审计包：默认开启，如阶段性不做审计也可随时关闭
agy plugin disable sec-audit-kit
agy plugin enable sec-audit-kit
```

---

## 常用场景使用指南

### 1. 日常工程与代码审查（`core-stack`）

- **日常问答 / 查卡 / 简单改动**：直接提问，`core-stack/rules/AGENTS.md` 的 5 条底线全程生效。
- **复杂工程任务**（修 Bug / 新功能 / 性能实验 / 深度源码调研）：输入 **`/change-mode <任务>`**，自动匹配剧本并按需驱动手脚层工具。
- **单点工具**：
  - **`/verify-numbers`**：核对吞吐/精度对比实验的控制变量与异常项；
  - **`/interrogate`**：提交/合入前做基于代码与执行证据的对抗审查；
  - **`/handoff`**：长会话暂停或交接前生成紧凑续跑快照；
  - **[`/learn`](plugins/core-stack/skills/learn/SKILL.md)** 提炼有证据的可复用经验和技能改进建议。
  - **[`/kb-search`](plugins/core-stack/skills/kb-search/SKILL.md)** 按[个人配置](plugins/core-stack/skills/kb-search/references/sources.md)只读检索本地资料与飞书知识库，返回原文片段、版本和可核对的出处。
  - **`/retro`**：任务完成后复盘摩擦点，产出可落地的 skill/脚本改进提案。
  - **[`/rsi`](plugins/core-stack/skills/rsi/SKILL.md)** 支持跨技能证据复核、Retro 提案、[隔离试验](plugins/core-stack/skills/rsi/references/trials.md)、[反馈学习](plugins/core-stack/skills/rsi/references/policies.md)和[按影响、解决概率及成本选择复核项](plugins/core-stack/skills/rsi/references/utility.md)。获得授权后可[发布版本、检查状态或回滚](plugins/core-stack/skills/rsi/references/releases.md)。

### 2. GPU / 加速卡推理与性能分析（`gpu-infer-kit`）

- **查卡归属**：直接说“查下 `<节点>` 物理卡 N 被哪个容器占用”（触发 `who-use-gpu`）。
- **远程容器与任务**：直接说“在 `<节点>` 准备开发容器 / 看下任务进度”（触发 `remote-dev`）。
- **T100 / H100 vLLM 全流程**：建容器、拉服务、跑提测精度/性能基准及常规抓 prof（触发 `tecovllm-workflow`）。
- **Profiling 算子分析**：
  - 已有 Perfetto XLSX / trace 分类或跨硬件对比 → `llm-prof`；
  - 需要给 vLLM/SDAA trace 注入 `PHASE_GRAPH` 阶段与 Graph 模式标注 → `vllm-phase-profiler`。

### 3. 开源白盒安全审计与漏洞申报打包（`sec-audit-kit`）

- **运行前参数配置**（本仓库为公开仓库，严禁硬编码内网地址与凭据）：
  ```bash
  export CLEANCODE_SERVER_URL="http://<cleancode-host>:<port>"
  export CLEANCODE_PROJECT="<project-name>"
  export CLEANCODE_TOKEN_FILE="/path/to/chmod-600-token-file"
  ```
- **扫描、白盒深审与查重（`cleancode-audit`）**：
  - 对话直接触发：“用纯 CPU 容器对 `<repo>` 执行 CleanCode 在线扫描并筛出高危未公开候选”；
  - 独立脚本：`stage_repo.py`（源码裁剪排除 `tests/docs` + 生成脱敏 YAML）、`parse_sarif.py`（SARIF/JSON 聚类去重）；
  - 多仓库并行初筛（Antigravity）：通过 `run_workflow` 调用 `plugins/sec-audit-kit/skills/cleancode-audit/workflows/batch_audit.py`。
- **规范化 Word 报告与 CNNVD / CVE 申报打包（`vuln-report-pack`）**：
  - 对话直接触发：“把这份漏洞分析转成带导航标题的 Word 报告、压制录屏并做 CNNVD 字数与脱敏预检打包”；
  - 独立脚本依赖：`pip install pyyaml python-docx`（压制录屏需 `ffmpeg`），依次调用 `build_report_docx.py` → `compress_video.py` → `preflight_pack.py`。

---

## 维护约定

1. **按域归档，避免巨型单插件**：高频日常工具与低频专项工具分离，低频插件在 `plugin.json` 中声明 `"disabled": true`。
2. **公有仓库脱敏红线**：禁止提交任何内网 IP、企业域名、个人邮箱/账号、平台 Token、密码及未公开漏洞细节；所有环境参数统一通过环境变量或 CLI 入参注入。
3. **单一真相源**　从同一受信版本生成发行包，部署后核对构建摘要与链接。

## License

MIT
