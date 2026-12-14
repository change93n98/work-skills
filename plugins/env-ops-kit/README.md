# Environment & Remote Ops Kit (`env-ops-kit`)

Low-frequency machine setup and troubleshooting skills, shipped **disabled by default** (`"disabled": true` in `plugin.json`) so they consume zero context during daily coding and experiments.

## Included Skills

- `codex-remote-setup` — Remote Codex SSH HTTP proxy & VS Code / Kylin file-jump setup
- `remote-agent-config` — Sync local CC Switch Claude Code / Codex presets to SSH hosts or WSL
- `cc-switch-claude-401` — Fix Claude CLI 401 / auth token conflict when launched via CC Switch
- `install-vscode-server` — Fast offline/manual VS Code Server installation on remote nodes/containers

## Toggle On Demand (Antigravity)

```bash
agy plugin enable env-ops-kit    # turn on when setting up or fixing a remote node
agy plugin disable env-ops-kit   # turn back off when done
```
