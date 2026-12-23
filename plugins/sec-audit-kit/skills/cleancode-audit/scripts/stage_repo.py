#!/usr/bin/env python3
"""Stage an open-source repository for CleanCode SAST scanning and emit sanitized YAML config.

Features:
- Excludes noisy non-production directories (tests, docs, benchmarks, third_party, .git, etc.)
- Supports splitting large repositories via --subpaths
- Generates CleanCode YAML config with placeholder token only (never embeds real secrets)
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path
from typing import Iterable, List, Set, Tuple

import yaml

DEFAULT_EXCLUDES: Set[str] = {
    ".git",
    ".github",
    ".gitlab",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "node_modules",
    "tests",
    "test",
    "testing",
    "unittest",
    "docs",
    "doc",
    "benchmarks",
    "benchmark",
    "examples",
    "example",
    "tutorials",
    "third_party",
    "3rdparty",
    "dist",
    "build",
    ".eggs",
}

DEFAULT_EXCLUDED_EXTS: Set[str] = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".mp4",
    ".mov",
    ".avi",
    ".pdf",
    ".zip",
    ".tar",
    ".gz",
    ".whl",
    ".bin",
    ".pt",
    ".pth",
    ".safetensors",
    ".onnx",
}


def should_skip_dir(dirname: str, excludes: Set[str]) -> bool:
    return dirname in excludes or dirname.endswith(".egg-info")


def copy_or_link(src: Path, dst: Path, mode: str) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if mode == "hardlink":
        try:
            os.link(src, dst)
            return
        except OSError:
            pass
    shutil.copy2(src, dst)


def stage_tree(
    repo_root: Path,
    out_dir: Path,
    subpaths: Iterable[str],
    excludes: Set[str],
    copy_mode: str,
    max_file_mb: float,
) -> Tuple[int, int, int]:
    """Copy filtered files into out_dir. Returns (copied_files, skipped_files, total_bytes)."""
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    roots: List[Path] = []
    subpaths_list = [s.strip().strip("/") for s in subpaths if s.strip()]
    if subpaths_list:
        for rel in subpaths_list:
            candidate = repo_root / rel
            if not candidate.exists():
                raise FileNotFoundError(f"Subpath not found in repo: {candidate}")
            roots.append(candidate)
    else:
        roots.append(repo_root)

    copied = 0
    skipped = 0
    total_bytes = 0
    max_bytes = int(max_file_mb * 1024 * 1024)

    for root in roots:
        if root.is_file():
            rel_path = root.relative_to(repo_root)
            size = root.stat().st_size
            if size > max_bytes or root.suffix.lower() in DEFAULT_EXCLUDED_EXTS:
                skipped += 1
                continue
            copy_or_link(root, out_dir / rel_path, copy_mode)
            copied += 1
            total_bytes += size
            continue

        for current_root, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if not should_skip_dir(d, excludes)]
            cur_path = Path(current_root)
            for fname in files:
                fpath = cur_path / fname
                if fpath.is_symlink():
                    skipped += 1
                    continue
                if fpath.suffix.lower() in DEFAULT_EXCLUDED_EXTS:
                    skipped += 1
                    continue
                try:
                    size = fpath.stat().st_size
                except OSError:
                    skipped += 1
                    continue
                if size > max_bytes:
                    skipped += 1
                    continue
                rel_path = fpath.relative_to(repo_root)
                copy_or_link(fpath, out_dir / rel_path, copy_mode)
                copied += 1
                total_bytes += size

    return copied, skipped, total_bytes


def build_yaml_config(
    source_dir: Path,
    work_dir: Path,
    server_url: str,
    project: str,
    task_name: str,
    languages: List[str],
    phase: str,
) -> dict:
    return {
        "task": {
            "name": task_name,
            "source_dir": str(source_dir),
            "work_dir": str(work_dir),
            "languages": languages,
            "phase": phase,
        },
        "platform": {
            "server_url": server_url,
            "project": project,
            # CleanCode CLI ignores YAML token for auth; pass real token via --token at runtime.
            "token": "REPLACE_AT_RUNTIME_VIA_CLI_TOKEN_FLAG",
        },
    }


def parse_args(argv: List[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Stage a repo (excluding tests/docs/binaries) and emit sanitized CleanCode YAML."
    )
    parser.add_argument("--repo", required=True, type=Path, help="Path to source repository")
    parser.add_argument("--out-dir", required=True, type=Path, help="Destination staged directory")
    parser.add_argument("--yaml-out", type=Path, help="Optional path to write CleanCode YAML config")
    parser.add_argument("--work-dir", type=Path, help="Scanner work_dir in YAML (default: <out-dir>.work)")
    parser.add_argument(
        "--server-url",
        default=os.environ.get("CLEANCODE_SERVER_URL", "http://<cleancode-host>:<port>"),
        help="CleanCode platform URL (or set CLEANCODE_SERVER_URL)",
    )
    parser.add_argument(
        "--project",
        default=os.environ.get("CLEANCODE_PROJECT", "<project-name>"),
        help="CleanCode project name (or set CLEANCODE_PROJECT)",
    )
    parser.add_argument("--task-name", help="Scan task name (default: staged directory basename)")
    parser.add_argument(
        "--languages",
        default="python",
        help="Comma-separated languages for scanner YAML (default: python)",
    )
    parser.add_argument(
        "--phase",
        choices=["all", "scan", "upload"],
        default="all",
        help="Default scan phase metadata (default: all)",
    )
    parser.add_argument(
        "--subpaths",
        default="",
        help="Comma-separated repo-relative subpaths to include (empty = whole repo minus excludes)",
    )
    parser.add_argument(
        "--extra-exclude",
        default="",
        help="Comma-separated additional directory names to exclude",
    )
    parser.add_argument(
        "--copy-mode",
        choices=["copy", "hardlink"],
        default="copy",
        help="File staging mode (default: copy)",
    )
    parser.add_argument(
        "--max-file-mb",
        type=float,
        default=5.0,
        help="Skip single files larger than this size in MB (default: 5.0)",
    )
    return parser.parse_args(argv)


def main(argv: List[str]) -> int:
    args = parse_args(argv)
    repo = args.repo.resolve()
    if not repo.is_dir():
        print(f"ERROR: repository directory does not exist: {repo}", file=sys.stderr)
        return 2

    excludes = set(DEFAULT_EXCLUDES)
    if args.extra_exclude:
        excludes.update(x.strip() for x in args.extra_exclude.split(",") if x.strip())

    subpaths = [x.strip() for x in args.subpaths.split(",") if x.strip()]
    out_dir = args.out_dir.resolve()

    copied, skipped, total_bytes = stage_tree(
        repo_root=repo,
        out_dir=out_dir,
        subpaths=subpaths,
        excludes=excludes,
        copy_mode=args.copy_mode,
        max_file_mb=args.max_file_mb,
    )

    print(
        f"Staged {copied} files ({total_bytes / (1024 * 1024):.2f} MB), "
        f"skipped {skipped} files -> {out_dir}"
    )

    if args.yaml_out:
        yaml_path = args.yaml_out.resolve()
        yaml_path.parent.mkdir(parents=True, exist_ok=True)
        work_dir = (args.work_dir or Path(f"{out_dir}.work")).resolve()
        task_name = args.task_name or out_dir.name
        langs = [x.strip() for x in args.languages.split(",") if x.strip()] or ["python"]
        cfg = build_yaml_config(
            source_dir=out_dir,
            work_dir=work_dir,
            server_url=args.server_url,
            project=args.project,
            task_name=task_name,
            languages=langs,
            phase=args.phase,
        )
        with yaml_path.open("w", encoding="utf-8") as fh:
            yaml.safe_dump(cfg, fh, sort_keys=False, allow_unicode=True)
        print(f"Wrote sanitized CleanCode YAML -> {yaml_path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
