#!/usr/bin/env python3
"""Parse, deduplicate, filter, and prioritize SARIF / CleanCode JSON scan findings.

Supports:
- Standard SARIF 2.1.0 files (.sarif, .sarif.json, .json with runs[])
- Generic JSON lists of finding objects (with rule_id/file/line/severity keys)
- Recursive directory discovery
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

SEVERITY_RANK = {
    "critical": 0,
    "error": 1,
    "high": 1,
    "warning": 2,
    "medium": 2,
    "note": 3,
    "low": 3,
    "info": 4,
    "unknown": 5,
}

NOISE_PATH_TOKENS = (
    "/tests/",
    "/test/",
    "/testing/",
    "/benchmarks/",
    "/examples/",
    "/docs/",
    "test_",
    "_test.py",
)


@dataclass
class Finding:
    severity: str
    rule_id: str
    file: str
    line: int
    message: str
    source_file: str


def normalize_severity(raw: Optional[str]) -> str:
    if not raw:
        return "unknown"
    val = str(raw).strip().lower()
    if val in ("critical", "crit", "blocker"):
        return "critical"
    if val in ("error", "high", "severe"):
        return "high"
    if val in ("warning", "warn", "medium", "moderate"):
        return "medium"
    if val in ("note", "low", "minor"):
        return "low"
    if val in ("info", "informational"):
        return "info"
    return "unknown"


def is_noise_path(path_str: str) -> bool:
    norm = "/" + path_str.replace("\\", "/").lstrip("/")
    lower = norm.lower()
    return any(tok in lower for tok in NOISE_PATH_TOKENS)


def extract_sarif_findings(data: Dict[str, Any], source_file: str) -> List[Finding]:
    findings: List[Finding] = []
    for run in data.get("runs", []) or []:
        rule_levels: Dict[str, str] = {}
        driver = (run.get("tool") or {}).get("driver") or {}
        for rule in driver.get("rules", []) or []:
            rid = rule.get("id")
            if not rid:
                continue
            default_cfg = rule.get("defaultConfiguration") or {}
            props = rule.get("properties") or {}
            sev = props.get("security-severity") or props.get("severity") or default_cfg.get("level")
            if isinstance(sev, (int, float)) or (isinstance(sev, str) and sev.replace(".", "", 1).isdigit()):
                score = float(sev)
                if score >= 9.0:
                    sev = "critical"
                elif score >= 7.0:
                    sev = "high"
                elif score >= 4.0:
                    sev = "medium"
                else:
                    sev = "low"
            rule_levels[rid] = normalize_severity(sev)

        for res in run.get("results", []) or []:
            rid = res.get("ruleId") or "unknown-rule"
            props = res.get("properties") or {}
            raw_sev = res.get("level") or props.get("severity") or rule_levels.get(rid)
            sev = normalize_severity(raw_sev)
            msg_obj = res.get("message") or {}
            msg = (msg_obj.get("text") or msg_obj.get("markdown") or "").strip().replace("\n", " ")

            locs = res.get("locations") or []
            file_uri = "<unknown>"
            line = 0
            if locs:
                phys = (locs[0].get("physicalLocation") or {})
                art = phys.get("artifactLocation") or {}
                file_uri = art.get("uri") or "<unknown>"
                region = phys.get("region") or {}
                line = int(region.get("startLine") or 0)

            findings.append(
                Finding(
                    severity=sev,
                    rule_id=rid,
                    file=file_uri,
                    line=line,
                    message=msg[:240],
                    source_file=source_file,
                )
            )
    return findings


def extract_generic_findings(items: Iterable[Dict[str, Any]], source_file: str) -> List[Finding]:
    findings: List[Finding] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        rid = str(item.get("rule_id") or item.get("ruleId") or item.get("rule") or "unknown-rule")
        sev = normalize_severity(item.get("severity") or item.get("level"))
        fpath = str(item.get("file") or item.get("path") or item.get("filePath") or "<unknown>")
        line = int(item.get("line") or item.get("startLine") or item.get("lineNumber") or 0)
        msg = str(item.get("message") or item.get("description") or "").strip().replace("\n", " ")
        findings.append(
            Finding(
                severity=sev,
                rule_id=rid,
                file=fpath,
                line=line,
                message=msg[:240],
                source_file=source_file,
            )
        )
    return findings


def load_findings_from_path(input_path: Path) -> List[Finding]:
    files: List[Path] = []
    if input_path.is_file():
        files.append(input_path)
    elif input_path.is_dir():
        for ext in ("*.sarif", "*.sarif.json", "*.json"):
            files.extend(sorted(input_path.rglob(ext)))
    else:
        raise FileNotFoundError(f"Input path does not exist: {input_path}")

    seen_files = set()
    all_findings: List[Finding] = []
    for fpath in files:
        resolved = fpath.resolve()
        if resolved in seen_files:
            continue
        seen_files.add(resolved)
        try:
            data = json.loads(fpath.read_text(encoding="utf-8"))
        except Exception:
            continue

        if isinstance(data, dict) and "runs" in data:
            all_findings.extend(extract_sarif_findings(data, str(fpath)))
        elif isinstance(data, dict) and isinstance(data.get("findings"), list):
            all_findings.extend(extract_generic_findings(data["findings"], str(fpath)))
        elif isinstance(data, list) and data and isinstance(data[0], dict):
            if any(k in data[0] for k in ("rule_id", "ruleId", "rule", "severity")):
                all_findings.extend(extract_generic_findings(data, str(fpath)))
    return all_findings


def dedup_and_filter(
    findings: List[Finding],
    include_tests: bool,
    min_severity: str,
) -> Tuple[List[Finding], int]:
    min_rank = SEVERITY_RANK.get(min_severity, 5)
    seen = set()
    kept: List[Finding] = []
    dropped_noise = 0

    for f in findings:
        if not include_tests and is_noise_path(f.file):
            dropped_noise += 1
            continue
        if SEVERITY_RANK.get(f.severity, 5) > min_rank:
            continue
        key = (f.rule_id, f.file, f.line)
        if key in seen:
            continue
        seen.add(key)
        kept.append(f)

    kept.sort(key=lambda x: (SEVERITY_RANK.get(x.severity, 5), x.rule_id, x.file, x.line))
    return kept, dropped_noise


def format_markdown(findings: List[Finding], total_raw: int, dropped_noise: int, top: int) -> str:
    sev_counts = Counter(f.severity for f in findings)
    rule_counts = Counter(f.rule_id for f in findings)

    lines: List[str] = [
        "# SAST Triage Summary",
        "",
        f"- Raw findings: **{total_raw}**",
        f"- Noise/test filtered: **{dropped_noise}**",
        f"- Unique actionable findings: **{len(findings)}**",
        "- By severity: " + ", ".join(f"`{k}`={v}" for k, v in sev_counts.most_common()) if sev_counts else "- By severity: none",
        "",
        "## Top Rules",
        "",
        "| Rule ID | Count |",
        "|---|---:|",
    ]
    for rid, cnt in rule_counts.most_common(15):
        lines.append(f"| `{rid}` | {cnt} |")

    lines.extend([
        "",
        f"## Top {min(top, len(findings))} Candidate Locations",
        "",
        "| # | Severity | Rule ID | Location | Summary |",
        "|---:|---|---|---|---|",
    ])
    for idx, f in enumerate(findings[:top], start=1):
        loc = f"`{f.file}:{f.line}`" if f.line else f"`{f.file}`"
        msg = f.message.replace("|", "\\|")
        lines.append(f"| {idx} | **{f.severity}** | `{f.rule_id}` | {loc} | {msg} |")

    return "\n".join(lines) + "\n"


def parse_args(argv: List[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Parse and triage SARIF/JSON SAST findings.")
    parser.add_argument("--input", required=True, type=Path, help="SARIF/JSON file or directory")
    parser.add_argument("--top", type=int, default=40, help="Max candidate rows in markdown output (default: 40)")
    parser.add_argument(
        "--min-severity",
        choices=["critical", "high", "medium", "low", "info", "unknown"],
        default="unknown",
        help="Minimum severity to keep (default: unknown = keep all)",
    )
    parser.add_argument("--include-tests", action="store_true", help="Do not filter test/docs/benchmark paths")
    parser.add_argument("--format", choices=["md", "json"], default="md", help="Output format (default: md)")
    parser.add_argument("--output", type=Path, help="Optional output file path (defaults to stdout)")
    return parser.parse_args(argv)


def main(argv: List[str]) -> int:
    args = parse_args(argv)
    raw_findings = load_findings_from_path(args.input)
    kept, dropped_noise = dedup_and_filter(raw_findings, args.include_tests, args.min_severity)

    if args.format == "json":
        payload = {
            "raw_count": len(raw_findings),
            "noise_filtered": dropped_noise,
            "unique_count": len(kept),
            "findings": [asdict(f) for f in kept[: args.top]],
        }
        rendered = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    else:
        rendered = format_markdown(kept, len(raw_findings), dropped_noise, args.top)

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
        print(f"Wrote triage report ({len(kept)} unique findings) -> {args.output}")
    else:
        sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
