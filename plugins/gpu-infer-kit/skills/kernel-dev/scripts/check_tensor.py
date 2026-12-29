"""Compare small, real-valued tensor exports with explicit per-element tolerances."""
import argparse
import json
import math
from pathlib import Path

SPECIAL = {"NaN", "Inf", "-Inf"}


def tensor(record):
    if not isinstance(record, dict) or record.keys() != {"shape", "dtype", "values"}:
        raise ValueError("expected shape, dtype and values")
    shape, dtype, values = record["shape"], record["dtype"], record["values"]
    if not isinstance(shape, list) or any(type(x) is not int or x < 0 for x in shape):
        raise ValueError("shape must be a list of nonnegative integers")
    if not isinstance(dtype, str) or not dtype.strip():
        raise ValueError("dtype is required")
    if not isinstance(values, list) or len(values) != math.prod(shape) or not values:
        raise ValueError("need a nonempty flat array matching shape")
    for v in values:
        if type(v) not in (int, float) and not (isinstance(v, str) and v in SPECIAL):
            raise ValueError("invalid tensor element")
    return shape, dtype, values


def index(flat, shape):
    pos = []
    for dim in reversed(shape):
        flat, offset = divmod(flat, dim)
        pos.append(offset)
    return pos[::-1]


def check(data, atol, rtol):
    if any(type(t) not in (int, float) or not math.isfinite(t) or t < 0 for t in (atol, rtol)):
        raise ValueError("tolerances must be finite and nonnegative")
    if not isinstance(data, dict) or data.keys() != {"expected", "actual"}:
        raise ValueError("expected two tensor records")
    shape, dtype, ref = tensor(data["expected"])
    dims, kind, values = tensor(data["actual"])
    if (shape, dtype) != (dims, kind):
        return {"passed": False, "reason": "metadata", "expected": [shape, dtype], "actual": [dims, kind]}
    if dtype.lower().startswith(("int", "uint", "bool")) and (atol or rtol):
        raise ValueError("use exact comparisons for integer tensors")
    nonfinite = bad = 0
    first = worst = maximum = None
    for i, (target, observed) in enumerate(zip(ref, values)):
        if any(isinstance(v, str) or not math.isfinite(v) for v in (target, observed)):
            nonfinite += 1
            failed = True
        else:
            error = abs(observed - target)
            allowed = atol + rtol * abs(target)
            if not math.isfinite(error) or not math.isfinite(allowed):
                raise ValueError("comparison exceeds numeric range")
            failed = (observed != target) if allowed == 0 else error > allowed
            if maximum is None or error > maximum:
                maximum, worst = error, index(i, shape)
        if failed:
            bad += 1
            if first is None:
                first = index(i, shape)
    return {"passed": bad == 0, "elements": len(ref), "failed": bad, "nonfinite_pairs": nonfinite,
            "first_failure": first, "max_finite_abs_error": maximum, "max_error_index": worst}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--atol", type=float, required=True)
    parser.add_argument("--rtol", type=float, required=True)
    args = parser.parse_args()
    try:
        out = check(json.loads(args.input.read_text(encoding="utf-8-sig")), args.atol, args.rtol)
        print(json.dumps(out, ensure_ascii=False, allow_nan=False))
        return int(not out["passed"])
    except (ValueError, OverflowError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
