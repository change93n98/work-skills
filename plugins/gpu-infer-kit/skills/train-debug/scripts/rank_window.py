"""Locate the first incomplete or inconsistent collective in one process group."""
import argparse
import json
from pathlib import Path

EVENT = {"run", "group", "rank", "seq", "op", "signature", "state"}


def number(x):
    return type(x) is int and x >= 0


def label(x):
    return isinstance(x, str) and x.strip().lower() not in {"", "unknown", "?"}


def inspect_window(data):
    if not isinstance(data, dict) or data.keys() != {"run", "group", "ranks", "start", "end", "events"}:
        raise ValueError("expected run, group, ranks, start, end and events")
    ranks, start, end = data["ranks"], data["start"], data["end"]
    if not all(label(data[k]) for k in ("run", "group")):
        raise ValueError("identify the run and group")
    if not (isinstance(ranks, list) and ranks and all(map(number, ranks)) and len(set(ranks)) == len(ranks)):
        raise ValueError("expected distinct nonnegative rank IDs")
    if not (number(start) and number(end) and start <= end):
        raise ValueError("invalid inclusive sequence window")
    if not isinstance(data["events"], list):
        raise ValueError("events must be an array")
    expected, rows = set(ranks), {}
    for i, e in enumerate(data["events"]):
        if not isinstance(e, dict) or e.keys() != EVENT:
            raise ValueError(f"invalid fields at event {i}")
        if any(data[k] != e[k] for k in ("run", "group")):
            raise ValueError(f"mixed run or group at event {i}")
        seq, rank = e["seq"], e["rank"]
        if not (number(seq) and start <= seq <= end and number(rank) and rank in expected):
            raise ValueError(f"event {i} outside requested group or sequence")
        if e["state"] not in ("done", "entered", "failed") or not all(label(e[k]) for k in ("op", "signature")):
            raise ValueError(f"invalid state or signature at event {i}")
        row = rows.setdefault(seq, {})
        if rank in row:
            raise ValueError(f"duplicate event for sequence {seq} and rank {rank}")
        row[rank] = e
    for seq in range(start, end + 1):
        row = rows.get(seq, {})
        missing = sorted(expected - row.keys())
        failed = sorted(r for r, e in row.items() if e["state"] == "failed")
        pending = sorted(r for r, e in row.items() if e["state"] == "entered")
        groups = {}
        for r, e in row.items():
            groups.setdefault((e["op"], e["signature"]), []).append(r)
        mismatch = len(groups) > 1
        if missing or failed or pending or mismatch:
            return {"status": "review", "first_seq": seq, "aligned_before": seq - start,
                    "missing": missing, "entered": pending, "failed": failed,
                    "signature_status": "different" if mismatch else "incomplete" if missing else "same",
                    "signature_groups": sorted(sorted(v) for v in groups.values())}
    return {"status": "aligned", "sequences": end - start + 1, "ranks": len(ranks)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    try:
        out = inspect_window(json.loads(parser.parse_args().input.read_text(encoding="utf-8-sig")))
        print(json.dumps(out, ensure_ascii=False))
        return int(out["status"] != "aligned")
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
