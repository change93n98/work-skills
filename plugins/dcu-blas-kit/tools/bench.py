"""Offline BLAS checks and opt-in execution. Python 3.10+, no shell evaluation."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import statistics
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blas_common import BINARY, compare, idle_devices, kernel, measurement, parse_cases, require, select_devices


def command(case, config, devices, optimized=False, diagnostic=False):
    binary = config.binary or f"/opt/dtk/lib/{case.engine}/benchmark_tool/{BINARY[case.engine]}"
    require(binary.startswith("/") and config.optimized.startswith("/"), "use absolute verified paths")
    gpu = ",".join(map(str, devices))
    args = list(case.args)
    if case.engine == "rocblas":
        require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", config.container or ""), "specify a container")
        args0 = ["docker","exec",config.container,"env","-u","TENSILE_DB","-u","ROCBLAS_TENSILE_LIBPATH",
                 "HIP_VISIBLE_DEVICES="+gpu]
        if optimized:
            args0.append("ROCBLAS_TENSILE_LIBPATH="+config.optimized)
        if diagnostic:
            args0.append("TENSILE_DB=0x8000")
        return [*args0, "timeout", str(config.timeout), binary, *args], None
    env = dict(os.environ, HIP_VISIBLE_DEVICES=gpu)
    require(not diagnostic, "hipBLASLt records the kernel during timing")
    if optimized:
        env["LD_LIBRARY_PATH"] = os.pathsep.join(filter(None, (config.optimized,env.get("LD_LIBRARY_PATH"))))
    if "--print_kernel_info" not in args:
        args.insert(0,"--print_kernel_info")
    return [binary, *args], env


def execute(case, config, devices, phase, output):
    argv, env = command(case, config, devices, phase.startswith("optimized"), phase.endswith("_kernel"))
    attempts = 5 if case.engine == "hipblaslt" else 1
    folder = output/"logs"/phase
    folder.mkdir(parents=True, exist_ok=True)
    for i in range(attempts):
        try:
            p = subprocess.run(argv, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, timeout=config.timeout+10 if env is None else config.timeout)
            text = p.stdout.decode("utf-8","replace")
        except subprocess.TimeoutExpired as exc:
            (folder/f"line_{case.number}-{i+1}.log").write_bytes(exc.stdout or b"")
            raise ValueError("timeout") from exc
        (folder/f"line_{case.number}-{i+1}.log").write_bytes(p.stdout)
        if not p.returncode:
            return text
        if i+1 == attempts or not re.search(r"rate limit|too many requests|\b429\b",text,re.I):
            raise ValueError("benchmark failed")
        time.sleep(3*2**i)


def phases(cases):
    if cases[0].engine == "rocblas":
        return ((case, phase) for phase in ("baseline","optimized","baseline_kernel","optimized_kernel")
                for case in cases)
    return ((case, phase) for case in cases for phase in ("baseline","optimized"))


def write_csv(path, rows, keys):
    with path.open("x", encoding="utf-8", newline="") as stream:
        w = csv.DictWriter(stream, fieldnames=keys, extrasaction="ignore", restval="N/A")
        w.writeheader()
        w.writerows(rows)


def benchmark(args):
    require(args.execute, "explicit --execute required for device access")
    require(args.timeout > 0, "positive timeout required")
    roc = args.engine == "rocblas"
    if roc:
        require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*",args.container or "") and
                args.input.startswith("/"), "use a named container and absolute input path")
        prefix = ["docker","exec",args.container]
        data = subprocess.check_output([*prefix,"cat","--",args.input], timeout=30)
    else:
        require(not args.container, "run hipBLASLt in its target environment")
        prefix = []
        data = Path(args.input).read_bytes()
    cases = parse_cases(data.decode("utf-8-sig"),args.engine)
    cards = [int(x) for x in args.cards.split(",") if x.isascii() and x.isdigit()]
    require(len(cards)==len(set(cards))==len(args.cards.split(",")), "specify distinct authorized card IDs")
    free = idle_devices(subprocess.check_output([*prefix,"hy-smi"],timeout=30,encoding="utf8"))
    selected = select_devices([x for x in free if x in cards],"all" if roc else "first")
    require(selected, "no idle card in the authorized set")
    command(cases[0],args,selected)
    out = args.out
    out.mkdir(parents=True, exist_ok=False, mode=0o700)
    rows = {c.number:dict(line=c.number,**c.values) for c in cases}
    measurements = {}
    findings = []

    def mark(n, tag):
        findings.append(dict(id=f"case-{n}-{tag}", subject="GEMM", check=tag, evidence=[dict(line=n)]))

    for case, phase in phases(cases):
        row = rows[case.number]
        try:
            text = execute(case,args,selected,phase,out)
            if not phase.endswith("_kernel"):
                result=measurement(text,case.values,include_case=True,engine=case.engine)
                measurements[(case.number,phase)]=result
                for k in ("gflops","us"):
                    row[f"{phase}_{k}"] = result[k]
            if not roc or phase.endswith("_kernel"):
                key = phase if roc else phase+"_kernel"
                row[key] = kernel(text)
                if row[key] == "N/A":
                    mark(case.number, key+"-unknown")
        except (ValueError, OSError, OverflowError) as exc:
            mark(case.number,phase+"-invalid")
            print(f"Case {case.number}, {phase}: {exc}",file=sys.stderr)
            if isinstance(exc, OSError) or str(exc) == "timeout":
                break
        if not roc:
            time.sleep(2)
    ratios = []
    for n,row in rows.items():
        try:
            pair=compare(*(measurements[(n,s)] for s in ("baseline","optimized")))
        except (ValueError,OverflowError,KeyError):
            mark(n,"not-comparable")
            continue
        ratios.append(pair["us_pct"]/100)
        row.update({key:f"{v:.2f}%" for key,v in pair.items()})
    cols=["line",*cases[0].values]
    metrics=[f"{s}_{k}" for s in ("baseline","optimized") for k in ("kernel","gflops","us")]
    write_csv(out/"results.csv",rows.values(),[*cols,*metrics,"gflops_pct","us_pct"])
    if roc:
        for side in ("baseline","optimized"):
            write_csv(out/(side+"_results.csv"),rows.values(),[*cols,side+"_gflops",side+"_us"])
            write_csv(out/(side+"_kernel.csv"),[dict(line=n,kernel=r.get(side+"_kernel","N/A"))
                      for n,r in rows.items()],["line","kernel"])
    source = hashlib.sha256(data).hexdigest()
    report = dict(schema="skill-findings/0.1",skill="blas-compare" if roc else "blaslt-compare",
                  complete=True,findings=findings,sample_sha256=source,stats=dict(issues=len(findings)))
    (out/"findings.json").write_text(json.dumps(report,indent=2),encoding="utf8")
    result=dict(usable=len(ratios),total=len(rows),devices=selected,issues=len(findings))
    if ratios:
        result.update(mean_us_ratio=statistics.mean(ratios),min_us_ratio=min(ratios),max_us_ratio=max(ratios),
                      faster=sum(x>1 for x in ratios),slower=sum(x<1 for x in ratios))
    (out/"summary.json").write_text(json.dumps(result,indent=2),encoding="utf8")
    with (out/"results.csv").open(encoding="utf8") as table:
        records=list(csv.reader(table))
    lines=["# GEMM comparison", "", "| "+" | ".join(records[0])+" |","|"+"---|"*len(records[0])]
    lines.extend("| "+" | ".join(x.replace("|","/") for x in r)+" |" for r in records[1:])
    (out/"comparison_table.md").write_text("\n".join(lines)+"\n",encoding="utf8")
    return result, int(len(ratios) != len(rows))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="mode",required=True)
    dev=sub.add_parser("devices")
    dev.add_argument("input",type=Path)
    dev.add_argument("--policy",choices=("first","all","contiguous"),required=True)
    dev.add_argument("--count",type=int,default=1)
    prep=sub.add_parser("plan")
    prep.add_argument("engine",choices=BINARY)
    prep.add_argument("input",type=Path)
    pair=sub.add_parser("compare")
    pair.add_argument("baseline",type=Path)
    pair.add_argument("optimized",type=Path)
    run=sub.add_parser("run")
    run.add_argument("engine",choices=BINARY)
    run.add_argument("--input",required=True)
    run.add_argument("--optimized",required=True)
    run.add_argument("--binary")
    run.add_argument("--container")
    run.add_argument("--out",required=True,type=Path)
    run.add_argument("--cards",required=True)
    run.add_argument("--timeout",type=int,default=300)
    run.add_argument("--execute",action="store_true")
    args=p.parse_args()
    rc=0
    try:
        if args.mode=="devices":
            ids=select_devices(idle_devices(args.input.read_text(encoding="utf-8-sig")),args.policy,args.count)
            result=dict(devices=ids)
            rc=int(not ids)
        elif args.mode=="plan":
            cases=parse_cases(args.input.read_text(encoding="utf-8-sig"),args.engine)
            result=dict(cases=[dict(line=c.number,**c.values) for c in cases],
                        phases=[(c.number,s) for c,s in phases(cases)])
        elif args.mode=="compare":
            result=compare(*(measurement(q.read_text(encoding="utf-8-sig"),include_case=True)
                             for q in (args.baseline,args.optimized)))
        else:
            result,rc=benchmark(args)
        print(json.dumps(result,allow_nan=False))
        return rc
    except (ValueError,OverflowError,OSError,csv.Error,subprocess.SubprocessError) as exc:
        p.error(str(exc))


if __name__=="__main__":
    raise SystemExit(main())
