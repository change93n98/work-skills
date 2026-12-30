# Claude extension verification

## Required verification for Claude

A matching file, HTTP 200 from curl, or `claude auth status` showing
`loggedIn: true` does **not** prove the VS Code client can chat. After syncing,
run the companion probe once for each selected Claude target:

```bash
python verify_claude.py --host <ssh-alias>
python verify_claude.py --wsl <distro>
```

The probe selects the installed extension's native Claude binary, loads the
configured environment, sets `CLAUDE_CODE_ENTRYPOINT=claude-vscode`, and makes
one small real request with tools/hooks disabled and no saved session. It uses
`/tmp` by default to avoid sending project context and has a bounded timeout.
This consumes a small amount of provider usage. It only passes when the CLI
exits successfully and the result is non-error text `OK`. It never prints raw
CLI logs or credentials. Codex-only sync does not run this probe.

This tests the extension's Claude client, not the VS Code UI. Ask the user to
reload the **target remote window** and start a new conversation. If the binary
is missing, the probe times out, or a request fails, report “配置已同步，真实对话验证
未通过” with the actual reason; do not declare the plugin usable.

### `Not logged in · Please run /login` after reload

Observed in Claude Code 2.1.286: the VS Code client only accepts an environment
API key after its first-use approval is recorded in `~/.claude.json` under
`customApiKeyResponses.approved`. The stored identifier is the trimmed key's
last 20 characters; it is sensitive and must never be printed. The CLI's auth
status can still report logged in without this approval. `sync.py` now merges
this state using the selected key and stops on a prior rejection.

`disableLoginPrompt` only hides the login UI; it does not fix missing credentials.
Do not add OAuth login data or mark unrelated onboarding/trust prompts complete.
Do not use `ANTHROPIC_AUTH_TOKEN` as a blind workaround or overwrite all of
`~/.claude.json`. After fixing the selected key approval, repeat the real probe.

If it still fails, inspect the newest
`~/.vscode-server/data/logs/*/exthost*/Anthropic.claude-code/Claude VSCode.log`,
actual Claude process environment (key presence/equality only), working directory,
and project overrides. Filter and redact logs before displaying them. Recheck
the installed client's behavior if its version differs; approval storage is an
observed implementation detail, not a promised stable API.

## Maintainer checks

```bash
python -m unittest discover -s remote-agent-config -p 'test_*.py' -v
```

Run the skill validator when available, review the redacted dry-run, and execute
the real probe on an authorized target. Do not embed target credentials in tests.
