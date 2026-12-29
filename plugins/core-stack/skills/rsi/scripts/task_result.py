"""Small, producer-neutral receipts. A digest establishes identity, not correctness."""
from pathlib import Path
import json
import re
import sqlite3
from contextlib import closing

from rsi import digest, fingerprint, require, unique, validate
from trial import sha

SCHEMA = "skill-result/0.3"


def file_id(file):
    if file is None:
        return None
    path = Path(file)
    require(path.is_file() and not path.is_symlink(), "expected a regular, explicitly selected file")
    return sha(path)


def report_id(path, skill, sample_hash):
    path = Path(path)
    limit = 16 * 1024 * 1024
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= limit, "invalid findings file")
    with path.open("rb") as src:
        raw = src.read(limit + 1)
    require(len(raw) <= limit, "oversized findings file")
    data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique)
    require(isinstance(data, dict) and data.get("skill") == skill, "wrong findings producer")
    validate(data)
    fingerprint(data)  # reject nonfinite values even in fields we do not store
    if "sample_sha256" in data:
        require(sample_hash and data["sample_sha256"] == sample_hash, "sample does not match findings")
    # Never trust file names, commands, descriptions or scope from a report.
    return digest(raw), [dict(key=fingerprint([skill, f["check"], f["id"]]),
                              evidence_count=len(f["evidence"])) for f in data["findings"]]


def collected(state, receipt):
    """Reuse only explicitly staged, producer-bound observations. Never read referenced paths."""
    path = state / "knowledge" / "knowledge.sqlite3"
    if not path.is_file():
        return []
    seen = {}
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        for (raw,) in db.execute("SELECT data FROM observations WHERE task=?", (receipt["task"],)):
            origin = json.loads(raw).get("origin") or {}
            if not origin.get("finding") or origin.get("skill") != receipt["skill"]:
                continue
            report, sample = origin.get("report_sha"), origin.get("sample")
            if not re.fullmatch("[a-f0-9]{64}", report or "") or (
                    sample is not None and not re.fullmatch("[a-f0-9]{64}", sample)):
                continue
            key = fingerprint([receipt["skill"], origin["check"], origin["finding"]])
            seen[(key, report)] = dict(key=key, evidence_count=1, report_sha256=report,
                                       sample_sha256=sample)
    return [seen[x] for x in sorted(seen)]


def make(receipt, status, *, sample=None, artifact=None, findings=None, issues=(), mode="live", staged=()):
    require(mode in ("live", "replay", "fixture"), "invalid evidence mode")
    sample_hash = file_id(sample)
    artifact_hash = file_id(artifact)
    report_hash, rows = report_id(findings, receipt["skill"], sample_hash) if findings else (None, [])
    if staged:
        known = {x["report_sha256"] for x in staged}
        require(not report_hash or report_hash in known, "findings differ from staged evidence")
        samples = {x["sample_sha256"] for x in staged if x["sample_sha256"]}
        if sample_hash and samples:
            require(samples == {sample_hash}, "input differs from staged evidence")
        rows.extend(x for x in staged if x["report_sha256"] != report_hash)
        if len(known) == 1:
            report_hash = next(iter(known))
        if len(samples) == 1 and all(x["sample_sha256"] for x in staged):
            sample_hash = next(iter(samples))
    for tag in sorted(set(issues)):
        require(re.fullmatch(r"[a-z][a-z0-9_-]{0,47}", tag), "expected a short issue code")
        rows.append(dict(key=fingerprint([receipt["skill"], "observation", tag]), evidence_count=1))
    return dict(schema=SCHEMA, task=receipt["task"], skill=receipt["skill"], build=receipt.get("build"),
                revision=receipt["revision"], check=receipt["check"], status=status, mode=mode,
                sample_sha256=sample_hash, artifact_sha256=artifact_hash, report_sha256=report_hash,
                observations=sorted(rows, key=lambda x: x["key"]),
                coverage="findings" if report_hash or staged else "artifact" if artifact_hash else
                         "observation" if rows else "receipt_only")


def view(event):
    """Read old completions without rewriting them or manufacturing evidence."""
    r, c = event["receipt"], event["completion"]
    require(c is not None, "task is still open")
    if "result" not in c:
        row = make(r, c["status"])
        row.update(mode="legacy", artifact_sha256=c.get("proof_sha256"),
                   coverage="artifact" if c.get("proof_sha256") else "receipt_only")
        return row
    row = c["result"]
    require(row["schema"] == SCHEMA and row["status"] == c["status"] and
            all(row[k] == r[k] for k in ("task", "skill", "revision", "check")),
            "inconsistent result binding")
    return row


def unresolved(skill, events):
    """Open findings survive a passing process. Same sample, revision and issue count once."""
    groups = {}
    for event in events:
        result = view(event)
        if result["skill"] != skill:
            raise ValueError("wrong result producer")
        for item in result["observations"]:
            if "resolved-"+item["key"] in event:
                continue
            identity = [skill, result.get("build"), result["revision"], result["mode"], result["check"], item["key"]]
            key = fingerprint(identity)[:24]
            evidence = groups.setdefault(key, {})
            sample = item.get("sample_sha256") or result["sample_sha256"]
            report = item.get("report_sha256") or result["report_sha256"]
            instance = sample or report or result["task"]
            evidence.setdefault(instance, dict(task=result["task"], revision=result["revision"],
                                               sample_sha256=sample, report_sha256=report,
                                               artifact_sha256=result["artifact_sha256"], finding_key=item["key"],
                                               evidence_count=item["evidence_count"], mode=result["mode"]))
    findings = []
    for key, evidence in groups.items():
        examples = list(evidence.values())
        count = sum(bool(e["sample_sha256"]) for e in examples)
        findings.append(dict(id=key, subject="evidence-" + key, check="reported_observation",
                             scope=dict(sample_digests=count, mode=examples[0]["mode"]),
                             priority=max(1, count), evidence=examples))
    return findings
