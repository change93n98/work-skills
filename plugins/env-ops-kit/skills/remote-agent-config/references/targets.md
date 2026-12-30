# 配置目标与预设

从技能目录运行。先检查所选账户，明确填入占位符后预览。未限定主机的默认行为可能覆盖多个启用目标。默认预设可由每个客户端的列表核实，名称不唯一时不要猜测。

```text
python -X utf8 sync.py --list
python -X utf8 sync.py --list-providers
python -X utf8 sync.py --hosts <ssh-alias> --targets claude --claude-provider <preset> --dry-run
python -X utf8 sync.py --hosts <ssh-alias> --targets codex --codex-provider <preset> --dry-run
python -X utf8 sync.py --wsl <distro> --dry-run
```

- SSH 使用别名或已核实地址。选用显式上游的 CC Switch 预设。官方登录型预设缺少可移植的上游配置，不能用于覆盖目标。仅在数据库不适用且明确要求时才选 `--from-live`，检查是否误指向目标自身。
- Codex 由工具渲染可移植配置、认证与可用模型目录，保留现有备份。Claude 的用户设置按预设生成，扩展 Machine 设置与密钥审批采用合并。需要保留目标扩展设置时使用 `--no-vscode`。不要手动批量改写认证文件。
- Windows 通过 `--wsl` 指向一个发行版，仅在明确要求同时处理 SSH 目标时才加 `--hosts`。WSL 的扩展和 CLI 可以独立使用不同上游。共享主目录要核对会话标识，可按目标使用非敏感的 `--env` 覆盖值。
- 已相同的目标默认跳过。不要用 `--force` 解决认证拒绝或并发变更。凭据仍属于敏感数据，即使文件权限受限也要核对写入授权。发生中断先核对实际状态和备份。
