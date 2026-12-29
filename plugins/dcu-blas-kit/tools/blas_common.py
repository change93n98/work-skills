"""Pure parsers and comparisons shared by rocBLAS and hipBLASLt. No device access."""
import csv
from dataclasses import dataclass
from decimal import Decimal
import math
from pathlib import PurePosixPath
import re
import shlex

BINARY = {"rocblas": "rocblas-bench", "hipblaslt": "hipblaslt-bench"}
TRANSPOSE = {"rocblas": ("transposeA", "transposeB"), "hipblaslt": ("transA", "transB")}
TYPES = ("a_type", "b_type", "c_type", "d_type", "compute_type")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def idle_devices(text):
    """Expect a named utilization table. Ambiguous IDs, rows, or layouts cannot select cards."""
    columns = None
    idle = []
    seen = set()
    for line in text.splitlines():
        fields = line.split("←", 1)[0].replace("|", " ").lower().split()
        if not fields or set("".join(fields)) <= set("+-="):
            continue
        if "vram%" in fields or "hcu%" in fields:
            labels = [c for c in ("hcu", "dcu", "gpu", "id", "index", "device") if c in fields]
            require(len(labels) == 1, "need one device ID column")
            names = (labels[0], "vram%", "hcu%")
            require(all(fields.count(c) == 1 for c in names), "missing or duplicate utilization column")
            require(columns is None, "multiple utilization tables")
            columns = tuple(fields.index(c) for c in names)
            width = len(fields)
            continue
        if columns is None:
            continue
        i, m, u = columns
        require(len(fields) == width and fields[i].isascii() and fields[i].isdigit(),
                "unrecognized device row or missing field")
        device = int(fields[i])
        require(device not in seen, "duplicate device")
        seen.add(device)
        usage = []
        for value in (fields[m], fields[u]):
            require(re.fullmatch(r"\d+(?:\.\d+)?%", value), "invalid utilization")
            amount = Decimal(value[:-1])
            require(amount <= 100, "utilization out of range")
            usage.append(amount)
        if not any(usage):
            idle.append(device)
    require(seen, "no supported device table")
    return idle


def select_devices(idle, policy, count=1):
    require(type(count) is int and count > 0, "invalid device count")
    require(policy in ("first", "all", "contiguous"), "unknown selection policy")
    if policy != "contiguous":
        require(count == 1, "count requires contiguous policy")
        return idle[:1] if policy == "first" else idle[:]
    if len(idle) >= count:
        available = set(idle)
        for first in sorted(idle):
            if all(d in available for d in range(first, first + count)):
                return list(range(first, first + count))
    return []


@dataclass(frozen=True)
class Case:
    number: int
    engine: str
    args: tuple
    values: dict


def parse_cases(text, engine):
    require(engine in BINARY, "unsupported engine")
    cases = []
    for line_no, line in enumerate(text.splitlines(),1):
        if not line.strip() or line.strip().startswith("#"):
            continue
        tokens = shlex.split(line)
        if tokens and tokens[0].isdigit() and engine == "rocblas":
            tokens = tokens[1:]
        require(tokens and PurePosixPath(tokens[0]).name == BINARY[engine], "unexpected benchmark binary")
        # Only forward tokens as argv to a trusted binary selected separately by the operator.
        args = tokens[1:]
        require(all(re.fullmatch(r"[a-zA-Z0-9_.:+,=-]+", w) for w in args),
                "use literal scalar benchmark arguments")
        fields = {}
        pos = 0
        while pos < len(args):
            token = args[pos]
            require(re.fullmatch(r"--?[A-Za-z][A-Za-z0-9_-]*(?:=.+)?", token), "expected option")
            key, eq, value = token.lstrip("-").partition("=")
            require(key not in fields, "duplicate benchmark option")
            if not eq:
                if pos+1 < len(args) and not re.match(r"--?[A-Za-z]", args[pos+1]):
                    pos += 1
                    value = args[pos]
                else:
                    value = None
            require(value is not None or key in ("bias_vector","print_kernel_info"), "missing option value")
            fields[key] = value
            pos += 1
        for name in ("f","function"):
            if name in fields:
                require(re.fullmatch(r"gemm(?:_[a-z0-9]+)*",fields[name]), "GEMM functions only")
        ta, tb = TRANSPOSE[engine]
        require(not set(TRANSPOSE["hipblaslt" if engine == "rocblas" else "rocblas"]) & fields.keys(),
                "transpose options for wrong engine")
        for key in ("m", "n", "k"):
            require((fields.get(key) or "").isdigit() and int(fields[key]) > 0, "need positive m, n, k")
        for key in (ta, tb):
            require((fields.get(key) or "").upper() in ("N", "T", "C"), "need explicit transposes")
        require(all(fields.get(key) for key in TYPES), "missing type")
        values = {k: fields[k] for k in ("m", "n", "k", *TYPES)}
        values.update(transA=fields[ta].upper(), transB=fields[tb].upper())
        if engine == "rocblas":
            values.update({k: fields.get(k) or "N/A" for k in ("alpha", "beta", "lda", "ldb", "ldc", "ldd")})
        else:
            batch = fields.get("batch_count", "1")
            require(batch and batch.isdigit() and int(batch) > 0, "invalid batch count")
            values.update(batch_count=batch, activation_type=fields.get("activation_type", "none"),
                          bias_vector=(fields.get("bias_vector") or "1") if "bias_vector" in fields else "0",
                          scaleA=fields.get("scaleA", "0"), scaleB=fields.get("scaleB", "0"))
        cases.append(Case(line_no, engine, tuple(args), values))
    require(cases, "no benchmark cases")
    return cases


