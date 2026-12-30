"""Evaluate one authorized job's observations. No remote access or writes."""
import argparse
import json
from pathlib import Path


def require(ok, message):
    if not ok:
        raise ValueError(message)


def unique(pairs):
    data = dict(pairs)
    require(len(data) == len(pairs), "duplicate field")
    return data


def assess(data):
    mandatory = {"schema", "process", "exit_code", "marker", "artifact_verified"}
    require(isinstance(data, dict) and mandatory <= data.keys() <= mandatory | {"progress"}
            and data["schema"] == "job-observation/1", "expected one job-observation/1")
    proc, rc, mark, checked = (data[k] for k in ("process","exit_code","marker","artifact_verified"))
    require(proc in ("active","gone","zombie","unknown") and mark in ("success","failure","none")
            and (rc is None or type(rc) is int and -255 <= rc <= 255) and
            (checked is None or type(checked) is bool), "invalid process state or evidence")
    change = None
    if "progress" in data:
        p = data["progress"]
        require(isinstance(p,dict) and set(p)=={"before","after","interval_ms"}
                and all(type(x) is int and 0 <= x < 2**63 for x in p.values())
                and p["interval_ms"]>0, "use two comparable nonnegative counts and a positive interval")
        change = p["after"] - p["before"]
    success = rc == 0 or mark == "success"
    failure = (rc is not None and rc != 0) or mark == "failure"
    if (success and failure) or (proc == "active" and (success or failure)):
        status = "conflict"
    elif failure or (success and checked is False):
        status = "failed"
    elif proc in ("gone","zombie") and success and checked is True:
        status = "verified"
    elif proc == "active":
        status = "progress" if change is not None and change > 0 else "active_unconfirmed"
    else:
        status = "unknown"
    return dict(schema="job-status/1",status=status,delta=change,
                requires_check=status != "verified",exit_code=rc)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("observation",type=Path)
    item=p.parse_args().observation
    try:
        require(item.is_file() and not item.is_symlink() and item.stat().st_size<=65536,
                "expected a small local observation")
        report=assess(json.loads(item.read_text(encoding="utf-8-sig"),object_pairs_hook=unique))
    except (ValueError, OSError, RecursionError):
        p.error("check the job observation fields and input")
    print(json.dumps(report))
    return int(report["requires_check"])


if __name__=="__main__":
    raise SystemExit(main())
