# Security Audit & Vulnerability Packaging Kit (`sec-audit-kit`)

Defensive white-box security auditing and standardized vulnerability submission kit for open-source AI / Python frameworks. Designed to pair with `plugins/core-stack`, `ssh-skill` / `remote-dev`, and `lark-doc`.

## Included Skills

- `cleancode-audit` — Pure-CPU (0 GPU) CleanCode CLI scanning (`--phase all` online first, `--phase scan` + `--phase upload` offline fallback), repo staging, SARIF triage, AI-framework white-box call-chain review, Git tag version bisection, CVE/GHSA/CNNVD deduplication, and optional multi-repo `run_workflow` fan-out.
- `vuln-report-pack` — Standardized vulnerability report generation (native Word `Heading 1/2/3` outline `.docx`), screen-recording compression (`< 50 MB`), CNNVD form character-limit & PII/secret sanitization preflight, zip packaging, and dual-channel (CNNVD + GitHub Security Advisory) submission guides.

## Configuration (Zero Hardcoded Secrets)

All internal hostnames, platform URLs, projects, and tokens are supplied at runtime via environment variables or CLI flags — never stored inside this repository:

```bash
export CLEANCODE_SERVER_URL="http://<cleancode-host>:<port>"
export CLEANCODE_PROJECT="<project-name>"
export CLEANCODE_TOKEN_FILE="/path/to/chmod-600-token-file"
```

## On-Demand Toggle (Antigravity)

```bash
agy plugin disable sec-audit-kit
agy plugin enable sec-audit-kit
```
