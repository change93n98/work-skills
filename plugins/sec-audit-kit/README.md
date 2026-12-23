# Security Audit & Vulnerability Packaging Kit (`sec-audit-kit`)

面向开源 AI 推理/训练框架与 Python 项目的防御性白盒安全审计与规范化漏洞申报插件，可与 `plugins/core-stack`、`ssh-skill` / `remote-dev` 及 `lark-doc` 无缝协作。

## 端到端工作流

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/pipeline-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="assets/pipeline-light.svg">
  <img alt="sec-audit-kit 端到端安全审计与申报打包流程" src="assets/pipeline-light.svg" width="100%">
</picture>

## 目录结构

<details>
<summary>点击展开插件完整目录树</summary>

```text
plugins/sec-audit-kit/
├── plugin.json
├── README.md
├── assets/
│   ├── pipeline-light.svg                         # 端到端流程图（浅色主题）
│   └── pipeline-dark.svg                          # 端到端流程图（深色主题）
└── skills/
    ├── cleancode-audit/
    │   ├── SKILL.md                               # 在线(--phase all)/离线双路径 SOP + 白盒漏斗
    │   ├── references/
    │   │   ├── ai-framework-audit-checklist.md    # AI 框架高频风险面、Git Tag 回溯与三源查重
    │   │   └── cc-scanner-troubleshooting.md      # cc-scanner 2.3.3 Token 契约与常见排错
    │   ├── scripts/
    │   │   ├── stage_repo.py                      # 源码分包裁剪 & 脱敏 YAML 生成
    │   │   └── parse_sarif.py                     # SARIF / JSON 告警去重与优先级聚类
    │   └── workflows/
    │       └── batch_audit.py                     # 可选：Antigravity run_workflow 多仓并行初筛
    └── vuln-report-pack/
        ├── SKILL.md                               # CNNVD 3 步申报 + GitHub Advisory 双通道 SOP
        ├── references/
        │   ├── cnnvd-checklist.md                 # 表单字数红线（200/255/500/2000）与脱敏清单
        │   └── upstream-advisory-template.md      # 上游 GitHub Security Advisory 英文模板
        └── scripts/
            ├── build_report_docx.py               # 生成带原生 Heading 1/2/3 导航标题的 .docx
            ├── compress_video.py                  # ffmpeg 两档压制验证录屏（< 50 MB）
            └── preflight_pack.py                  # 字数/标题/敏感信息全量预检 & 一键 zip 打包
```

</details>

## 环境准备（零硬编码）

所有内网平台地址、项目名与临时凭据均在运行时通过环境变量或命令行参数注入：

```bash
# Python 依赖（录屏压制另需安装 ffmpeg）
pip install pyyaml python-docx

# CleanCode 运行时参数
export CLEANCODE_SERVER_URL="http://<cleancode-host>:<port>"
export CLEANCODE_PROJECT="<project-name>"
export CLEANCODE_TOKEN_FILE="/path/to/chmod-600-token-file"
```

## 快速使用

### 1. 对话中由 Agent 自动驱动

- **扫描与白盒审计**：
  > “在纯 CPU 容器里对 `<repo>` 执行 CleanCode 在线扫描，过滤测试误报后按 AI 框架高危面做调用链深审、Git Tag 版本回溯和 CVE/GHSA/CNNVD 查重。”
- **报告生成与申报打包**：
  > “根据这份确认后的漏洞素材生成原生 Word 导航标题报告，压制录屏到 50MB 内，跑完字数和脱敏预检后打包 CNNVD 申报 zip，并起草英文 GitHub Advisory。”

### 2. 脚本独立调用示例

```bash
KIT="plugins/sec-audit-kit/skills"

# 1) 源码裁剪与生成脱敏 YAML
python3 "$KIT/cleancode-audit/scripts/stage_repo.py" \
  --repo /workspace/repos/<repo> \
  --out-dir /workspace/staged/<repo> \
  --yaml-out /workspace/configs/<repo>.yaml \
  --server-url "$CLEANCODE_SERVER_URL" \
  --project "$CLEANCODE_PROJECT"

# 2) SARIF 告警聚类初筛
python3 "$KIT/cleancode-audit/scripts/parse_sarif.py" \
  --input /workspace/work/<task> --top 40 --format md --output triage.md

# 3) 生成带原生 Word 导航大纲的分析报告
python3 "$KIT/vuln-report-pack/scripts/build_report_docx.py" \
  --input ./report.md --output ./pack/report.docx --title "<漏洞标题>"

# 4) 压制验证录屏 (< 50 MB)
python3 "$KIT/vuln-report-pack/scripts/compress_video.py" \
  --input ./raw.mp4 --output ./pack/demo.mp4 --max-mb 48

# 5) 字数红线 + 标题大纲 + 脱敏预检并一键打包 zip
python3 "$KIT/vuln-report-pack/scripts/preflight_pack.py" \
  --pack-dir ./pack --form-json ./form_fields.json --zip-out ./submission.zip
```

## 按需开关（Antigravity）

```bash
agy plugin disable sec-audit-kit
agy plugin enable sec-audit-kit
```
