# Work Skills

分层管理的个人 Agent 插件与技能仓库：将**普适工程底座**与**高频领域工具**、**低频运维包**、**历史归档**彻底解耦，避免上下文膨胀与多端漂移。

## 仓库结构

| 目录 / 插件 | 默认状态 | 定位 | 包含内容 |
|---|---|---|---|
| [plugins/core-stack](plugins/core-stack/README.md) | **Enabled** | 大脑层 · 普适工程底座（跨项目/语言通用） | `rules/AGENTS.md`（5 条常驻底线）、`/change-mode`（总入口 + 6 剧本 + `worker.md`）、`/verify-numbers`、`/interrogate`、`/handoff`、`/retro` |
| [plugins/gpu-infer-kit](plugins/gpu-infer-kit/README.md) | **Enabled** | 手脚层 · 高频 GPU/推理主力工具 | `tecovllm-workflow`、`llm-prof`、`vllm-phase-profiler`、`simple-test-scripts`、`remote-dev`、`who-use-gpu` |
| [plugins/sec-audit-kit](plugins/sec-audit-kit/README.md) | **Enabled** | 安全层 · 白盒 SAST 审计与漏洞申报打包 | `cleancode-audit`、`vuln-report-pack` |
| [plugins/env-ops-kit](plugins/env-ops-kit/README.md) | **Disabled** | 运维层 · 低频远程环境配置与排障 | `codex-remote-setup`、`remote-agent-config`、`cc-switch-claude-401`、`install-vscode-server` |
| [plugins/dcu-blas-kit](plugins/dcu-blas-kit/README.md) | **Disabled** | 专项层 · 海光 DCU BLAS GEMM 对比 | `blas-compare`、`blaslt-compare` |
| [archive/](archive/README.md) | 不加载 | 历史归档（已被新版替代） | `prof-analy`、`ssh-docker`、`reliable-task-execution` |

## 一键安装 / 同步

使用 [scripts/install.sh](scripts/install.sh) 通过软链挂载，修改仓库即实时生效，彻底告别多端拷贝漂移：

```bash
# Antigravity（推荐：挂载全部 4 个插件，并自动关闭默认 disabled 的两个插件包）
bash scripts/install.sh --target agy

# Claude Code / Codex（仅挂载默认启用的 core-stack + gpu-infer-kit；加 --all 含低频包）
bash scripts/install.sh --target claude
bash scripts/install.sh --target codex

# 预览动作但不修改文件系统
bash scripts/install.sh --target agy --dry-run
```

## 按需开关低频插件（Antigravity）

```bash
agy plugin enable env-ops-kit     # 配新机器 / 修远程代理或 401 时开启
agy plugin disable env-ops-kit    # 用完关闭，日常零上下文占用

agy plugin enable dcu-blas-kit    # 跑海光 DCU rocBLAS / hipBLASLt 单测时开启
agy plugin disable dcu-blas-kit
```

## 日常使用约定

- **小问题 / 查卡 / 闲聊**：直接提问，无需斜杠；`core-stack/rules/AGENTS.md` 5 条底线全程自动保护。
- **正经工程任务**（修 Bug / 改代码 / 跑对比实验 / 深度源码调研）：开头加 **`/change-mode`**，自动匹配剧本并按需驱动手脚层工具。
- **单点把关与复盘**：直接调用 **`/verify-numbers`**（核对实验数据）、**`/interrogate`**（交付前对抗审 diff）、**`/handoff`**（长会话/中断断点交接）或 **`/retro`**（任务后复盘并提出 skill/环境最小优化提案，确认后再落盘）。

## License

MIT
