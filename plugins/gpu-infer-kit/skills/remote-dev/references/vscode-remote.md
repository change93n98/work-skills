# VS Code / 远程开发接入

配合 `SKILL.md` 第 8 节使用。

- VS Code 的 Remote-SSH **直接读 `~/.ssh/config`**，所以 config 里每个 Host 都是可连接节点；本 skill 不维护节点清单，也不存在“某个节点没被支持”。
- **路线 A（推荐，零侵入）：Attach。**
  - 本地 VS Code Remote-SSH 连上节点 → 安装官方 Dev Containers 扩展 → `F1` → `"Dev Containers: Attach to Running Container..."` → 选目标容器。
  - attach 与容器怎么启动无关；容器重启后重新 attach 即可。
- **路线 B：容器内 sshd。**
  - 体验与普通 SSH 服务器一致，但需维护镜像内 `sshd` 和端口分配，容器重建后 IP/端口会变；仅用户明确要求时再展开。
- **远端扩展 / Agent 直连模型 API**：
  - 如需在远端渲染 Agent 配置，先按需启用低频运维插件 `env-ops-kit`（`agy plugin enable env-ops-kit`）并使用其中的 `remote-agent-config` skill。
  - **不要依赖反向 SSH 隧道**（隧道一断，远端 agent 即中断）。
