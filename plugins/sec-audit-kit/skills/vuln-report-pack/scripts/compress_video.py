#!/usr/bin/env python3
"""Compress a vulnerability verification screen recording under CNNVD's 50 MB limit.

Strategy:
1. First pass: H.264 MP4 with CRF 26 and crisp scaling (max width 1280, yuv420p, faststart)
   so terminal and browser text remains legible.
2. Fallback pass: if output still exceeds --max-mb, probe duration via ffprobe and re-encode
   at a calculated target video bitrate.
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import subprocess
import sys
from pathlib import Path
from typing import List, Optional


def md5_file(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def probe_duration_seconds(path: Path) -> Optional[float]:
    if not shutil.which("ffprobe"):
        return None
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        return None
    try:
        return float(res.stdout.strip())
    except ValueError:
        return None


def build_crf_cmd(src: Path, dst: Path, max_width: int, crf: int, fps: int, keep_audio: bool) -> List[str]:
    vf = f"scale='min({max_width},iw)':-2:flags=lanczos"
    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(src),
        "-vf",
        vf,
        "-r",
        str(fps),
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        str(crf),
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
    ]
    if keep_audio:
        cmd.extend(["-c:a", "aac", "-b:a", "96k"])
    else:
        cmd.append("-an")
    cmd.append(str(dst))
    return cmd


def build_bitrate_cmd(src: Path, dst: Path, max_width: int, video_kbps: int, fps: int, keep_audio: bool) -> List[str]:
    vf = f"scale='min({max_width},iw)':-2:flags=lanczos"
    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(src),
        "-vf",
        vf,
        "-r",
        str(fps),
        "-c:v",
        "libx264",
        "-preset",
        "slow",
        "-b:v",
        f"{video_kbps}k",
        "-maxrate",
        f"{int(video_kbps * 1.2)}k",
        "-bufsize",
        f"{video_kbps * 2}k",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
    ]
    if keep_audio:
        cmd.extend(["-c:a", "aac", "-b:a", "64k"])
    else:
        cmd.append("-an")
    cmd.append(str(dst))
    return cmd


def parse_args(argv: List[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Compress verification screen recording under 50 MB.")
    parser.add_argument("--input", required=True, type=Path, help="Input video file")
    parser.add_argument("--output", required=True, type=Path, help="Output .mp4 file")
    parser.add_argument("--max-mb", type=float, default=48.0, help="Target max size in MB (default: 48.0)")
    parser.add_argument("--max-width", type=int, default=1280, help="Max video width in pixels (default: 1280)")
    parser.add_argument("--crf", type=int, default=26, help="Initial CRF quality (default: 26)")
    parser.add_argument("--fps", type=int, default=15, help="Output frame rate (default: 15)")
    parser.add_argument("--keep-audio", action="store_true", help="Keep audio track (stripped by default)")
    parser.add_argument("--dry-run", action="store_true", help="Print ffmpeg command without executing")
    return parser.parse_args(argv)


def main(argv: List[str]) -> int:
    args = parse_args(argv)
    src = args.input.resolve()
    dst = args.output.resolve()

    if not args.dry_run and not src.is_file():
        print(f"ERROR: input video not found: {src}", file=sys.stderr)
        return 2

    cmd = build_crf_cmd(src, dst, args.max_width, args.crf, args.fps, args.keep_audio)
    if args.dry_run:
        print("[dry-run]", " ".join(cmd))
        return 0

    if not shutil.which("ffmpeg"):
        print("ERROR: ffmpeg is not installed. Install via: sudo apt-get install -y ffmpeg", file=sys.stderr)
        return 127

    dst.parent.mkdir(parents=True, exist_ok=True)
    res = subprocess.run(cmd)
    if res.returncode != 0:
        return res.returncode

    size_mb = dst.stat().st_size / (1024 * 1024)
    if size_mb > args.max_mb:
        duration = probe_duration_seconds(src)
        if not duration or duration <= 0:
            print(f"WARNING: output is {size_mb:.2f} MB (> {args.max_mb} MB) and duration probe failed.", file=sys.stderr)
            return 1
        total_kbps = int((args.max_mb * 8 * 1024) / duration * 0.92)
        audio_kbps = 64 if args.keep_audio else 0
        video_kbps = max(200, total_kbps - audio_kbps)
        cmd2 = build_bitrate_cmd(src, dst, min(args.max_width, 1080), video_kbps, min(args.fps, 12), args.keep_audio)
        res2 = subprocess.run(cmd2)
        if res2.returncode != 0:
            return res2.returncode
        size_mb = dst.stat().st_size / (1024 * 1024)

    print(f"Compressed -> {dst} ({size_mb:.2f} MB, MD5: {md5_file(dst)})")
    if size_mb > 50.0:
        print("ERROR: final file still exceeds CNNVD 50 MB hard limit.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
