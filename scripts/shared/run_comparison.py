"""Compare repeated measurements from two controlled runs. No remote calls or writes."""
import argparse
import json
import math
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ws_sampling import center_spread

REQUIRED = {"scope", "device", "runtime", "workload", "precision", "timing", "warmup"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def label(value):
    return isinstance(value, str) and value.strip().lower() not in {"", "unknown", "?", "n/a"}


def summary(samples):
    require(isinstance(samples, list) and len(samples) >= 3, "need >=3 post-warmup samples per run")
    require(all(type(x) in (int, float) and math.isfinite(x) and x > 0 for x in samples),
            "samples must be finite positive numbers")
    center, mad = center_spread(samples)
    require(math.isfinite(center), "median out of range")
    return {"n": len(samples), "median": center, "min": min(samples), "max": max(samples),
            "mad": mad}


def compare(data):
    require(isinstance(data, dict) and set(data) ==
            {"metric", "unit", "direction", "factor", "baseline", "candidate"}, "invalid comparison fields")
    require(all(label(data[x]) for x in ("metric", "unit", "factor")), "need metric, unit and factor")
    require(data["direction"] in ("lower", "higher"), "direction must be lower or higher")
    factor = data["factor"]
    sides = ["baseline", "candidate"]
    stats, blockers = {}, []
    for key in sides:
        run = data[key]
        require(isinstance(run, dict) and set(run) == {"config", "samples", "checks"},
                f"invalid {key} fields")
        cfg, checks = run["config"], run["checks"]
        require(isinstance(cfg, dict) and REQUIRED | {factor} <= cfg.keys(),
                f"{key}: need {sorted(REQUIRED | {factor})}")
        require(all(label(k) and (label(v) or type(v) in (int, float) and math.isfinite(v))
                    for k, v in cfg.items()), "config entries must be named, concrete scalar values")
        require(type(cfg["warmup"]) is int and cfg["warmup"] >= 0, "warmup must be a nonnegative count")
        require(isinstance(checks, dict) and {"correctness", "success"} <= checks.keys()
                and all(label(k) and type(v) is bool for k, v in checks.items()), "need boolean checks")
        blockers.extend(f"{key}.{k}" for k, v in checks.items() if not v)
        stats[key] = summary(run["samples"])
    a, b = data["baseline"], data["candidate"]
    keys = a["config"].keys() | b["config"].keys()
    changed = sorted(k for k in keys if a["config"].get(k) != b["config"].get(k))
    if changed != [factor]:
        blockers.append("expected only the named factor to differ")
    if factor in {"scope", "timing", "warmup", "workload"}:
        blockers.append("measurement protocol or workload changed")
    if a["checks"].keys() != b["checks"].keys():
        blockers.append("check sets differ")
    out = {"scope": a["config"]["scope"], "metric": data["metric"], "unit": data["unit"],
           "direction": data["direction"], "changed": changed, "runs": stats, "blockers": blockers}
    if blockers:
        return dict(out, status="blocked")
    before, after = (stats[key]["median"] for key in sides)
    direction = data["direction"]
    gain = (before - after) / before if direction == "lower" else (after - before) / before
    ratio = before / after if direction == "lower" else after / before
    require(math.isfinite(gain * 100) and math.isfinite(ratio) and ratio > 0, "ratio out of range")
    out.update(status="compared", improvement_pct=100 * gain, ratio=ratio)
    if gain > 0:
        out["comparison"] = dict(metric=data["metric"], before=before, after=after,
                                 unit=data["unit"], direction=direction, comparable=True)
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    try:
        out = compare(json.loads(parser.parse_args().input.read_text(encoding="utf-8-sig")))
        print(json.dumps(out, allow_nan=False))
        return int(out["status"] == "blocked")
    except (ValueError, OverflowError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
