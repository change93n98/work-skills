"""Sealed three-condition instruction experiments. No model, network, or shell built in."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time

HERE = Path(__file__).resolve()
ROOT = HERE.parents[5]
sys.path[:0] = [str(HERE.parent), str(ROOT / "scripts/shared")]
from rsi import digest, fingerprint, require, unique
from ws_sampling import center_spread, time_margin

ARMS = ("full", "thin", "minimal")
HEX = re.compile(r"[a-f0-9]{64}")
SLUG = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
SIZES = ("input_tokens", "cached_input_tokens", "output_tokens",
         "reasoning_output_tokens", "cache_write_input_tokens")
MEASURES = (*SIZES, "total_tokens", "uncached_input_tokens", "elapsed_ms")
PLAN = "skill-ablation-plan/1"
REPORT = "skill-ablation-report/1"


def fields(obj, keys):
    require(isinstance(obj, dict) and obj.keys() == set(keys), "unexpected fields")


def number(x, low=0, high=10**15):
    return type(x) is int and low <= x <= high


def name(x):
    return isinstance(x, str) and SLUG.fullmatch(x) and not re.search(
        r"(?:gh[pousr]_|sk-|akia)[a-z0-9_-]{12,}", x, re.I)


def string(x):
    return isinstance(x, str) and 0 < len(x.strip()) <= 256000


def load(path):
    path = Path(path)
    require(not path.is_symlink() and path.is_file() and path.stat().st_size <= 16*1024*1024,
            "expected a small regular file")
    data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)
    fingerprint(data)
    return data


def directory(path):
    path = Path(path).expanduser().absolute()
    require(path.resolve() == path and not path.is_relative_to(ROOT),
            "choose a real private directory outside this release")
    return path


def create(path, data):
    """Publish once, atomically, without replacing a prior trial."""
    raw = json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False).encode()
    require(len(raw) <= 16*1024*1024, "oversized record")
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        f.write(raw)
    try:
        try:
            os.link(tmp, path)
        except FileExistsError:
            require(load(path) == data, "conflicting immutable record")
    finally:
        tmp.unlink()


def render_prompt(spec, case, arm):
    """Only the authorized text goes into the request. Do not send the plan or labels."""
    require(arm in ARMS, "bad condition")
    text = case[arm] if arm != "minimal" else ""
    return "\n\n".join([spec["common"], text, case["question"]])


def build(spec):
    fields(spec, ("schema", "mode", "protocol", "controls", "common", "repeats",
                  "min_input_pct", "time_floor_pct", "cases"))
    require(spec["schema"] == "skill-ablation/1" and spec["mode"] in ("replay", "fixture")
            and name(spec["protocol"]) and string(spec["common"]), "invalid study identity")
    n = spec["repeats"]
    require(number(n, 3, 30) and n % 3 == 0 and number(spec["min_input_pct"], 1, 99)
            and number(spec["time_floor_pct"], 1, 99), "choose balanced repeats and thresholds")
    controls = spec["controls"]
    require(isinstance(controls, dict) and all(controls.get(k) for k in
            ("model", "runtime", "judge", "settings")), "freeze model, runtime, settings and judge")
    cases = spec["cases"]
    require(isinstance(cases, list) and 1 <= len(cases) <= 200, "invalid case count")
    frozen, seen, questions = {}, set(), set()
    for case in cases:
        fields(case, ("id", "skill", "sample_sha256", "question", "full", "thin", "expected", "guards"))
        key, producer, raw = case["id"], case["skill"], case["sample_sha256"]
        require(name(key) and name(producer) and key not in frozen and isinstance(raw, str)
                and HEX.fullmatch(raw) and raw not in seen, "duplicate task or sample")
        require(all(string(case[k]) for k in ("full", "thin", "question")) and
                case["full"].strip() != case["thin"].strip(), "need distinct text and a question")
        qid = fingerprint(case["question"].strip())
        require(qid not in questions, "a repeated question is not an independent task")
        seen.add(raw)
        questions.add(qid)
        expected, guards = case["expected"], case["guards"]
        require(isinstance(expected, dict) and 1 <= len(expected) <= 256 and
                all(name(k) and string(v) and len(v) <= 96 for k,v in expected.items()),
                "expected named checks and short categorical answers")
        require(isinstance(guards, list) and guards and all(name(k) for k in guards)
                and len(set(guards)) == len(guards) and set(guards) <= expected.keys(),
                "protect at least one check per task")
        frozen[key] = dict(skill=producer, sample_sha256=raw, question=qid,
            documents={arm:digest(case[arm].encode()) for arm in ARMS[:2]},
            prompts={arm:digest(render_prompt(spec, case, arm).encode()) for arm in ARMS},
            expected={k:fingerprint(v) for k,v in expected.items()}, guards=sorted(guards))
    # Rotate cases, balance all three positions and reverse directions across tasks/blocks.
    source = fingerprint(spec)
    schedule = []
    ordered = sorted(frozen)
    for cycle in range(n):
        for j in range(len(ordered)):
            i = (j + cycle) % len(ordered)
            key = ordered[i]
            direction = 1 if (i + cycle//3) % 2 == 0 else -1
            for pos in range(3):
                arm = ARMS[(cycle+i+direction*pos) % 3]
                trial = fingerprint([source, key, cycle, arm])[:24]
                schedule.append(dict(id=trial, case=key, arm=arm, repeat=cycle+1))
    return dict(schema=PLAN, mode=spec["mode"], protocol=spec["protocol"], source=source,
                controls=fingerprint(controls), common=digest(spec["common"].encode()),
                repeats=n, min_input_pct=spec["min_input_pct"], time_floor_pct=spec["time_floor_pct"],
                cases=frozen, schedule=schedule)


def freeze(spec, out):
    plan = build(spec)
    out = directory(out)
    out.mkdir(parents=True, mode=0o700, exist_ok=False)
    (out/"runs").mkdir(mode=0o700)
    create(out/"plan.json", plan)
    return fingerprint(plan)


def opened(out, pin):
    out = directory(out)
    plan = load(out/"plan.json")
    require(plan["schema"] == PLAN and fingerprint(plan) == pin, "wrong plan fingerprint")
    require((out/"runs").is_dir() and (out/"runs").resolve() == out/"runs", "linked outcome directory")
    return plan


def request(spec, plan, trial):
    require(fingerprint(spec) == plan["source"], "experiment changed after registration")
    row = next((r for r in plan["schedule"] if r["id"] == trial), None)
    require(row, "unknown trial")
    case = next(c for c in spec["cases"] if c["id"] == row["case"])
    prompt = render_prompt(spec, case, row["arm"])
    require(digest(prompt.encode()) == plan["cases"][row["case"]]["prompts"][row["arm"]],
            "request changed")
    return prompt


def tokens(usage):
    require(isinstance(usage,dict) and set(SIZES[:3]) <= usage.keys() <= set(SIZES)
            and all(number(v) for v in usage.values()), "use actual integer token counts")
    x = dict.fromkeys(SIZES)
    x.update(usage)
    require(x["input_tokens"] > 0 and x["output_tokens"] > 0 and
            x["cached_input_tokens"] <= x["input_tokens"] and
            (x["reasoning_output_tokens"] or 0) <= x["output_tokens"] and
            (x["cache_write_input_tokens"] or 0) <= x["input_tokens"], "inconsistent usage")
    return x


def receipt(plan, row, observation):
    """Records no user text, raw model answer, credentials, or command line."""
    fields(observation, ("id", "controls", "prompt_sha256", "usage", "elapsed_ns",
                         "answers", "fresh", "tool_calls", "clean"))
    case = plan["cases"][row["case"]]
    require(observation["id"] == row["id"] and observation["controls"] == plan["controls"] and
            observation["prompt_sha256"] == case["prompts"][row["arm"]], "wrong trial or controls")
    require(observation["fresh"] is True and observation["clean"] is True and
            number(observation["tool_calls"],0,0), "isolation or tool-use violation")
    a = observation["answers"]
    require(isinstance(a,dict) and a.keys() == case["expected"].keys()
            and all(string(v) and len(v)<=96 for v in a.values()), "missing or invalid responses")
    require(number(observation["elapsed_ns"],1), "invalid elapsed time")
    return dict(id=row["id"], controls=observation["controls"], prompt_sha256=observation["prompt_sha256"],
        elapsed_ns=observation["elapsed_ns"], usage=tokens(observation["usage"]),
        decisions={k:fingerprint(v) for k,v in a.items()}, fresh=True, clean=True, tool_calls=0)


def verify_record(plan, row, rec):
    fields(rec, ("id","controls","prompt_sha256","decisions","usage","elapsed_ns","fresh","clean","tool_calls"))
    case = plan["cases"][row["case"]]
    require(rec["id"]==row["id"] and rec["controls"]==plan["controls"] and
            rec["prompt_sha256"]==case["prompts"][row["arm"]] and number(rec["elapsed_ns"],1)
            and rec["fresh"] is True and rec["clean"] is True and number(rec["tool_calls"],0,0),
            "invalid trial binding or isolation")
    require(isinstance(rec["decisions"],dict) and rec["decisions"].keys()==case["expected"].keys()
            and all(isinstance(v,str) and HEX.fullmatch(v) for v in rec["decisions"].values()),
            "missing decisions")
    require(isinstance(rec["usage"],dict) and set(rec["usage"])==set(SIZES),"incomplete usage")
    tokens({k:v for k,v in rec["usage"].items() if v is not None})
    return rec


def read_runs(out, plan):
    folder = directory(out)/"runs"
    expected = {row["id"]+".json": row for row in plan["schedule"]}
    require(len(expected)==len(plan["schedule"]) and
            all(re.fullmatch("[0-9a-f]{24}[.]json", k) for k in expected), "bad trial identifiers")
    require(all(p.name in expected for p in folder.iterdir() if not p.name.startswith("tmp")),
            "unplanned trial files")
    results = []
    for row in plan["schedule"]:
        p = folder/(row["id"]+".json")
        if not p.exists():
            break
        results.append(verify_record(plan,row,load(p)))
    require(len(results)==len(list(folder.glob("*.json"))), "out-of-order or missing trial")
    return results


def submit(out, pin, observation):
    plan = opened(out, pin)
    rows = plan["schedule"]
    index = next((i for i,r in enumerate(rows) if r["id"] == observation["id"]),None)
    require(index is not None and index <= len(read_runs(out,plan)), "wrong turn order")
    data = receipt(plan, rows[index], observation)
    create(directory(out)/"runs"/(data["id"]+".json"), data)
    return data["id"]


def execute(spec, out, pin, respond, *, limit=None):
    """Approved local adapter only. It receives just the prompt, never the arm or answer key.

    The adapter returns answers, usage, fresh, tool_calls and clean, and must verify
    the active model, settings and isolation. A failed call stops before the next trial.
    """
    plan = opened(out, pin)
    require(build(spec) == plan and callable(respond) and
            (limit is None or number(limit,1)), "changed study or invalid adapter")
    prior = len(read_runs(out,plan))
    for row in plan["schedule"][prior:][:limit]:
        text = request(spec, plan, row["id"])
        seal = digest(text.encode())
        start = time.perf_counter_ns()
        result = respond(text)
        elapsed = time.perf_counter_ns()-start
        fields(result, ("answers","usage","fresh","tool_calls","clean"))
        observation = dict(result,id=row["id"],controls=plan["controls"],prompt_sha256=seal,elapsed_ns=elapsed)
        submit(out,pin,observation)
    return progress(out, pin)


def progress(out, pin):
    plan = opened(out, pin)
    n = len(read_runs(out, plan))
    todo = plan["schedule"][n:]
    return dict(pin=pin, finished=n, planned=len(plan["schedule"]), next=todo[0]["id"] if todo else None)


def metrics(rec):
    x = rec["usage"]
    return dict(x, elapsed_ms=rec["elapsed_ns"]/1e6,
                total_tokens=x["input_tokens"]+x["output_tokens"],
                uncached_input_tokens=x["input_tokens"]-x["cached_input_tokens"])


def aggregate(values):
    if None in values:
        return None
    mid, mad = center_spread(values)
    return dict(median=mid, mad=mad, low=min(values), high=max(values), total=sum(values))


def summarize(records, case):
    answers = case["expected"]
    misses = [{k for k,y in r["decisions"].items() if y != answers[k]} for r in records]
    errors = Counter(k for row in misses for k in row)
    totals = {m:aggregate([metrics(r)[m] for r in records]) for m in MEASURES}
    return dict(metrics=totals, errors=sum(errors.values()), failed_trials=sum(map(bool,misses)),
                errors_by_check=dict(errors), majority_errors=sorted(
                    k for k,v in errors.items() if 2*v > len(records)),
                guard_failures=sum(errors[k] for k in case["guards"]))


def contrast(a,b,plan):
    changed = {}
    for k in MEASURES:
        left,right = a["metrics"][k],b["metrics"][k]
        if not left or not right:
            continue
        base = left["median"]
        delta = base - right["median"]
        changed[k] = dict(delta=delta,pct=100*delta/base if base else None)
    x,y = a["metrics"]["elapsed_ms"],b["metrics"]["elapsed_ms"]
    margin = time_margin(x["median"],x["mad"],y["mad"],plan["time_floor_pct"])
    elapsed = changed["elapsed_ms"]["delta"]
    old,new = set(a["majority_errors"]),set(b["majority_errors"])
    regressions = sorted(k for k,v in b["errors_by_check"].items()
                         if v > a["errors_by_check"].get(k,0))
    return dict(saved=changed, time_margin_ms=margin,
        time="faster" if elapsed>margin else "slower" if elapsed < -margin else "within_margin",
        fixed=sorted(old-new),introduced=sorted(new-old),worsened=regressions,
        unsafe=bool(b["guard_failures"] or regressions))


def summarize_group(arms):
    totals = dict(tasks=len(arms),errors=sum(x["errors"] for x in arms),
                  failed_trials=sum(x["failed_trials"] for x in arms),
                  guard_failures=sum(x["guard_failures"] for x in arms),
                  majority_errors=sum(len(x["majority_errors"]) for x in arms))
    for field,key in (("median_sum","median"),("actual_sum","total")):
        totals[field] = {}
        for m in MEASURES:
            vals = [x["metrics"][m] for x in arms]
            totals[field][m] = sum(x[key] for x in vals) if all(vals) else None
    return totals


def score(out, pin, evidence=None):
    plan = opened(out, pin)
    records = read_runs(out, plan)
    require(len(records)==len(plan["schedule"]), "incomplete experiment, see progress")
    require(evidence is None or evidence == fingerprint(records), "evidence differs from previous report")
    per_case = {}
    for key,case in plan["cases"].items():
        arms = {a:summarize([r for r,s in zip(records,plan["schedule"])
                             if s["case"]==key and s["arm"]==a],case) for a in ARMS}
        thin = contrast(arms["full"],arms["thin"],plan)
        minimal = contrast(arms["thin"],arms["minimal"],plan)
        if thin["unsafe"]:
            action="review_quality"
        elif thin["time"]=="slower":
            action="review_cost"
        elif arms["thin"]["errors"]:
            action="review_remaining_errors"
        elif thin["saved"]["input_tokens"]["pct"] < plan["min_input_pct"]:
            action="too_little_evidence"
        elif not minimal["unsafe"]:
            action="test_smaller_on_holdout"
        else:
            action="recheck_thin_on_holdout"
        per_case[key] = dict(skill=case["skill"],sample_sha256=case["sample_sha256"],
            documents=case["documents"],checks=len(case["expected"]), arms=arms,
            full_vs_thin=thin,thin_vs_minimal=minimal, next=action)
    totals = {arm:summarize_group([row["arms"][arm] for row in per_case.values()]) for arm in ARMS}
    return dict(schema=REPORT, protocol=plan["protocol"], mode=plan["mode"],
                plan=pin, evidence=fingerprint(records), trials=len(records), repeats=plan["repeats"],
                distinct_cases=len(per_case),checks=sum(x["checks"] for x in per_case.values()),
                totals=totals, cases=per_case, actions=dict(Counter(x["next"] for x in per_case.values())),
                publish=False)


def for_audit(audit, study, pin, spec=None):
    """Associate an experiment with a catalog without promoting an annotation."""
    result = score(study, pin)
    anchors = {}
    if spec is not None:
        require(build(spec) == opened(study,pin), "audit input differs from frozen experiment")
        anchors = spec["controls"].get("entry_digests", {})
        require(isinstance(anchors,dict), "invalid entry pins")
    rows = []
    for trial, row in result["cases"].items():
        skill = row["skill"]
        sha = audit["files"].get(skill+"/SKILL.md",{}).get("sha256")
        expected = anchors.get(skill,{})
        require(isinstance(expected,dict), "invalid candidate pin")
        if not sha:
            binding = "unavailable"
        elif sha == row["documents"]["thin"]:
            binding = "exact_text"
        elif sha == expected.get("thin"):
            binding = "declared_extract"
        else:
            binding = "unmatched"
        rows.append(dict(task=trial, skill=skill, binding=binding, observed=row["next"],
                         input_pct=row["full_vs_thin"]["saved"]["input_tokens"]["pct"],
                         regressions=row["full_vs_thin"]["worsened"],
                         action="review" if binding=="exact_text" else "check_scope"))
    return dict(mode=result["mode"],plan=pin,evidence=result["evidence"],rows=rows)


def render(report):
    lines=["# RSI 消融实验", "",
           f"来源 {report['mode']}，{report['distinct_cases']} 个不同输入，每组重复 {report['repeats']} 次。",
           "总 Token = 输入 + 输出。缓存属于输入，推理属于输出。用时按各题中位数求和。",
           "", "| 条件 | 实际输入 | 其中缓存 | 输出 | 总 Token | 用时合计 ms | 逐次错项 | 多数轮答错的判断点 |",
           "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for arm,label in zip(ARMS,("原说明","精简说明","仅公共约束")):
        r = report["totals"][arm]
        u = r["actual_sum"]
        lines.append(f"| {label} | {u['input_tokens']} | {u['cached_input_tokens']} | {u['output_tokens']} | "
                     f"{u['total_tokens']} | {r['median_sum']['elapsed_ms']:.1f} | {r['errors']} | {r['majority_errors']} |")
    lines += ["","| 任务 | 技能 | 输入变化 | 时间变化 | 逐次错项 A / B / C | 待复核 |",
              "|---|---|---:|---:|---|---|"]
    for k,r in report["cases"].items():
        delta = r["full_vs_thin"]["saved"]
        errors = " / ".join(str(r["arms"][a]["errors"]) for a in ARMS)
        lines.append(f"| {k} | {r['skill']} | {-delta['input_tokens']['pct']:+.2f}% | "
                     f"{-delta['elapsed_ms']['pct']:+.2f}% | {errors} | {r['next']} |")
    lines += ["","A、B、C 分别对应原说明、精简说明和仅公共约束。负值表示减少。",
              "计时包含宿主启动、缓存和服务波动。对照仅评价固定输入的单轮判定。复核建议不会改动或发布技能。"]
    return "\n".join(lines)+"\n"


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    cmd=p.add_subparsers(dest="op",required=True)
    for op in ("freeze","progress","prompt","submit","report"):
        q=cmd.add_parser(op)
        q.add_argument("--study",required=True,type=Path)
        if op != "freeze":
            q.add_argument("--pin",required=True)
        if op in ("freeze","prompt"):
            q.add_argument("--spec",required=True,type=Path)
        if op=="prompt":
            q.add_argument("--trial",required=True)
        if op=="submit":
            q.add_argument("--record",required=True,type=Path)
        if op=="report":
            q.add_argument("--markdown",action="store_true")
            q.add_argument("--evidence",help="verify against a separately retained result fingerprint")
    a=p.parse_args(argv)
    try:
        if a.op=="freeze":
            pin=freeze(load(a.spec),a.study)
            result=progress(a.study,pin)
        elif a.op=="progress":
            result=progress(a.study,a.pin)
        elif a.op=="prompt":
            require(a.trial==progress(a.study,a.pin)["next"],"request the next trial only")
            plan=opened(a.study,a.pin)
            content=request(load(a.spec),plan,a.trial)
            result=dict(id=a.trial,controls=plan["controls"],prompt_sha256=digest(content.encode()),text=content)
        elif a.op=="submit":
            submit(a.study,a.pin,load(a.record))
            result=progress(a.study,a.pin)
        else:
            result=score(a.study,a.pin,a.evidence)
            if a.markdown:
                print(render(result),end="")
                return 0
        print(json.dumps(result,ensure_ascii=False,allow_nan=False,indent=2))
    except (TypeError, KeyError, AttributeError, ValueError, OSError, OverflowError, RecursionError) as exc:
        p.error(str(exc) if type(exc) is ValueError else "check study files and identifiers")
    return 0


if __name__=="__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
