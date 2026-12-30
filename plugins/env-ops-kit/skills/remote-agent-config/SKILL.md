---
name: remote-agent-config
description: 同步本机 CC Switch 预设至指定 SSH 账户或 WSL 的 Claude 扩展，处理远程 Codex、Claude、上游直连、换密钥与插件登录故障。保留 OpenCode 自身配置。
---

# 远端模型配置

1. 中文沟通。在本技能目录运行 `sync.py --list` 与 `--list-providers`，Windows 用 `python -X utf8`。沿用已明确的目标、账户、产品和预设，写入前列明选择，只问尚有歧义的部分。
2. 先看[目标差异与预设](references/targets.md)，明确限定主机或发行版。默认从预设渲染，可用时首选当前项。不要照搬本机代理或 Windows 配置。WSL 单目标仅同步 Claude 扩展及所选密钥的首次使用状态，不改发行版的 CLI 配置。
3. 必须先 `--dry-run`，展示脱敏预览。写入会把真实密钥交给目标账户，共享机器须明确确认。禁止输出凭据、密钥后缀和原始日志。尊重拒绝记录，畸形配置、目标不明或非预期回环地址立即停止，不能强制绕过。禁止复制 OAuth 登录状态。
4. 获准后用相同选择执行。避免并发写入，保留备份及其他配置。不随意带入本机 hooks。分别报告更新、跳过、失败与恢复位置。
5. 每个 Claude 目标按[真实客户端核验](references/verification.md)运行 `verify_claude.py`，会消耗少量用量。只有退出成功且返回有效 OK 才算通过。未通过时报告原因，不能凭文件或登录状态宣告可用。提醒重载目标 VS Code 窗口。仅 Codex 目标不跑 Claude 探针。
