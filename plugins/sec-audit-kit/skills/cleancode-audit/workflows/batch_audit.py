"""Antigravity `run_workflow` template: parallel multi-repo white-box security triage & CVE dedup.

Invoke via Antigravity's `run_workflow` tool with:
  ScriptPath="/abs/path/to/batch_audit.py"
  Args={
    "repos": [
      {"name": "repo-a", "path": "/path/to/repo-a", "triage_md": "/path/to/triage_a.md"},
      {"name": "repo-b", "path": "/path/to/repo-b", "triage_md": "/path/to/triage_b.md"}
    ],
    "max_tokens": 300000,
    "max_seconds": 600
  }

Defensive-only workflow: locates Source->Sink code paths, affected git tags, and public
CVE/GHSA/CNNVD overlap. Never writes or runs exploit/PoC scripts.
"""

import json

repos = args.get("repos", [])
max_tokens = int(args.get("max_tokens", 300_000))
max_seconds = int(args.get("max_seconds", 600))

if not repos:
    raise ValueError("Args['repos'] must be a non-empty list of {name, path, triage_md?} objects.")

FINDING_SCHEMA = {
    "type": "object",
    "properties": {
        "repo": {"type": "string"},
        "candidates": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "severity": {"type": "string", "enum": ["P0", "P1", "P2"]},
                    "category": {"type": "string"},
                    "entry_location": {"type": "string"},
                    "sink_location": {"type": "string"},
                    "affected_versions": {"type": "string"},
                    "dedup_status": {"type": "string", "enum": ["net_new", "duplicate", "needs_check"]},
                    "dedup_notes": {"type": "string"},
                    "remediation": {"type": "string"},
                },
                "required": [
                    "id",
                    "severity",
                    "category",
                    "entry_location",
                    "sink_location",
                    "affected_versions",
                    "dedup_status",
                    "remediation",
                ],
            },
        },
        "summary": {"type": "string"},
    },
    "required": ["repo", "candidates", "summary"],
}


def build_repo_prompt(item):
    name = item["name"]
    repo_path = item["path"]
    triage_md = item.get("triage_md", "(none provided)")
    return (
        f"Defensive white-box audit of {name}.\n"
        f"Repository path: {repo_path}\n"
        f"Optional SARIF triage file: {triage_md}\n\n"
        "Tasks (read-only & defensive only — DO NOT write or run PoC/exploit payloads):\n"
        "1. Review network-reachable API/RPC/proxy handlers and high-risk sinks "
        "(path traversal/arbitrary file write, unsafe deserialization, auth bypass, SSRF, command/code injection).\n"
        "2. For each confirmed code defect, cite exact file:line for entry and sink, and check git tag range.\n"
        "3. Check whether an existing CVE, GHSA, or CNNVD advisory already covers the exact root cause.\n"
        "4. Provide a minimal defensive remediation.\n"
        "Return structured JSON via finish."
    )


async def run_fanout(scope):
    phase("Parallel White-Box Triage")
    per_repo = await parallel(
        repos,
        lambda item: agent(
            build_repo_prompt(item),
            schema=FINDING_SCHEMA,
            role=f"Audit {item['name']}",
            model="flash",
        ),
    )
    log("Fan-out tokens used:", tokens_used(scope)["total_tokens"])
    return per_repo


try:
    repo_results = await with_budget(
        run_fanout,
        max_tokens=max_tokens,
        max_agents=len(repos) + 1,
        max_seconds=max_seconds,
    )
except BudgetExceeded as exc:
    log("Workflow halted by budget:", exc)
    raise

phase("Aggregate Priority Ranking")
aggregated = []
for res in repo_results:
    for cand in res.get("candidates", []):
        aggregated.append({"repo": res["repo"], **cand})

sev_order = {"P0": 0, "P1": 1, "P2": 2}
aggregated.sort(key=lambda c: (sev_order.get(c.get("severity", "P2"), 9), c.get("dedup_status") != "net_new"))

log(f"Audited {len(repo_results)} repo(s), found {len(aggregated)} candidate(s).")
print(json.dumps({"repos": repo_results, "ranked_candidates": aggregated}, indent=2, ensure_ascii=False))
