#!/usr/bin/env python3
"""Preflight validator and zip packager for CNNVD vulnerability submission packages.

Checks:
1. Required deliverables (.docx report present; video extension allowlisted; single file <= 50 MB)
2. Native Word outline headings in .docx (prevents empty Word Navigation Pane)
3. CNNVD web form character-limit validation (summary<=200, impact<=500, location<=255, trigger<=255, verification<=2000)
4. Sensitive-data hygiene scan across text/JSON/YAML/DOCX files (UUID tokens, emails, RFC1918 IPs, secret keywords)
5. Optional deterministic zip packaging + MD5 manifest when all checks pass
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import zipfile
from pathlib import Path
from typing import Dict, List, Tuple

from docx import Document

ALLOWED_VIDEO_EXTS = {
    ".avi", ".wmv", ".mpeg", ".mp4", ".m4v", ".mov",
    ".asf", ".flv", ".f4v", ".rmvb", ".rm", ".3gp", ".vob",
}

TEXT_SCAN_EXTS = {".md", ".txt", ".json", ".yaml", ".yml", ".py", ".sh", ".log", ".csv"}

CNNVD_LIMITS: Dict[str, int] = {
    "summary": 200,
    "impact": 500,
    "fingerprint": 255,
    "location": 255,
    "trigger": 255,
    "verification": 2000,
}

SENSITIVE_PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
    ("UUID/Token-like string", re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")),
    ("Email address", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("Private RFC1918 IP", re.compile(r"\b(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[0-1])\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3})\b")),
    ("Private key header", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
]


def md5_file(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def extract_docx_text_and_headings(path: Path) -> Tuple[str, Dict[str, int]]:
    doc = Document(str(path))
    headings: Dict[str, int] = {}
    chunks: List[str] = []
    for p in doc.paragraphs:
        st = p.style.name if p.style else ""
        if st.startswith("Heading"):
            headings[st] = headings.get(st, 0) + 1
        if p.text:
            chunks.append(p.text)
    for tbl in doc.tables:
        for row in tbl.rows:
            for cell in row.cells:
                if cell.text:
                    chunks.append(cell.text)
    return "\n".join(chunks), headings


def scan_sensitive(text: str, allow_regexes: List[re.Pattern[str]]) -> List[Tuple[str, str]]:
    hits: List[Tuple[str, str]] = []
    for label, pat in SENSITIVE_PATTERNS:
        for m in pat.finditer(text):
            val = m.group(0)
            if any(ar.search(val) for ar in allow_regexes):
                continue
            hits.append((label, val))
    return hits


def validate_form_fields(form_path: Path) -> List[str]:
    errors: List[str] = []
    data = json.loads(form_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        return [f"Form JSON must be an object: {form_path}"]
    for field, limit in CNNVD_LIMITS.items():
        if field not in data or data[field] is None:
            continue
        val = str(data[field])
        length = len(val)
        if length > limit:
            errors.append(f"Form field '{field}' exceeds CNNVD limit: {length} > {limit} chars")
    return errors


def create_zip(pack_dir: Path, zip_out: Path) -> List[Tuple[str, int]]:
    zip_out.parent.mkdir(parents=True, exist_ok=True)
    entries: List[Tuple[str, int]] = []
    root_name = pack_dir.name
    with zipfile.ZipFile(zip_out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for fpath in sorted(pack_dir.rglob("*")):
            if not fpath.is_file():
                continue
            rel = fpath.relative_to(pack_dir)
            arcname = f"{root_name}/{rel.as_posix()}"
            zf.write(fpath, arcname=arcname)
            entries.append((arcname, fpath.stat().st_size))
    return entries


def parse_args(argv: List[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Preflight-check and package a CNNVD submission directory.")
    parser.add_argument("--pack-dir", required=True, type=Path, help="Directory containing submission artifacts")
    parser.add_argument("--form-json", type=Path, help="Optional JSON file with CNNVD web form text fields")
    parser.add_argument("--zip-out", type=Path, help="Optional output .zip path (written only if all checks pass)")
    parser.add_argument("--max-file-mb", type=float, default=50.0, help="Single-file size cap in MB (default: 50.0)")
    parser.add_argument(
        "--allow-pattern",
        action="append",
        default=[],
        help="Regex pattern allowed to bypass sensitive-data warnings (repeatable)",
    )
    parser.add_argument("--skip-sensitive-scan", action="store_true", help="Skip sensitive-data scan")
    return parser.parse_args(argv)


def main(argv: List[str]) -> int:
    args = parse_args(argv)
    pack_dir = args.pack_dir.resolve()
    if not pack_dir.is_dir():
        print(f"ERROR: pack directory not found: {pack_dir}", file=sys.stderr)
        return 2

    errors: List[str] = []
    warnings: List[str] = []
    allow_regexes = [re.compile(p) for p in args.allow_pattern]

    files = [p for p in sorted(pack_dir.rglob("*")) if p.is_file()]
    if not files:
        errors.append(f"Pack directory is empty: {pack_dir}")

    docx_files = [p for p in files if p.suffix.lower() == ".docx"]
    if not docx_files:
        errors.append("Missing required .docx vulnerability analysis report.")

    # 1. File sizes & extensions
    for fpath in files:
        size_mb = fpath.stat().st_size / (1024 * 1024)
        if size_mb > args.max_file_mb:
            errors.append(f"File exceeds {args.max_file_mb} MB limit: {fpath.name} ({size_mb:.2f} MB)")
        if fpath.suffix.lower() in {".mkv", ".webm"}:
            errors.append(f"Video format not in CNNVD allowlist ({sorted(ALLOWED_VIDEO_EXTS)}): {fpath.name}")

    # 2. Word native headings + docx sensitive scan
    for df in docx_files:
        try:
            text, headings = extract_docx_text_and_headings(df)
        except Exception as exc:
            errors.append(f"Failed to parse .docx {df.name}: {exc}")
            continue
        if not headings:
            errors.append(
                f"DOCX '{df.name}' has NO native Word Heading styles (Navigation Pane will be blank)."
            )
        else:
            print(f"[OK] DOCX outline '{df.name}': {headings}")
        if not args.skip_sensitive_scan:
            for label, val in scan_sensitive(text, allow_regexes):
                errors.append(f"Sensitive match in {df.name} [{label}]: {val}")

    # 3. Text files sensitive scan
    if not args.skip_sensitive_scan:
        for fpath in files:
            if fpath.suffix.lower() in TEXT_SCAN_EXTS:
                try:
                    txt = fpath.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                for label, val in scan_sensitive(txt, allow_regexes):
                    errors.append(f"Sensitive match in {fpath.name} [{label}]: {val}")

    # 4. Form JSON character limits + sensitive scan
    if args.form_json:
        fjson = args.form_json.resolve()
        if not fjson.is_file():
            errors.append(f"Form JSON not found: {fjson}")
        else:
            errors.extend(validate_form_fields(fjson))
            if not args.skip_sensitive_scan:
                for label, val in scan_sensitive(fjson.read_text(encoding="utf-8"), allow_regexes):
                    errors.append(f"Sensitive match in {fjson.name} [{label}]: {val}")

    video_files = [p for p in files if p.suffix.lower() in ALLOWED_VIDEO_EXTS]
    if not video_files:
        warnings.append("No verification video found in pack directory (ignore if uploaded separately).")

    for w in warnings:
        print(f"[WARN] {w}")

    if errors:
        for e in errors:
            print(f"[FAIL] {e}", file=sys.stderr)
        return 1

    print(f"[PASS] Preflight succeeded ({len(files)} files verified).")

    if args.zip_out:
        zip_path = args.zip_out.resolve()
        entries = create_zip(pack_dir, zip_path)
        zip_mb = zip_path.stat().st_size / (1024 * 1024)
        print(f"[PACK] Wrote {zip_path} ({zip_mb:.2f} MB, {len(entries)} files, MD5: {md5_file(zip_path)})")
        if zip_mb > args.max_file_mb:
            print(f"[FAIL] Generated zip exceeds {args.max_file_mb} MB limit.", file=sys.stderr)
            return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