def kernel(text):
    for pattern in (r"(?im)^\s*--kernel name:\s*(\S+)", r"Solution::(\S+)", r"\b(Cij\w+)"):
        names = re.findall(pattern, text)
        if names:
            return names[-1]
    return "N/A"


def positive(value):
    require(type(value) in (str, float, int), "invalid metric")
    number = float(value)
    require(math.isfinite(number) and number > 0, "expected a finite positive metric")
    return number


def measurement(text, expected=None, *, include_case=False, engine=None):
    """A single header/data pair per invocation, with explicit throughput and time units."""
    header = None
    found = []
    for line in text.splitlines():
        line = re.sub(r"^\s*\[\d+\]:", "", line.strip())
        cols = [x.strip() for x in next(csv.reader([line]))] if line else []
        labels = [x.casefold() for x in cols]
        speeds = [i for i, key in enumerate(labels) if key in ("gflops", "rocblas-gflops", "hipblaslt-gflops")]
        if speeds:
            require(len(speeds) == 1 and labels.count("us") == 1 and len(set(labels)) == len(labels),
                    "ambiguous or missing metric columns")
            require(not engine or labels[speeds[0]] in ("gflops",engine+"-gflops"), "wrong backend")
            header = (labels, speeds[0], labels.index("us"))
        elif header and len(cols) > 1:
            keys, g, u = header
            require(len(cols) == len(keys), "incomplete benchmark row")
            if expected:
                for k, v in expected.items():
                    if k.lower() not in keys or v == "N/A":
                        continue
                    got = cols[keys.index(k.lower())].casefold()
                    want = v.casefold()
                    if k in ("alpha","beta"):
                        require(math.isfinite(float(got)) and float(got)==float(want), "coefficient mismatch")
                    else:
                        require(got == want, "benchmark row does not match the requested case")
                require(all(k in keys for k in ("m", "n", "k")), "missing benchmark shape")
                for key, default in (("batch_count","1"),("bias_vector","0"),("scaleA","0"),
                                     ("scaleB","0"),("activation_type","none")):
                    if expected.get(key,default) != default:
                        require(key.lower() in keys, "missing non-default parameter: "+key)
            metrics=dict(gflops=positive(cols[g]), us=positive(cols[u]))
            if include_case:
                require(all(k in keys for k in ("m","n","k")), "missing comparison identity")
                metrics["workload"] = {k: cols[i] for i,k in enumerate(keys)
                                       if i not in (g,u) and k not in ("solution_index","solution_name","kernel")}
                metrics["source"] = keys[g]
            found.append(metrics)
    require(len(found) == 1, "expected one benchmark result")
    return found[0]


def compare(baseline, optimized):
    if "workload" in baseline or "workload" in optimized:
        require(baseline.get("workload")==optimized.get("workload")
                and baseline.get("source")==optimized.get("source"), "incompatible benchmark cases")
    b, o = ({k: positive(x.get(k)) for k in ("gflops","us")} for x in (baseline,optimized))
    return dict(gflops_pct=positive(o["gflops"]/b["gflops"]*100),
                us_pct=positive(b["us"]/o["us"]*100))
