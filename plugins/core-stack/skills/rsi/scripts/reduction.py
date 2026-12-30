"""Read-only review of skill prose. No task runner, automatic edits, or publication."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from difflib import SequenceMatcher
from itertools import combinations
import json
from pathlib import Path
import re
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rsi import digest, fingerprint, read, require, text, validate, write
from trial import inventory
from workflow import AUTO_CHECKS, code, discover

WORKSPACE = next((p for p in Path(__file__).resolve().parents
                  if (p / "plugins").is_dir() and (p / "scripts/rsi.py").is_file()), None)
ACTIONS = ("slim", "share", "knowledge", "check", "keep")
LABELS = dict(slim="精简入口", share="共享实现", knowledge="核对知识库", check="可执行检查", keep="保留")
GUARD = re.compile(
    r"授权|凭据|密钥|权限|脱敏|隐私|确认后|回滚|禁止|不得|只读|生产环境|不要动|不覆盖|擅自|凭证|令牌|删除|恢复点|口令|共享账号"
    r"|approv|authoriz|credential|password|secret|confirm|redact|permission|rollback|read.only|private"
    r"|destructive|never\b|\b(?:rm\s+-|sudo\b|chmod\b|git\s+push\b)", re.I)
KNOWLEDGE = re.compile(
    r"原理|案例|历史|背景|经验|实际观察|适用范围|排障|排查|实测|证据来源|知识库|常见问题|故障|误区|直接证据|已验证示例|性能限制|首个分歧"
    r"|[0-9]{4}-[01][0-9]-[0-3][0-9]|how it works|case study|background|lessons|troubleshooting", re.I)
RULE = re.compile(r"核对|检查|断言|验证|相同|一致|守恒|逐项|必须|不得|校验|拒绝|must|verify|check|validate|assert|严格递[增减]|strictly (?:in|de)creasing", re.I)
OBJECT = re.compile(
    r"数量|行数|总数|列名|字段|列数|形状|非空|文件|重复|范围|摘要|修订|字节|退出码|语法|误差|长度|格式|路径|唯一"
    r"|schema|hash|checksum|sha256|count|unique|shape|dtype|exit code|syntax|file|version|range|format|bash -n"
    r"|序号|单调|递增|递减|sequence|ordering", re.I)
FENCE = re.compile(r"^[ \t]*([~]{3,}|\x60{3,})\s*([^\s]*)")
EXECUTABLE = {"bash", "sh", "zsh", "shell", "python", "py", "javascript", "js", "powershell", "ps1", "sql"}
HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.+)")


def catalogue(root):
    """Check the discovery boundary before opening package metadata."""
    def safe(p):
        return not p.is_symlink() and p.resolve() == p and not getattr(p, "is_junction", lambda: False)()
    plugins = root / "plugins"
    require(safe(plugins) and plugins.is_dir(), "expected plain plugins directory")
    for plugin in plugins.iterdir():
        require(safe(plugin), "linked plugin")
        if not plugin.is_dir():
            continue
        meta, base = plugin / "plugin.json", plugin / "skills"
        require(safe(meta) and safe(base), "linked metadata or skills directory")
        if not meta.exists():
            continue
        require(meta.is_file() and base.is_dir(), "incomplete plugin")
        for folder in base.iterdir():
            require(safe(folder), "linked skill")
    result = discover(root)
    require(result, "no skills")
    return result


def usage(ledger, skills):
    """Use finished invocations only. No task identifiers, timestamps or free text in reports."""
    require(ledger.is_file() and not ledger.is_symlink(), "expected local RSI ledger")
    counts = {s: Counter() for s in skills}
    with closing(sqlite3.connect(ledger.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        for skill, receipt in db.execute("SELECT skill,receipt FROM tasks WHERE completion IS NOT NULL"):
            if skill not in counts:
                continue
            data = json.loads(receipt)
            if data.get("check") in AUTO_CHECKS:
                counts[skill]["finished"] += 1
                if data.get("revision") == skills[skill]["revision"]:
                    counts[skill]["matching_revision"] += 1
    for name, row in skills.items():
        row["usage"] = {field: counts[name][field] for field in ("finished", "matching_revision")}


def parse(raw, entry):
    """Return byte-preserving lines, fence spans, section starts and prose-only line numbers."""
    lines = raw.splitlines(keepends=True)
    decoded = [b.decode("utf-8").rstrip("\r\n") for b in lines]
    if decoded:
        decoded[0] = decoded[0].removeprefix("\ufeff")
    meta = bool(decoded and decoded[0].strip() == "---")
    header_end = 0
    spans, sections, prose = [], [], []
    fence = None
    for no, line in enumerate(decoded, 1):
        if meta:
            header_end = no
            if no > 1 and line.strip() in ("---", "..."):
                meta = False
            continue
        if fence:
            if re.fullmatch(re.escape(fence[0]) + "{" + str(len(fence)) + ",}", line.strip()):
                spans.append((start, no, language))
                fence = None
            continue
        match = FENCE.match(line)
        if match:
            fence, language, start = match[1], match[2].casefold(), no
        elif HEADING.match(line):
            sections.append(no)
        elif line.strip():
            prose.append(no)
    require(not entry or lines, "missing entry content")
    issue = ("unclosed_fence" if fence else "unclosed_frontmatter" if meta else
             "empty_entry" if entry and not (prose or sections or spans) else None)
    return lines, decoded, spans, sections, prose, issue, header_end


def scan(root, ledger=None):
    catalog = catalogue(root)
    skills, files, bodies, sizes, hints = {}, {}, {}, {}, []
    for name, meta in catalog.items():
        directory = meta["path"]
        manifest = inventory(directory)
        require("SKILL.md" in manifest, "missing SKILL.md in " + name)
        skills[name] = dict(plugin=meta["plugin"], default=meta["default"], revision=fingerprint(manifest),
                            entry_bytes=0, reference_bytes=0, entry_code_bytes=0, markdown=0,
                            usage=None, scripts=sum(Path(f).suffix.lower() in {".py", ".sh", ".ps1", ".js", ".mjs"}
                                                    and not Path(f).name.startswith("test_") for f in manifest))
        for path, sha in sorted(manifest.items()):
            if not path.lower().endswith(".md"):
                continue
            key = name + "/" + path
            raw = (directory / path).read_bytes()
            require(digest(raw) == sha, "file changed during scan")
            try:
                lines, body, blocks, sections, prose, issue, header_end = parse(raw, path == "SKILL.md")
            except ValueError as exc:
                raise ValueError(f"{key}: {exc}") from exc
            sizes[key] = list(map(len, lines))
            entry = path == "SKILL.md"
            guards = [i for i, line in enumerate(body, 1) if GUARD.search(line)]
            fenced = sum(sum(sizes[key][a-1:b]) for a, b, _ in blocks)
            files[key] = dict(sha256=sha, bytes=len(raw), lines=len(lines), entry=entry,
                              guard_lines=guards, fenced_bytes=fenced, issue=issue)
            skill = skills[name]
            skill["markdown"] += 1
            skill["entry_bytes" if entry else "reference_bytes"] += len(raw)
            if entry:
                skill["entry_code_bytes"] = fenced
            if issue:
                hints.append(("keep", issue, [(key, 1, len(lines))]))
                continue
            # Unique separators preserve source positions without joining across a protected clause.
            excluded = set(range(1, header_end+1)) | set(guards) | set(sections)
            bodies[key] = [(key, i) if i in excluded or FENCE.match(line) else line
                           for i, line in enumerate(body, 1)]
            if entry and len(raw) >= 8192:
                hints.append(("slim", "large_entry", [(key, 1, len(lines))]))
            for first, last, language in blocks:
                if language in EXECUTABLE and sum(sizes[key][first-1:last]) >= 512:
                    hints.append(("check", "inline_program", [(key, first, last)]))
            for first, last in zip(sections, sections[1:] + [len(body)+1]):
                if entry and body[first-1].lstrip().startswith("# "):
                    continue
                if KNOWLEDGE.search(body[first-1]) and sum(sizes[key][first-1:last-1]) >= 192:
                    hints.append(("knowledge", "topic_heading", [(key, first, last-1)]))
            for i in prose:
                line = body[i-1]
                if RULE.search(line) and OBJECT.search(line) and i not in guards:
                    hints.append(("check", "measurable_rule", [(key, i, i)]))

    possible = defaultdict(set)
    for key, body in bodies.items():
        for line in body:
            if isinstance(line, str) and line.strip():
                possible[line].add(key)
    pairs = {pair for names in possible.values() for pair in combinations(sorted(names), 2)}
    for left, right in sorted(pairs):
        # Exact adjacent lines only. Blanks, boilerplate and weak thematic overlap are not savings.
        for a, b, n in SequenceMatcher(None, bodies[left], bodies[right]).get_matching_blocks():
            while n and not bodies[left][a].strip():
                a, b, n = a+1, b+1, n-1
            while n and not bodies[left][a+n-1].strip():
                n -= 1
            run = [s.strip() for s in bodies[left][a:a+n] if s.strip() and not re.fullmatch(r"[ |:-]+", s)]
            if len(run) < 2 or len("".join(run).encode()) < 96:
                continue
            same = left.split("/")[0] == right.split("/")[0]
            hints.append(("slim" if same else "share", "repeated_lines",
                          [(left, a+1, a+n), (right, b+1, b+n)]))
    if ledger is not None:
        usage(ledger, skills)
    snapshot = fingerprint({n: [s["plugin"], s["default"], s["revision"]] for n, s in skills.items()})
    result = dict(schema="rsi-reduction/1", mode="review_only", snapshot=snapshot, skills=skills, files=files,
                  totals={field: sum(s[field] for s in skills.values())
                          for field in ("entry_bytes", "reference_bytes", "entry_code_bytes", "markdown")})
    result["hints"] = [dict(id=fingerprint([kind, reason, refs])[:16], action=kind, reason=reason,
                            evidence=locations(result, sizes, refs)) for kind, reason, refs in hints]
    priority = ("inline_program", "repeated_lines", "large_entry", "topic_heading", "measurable_rule")
    result["hints"].sort(key=lambda h: (priority.index(h["reason"]) if h["reason"] in priority else -1,
                                      -h["evidence"][0]["bytes"], h["id"]))
    return result, sizes


def locations(report, sizes, refs):
    require(isinstance(refs, list) and refs, "expected evidence spans")
    result = []
    for ref in refs:
        require(isinstance(ref, (tuple, list)) and len(ref) == 3, "use [skill/file, first, last]")
        key, a, b = ref
        require(isinstance(key, str) and key in sizes and type(a) is int and type(b) is int
                and 1 <= a <= b <= len(sizes[key]), "unknown document or invalid line range")
        result.append(dict(file=key, first=a, last=b, bytes=sum(sizes[key][a-1:b]),
                           guard_lines=[n for n in report["files"][key]["guard_lines"] if a <= n <= b]))
    return result


def assess(report, sizes, plan):
    require(plan.get("schema") == "rsi-reduction-plan/1" and plan.get("snapshot") == report["snapshot"],
            "plan does not match this source snapshot")
    require(isinstance(plan.get("items"), list) and plan["items"], "expected review items")
    seen, items = set(), []
    for item in plan["items"]:
        require(isinstance(item, dict) and set(item) == {"id", "action", "spans", "proposal", "keep", "test"},
                "expected id, action, spans, proposal, keep and test")
        uid = code(item["id"])
        require(uid not in seen and item["action"] in ACTIONS, "duplicate id or invalid action")
        seen.add(uid)
        require(all(text(item[k]) and len(item[k].splitlines()) == 1 for k in ("proposal", "keep", "test")),
                "provide a single-line proposal, protection and acceptance test")
        evidence = locations(report, sizes, item["spans"])
        require(item["action"] == "keep" or not any(report["files"][r["file"]]["issue"] for r in evidence),
                "review ambiguous Markdown before proposing a reduction")
        owners = sorted({r["file"].split("/")[0] for r in evidence})
        require(len(owners) >= 2 if item["action"] == "share" else len(owners) == 1,
                "sharing needs distinct skills, other decisions have one owner")
        covered = defaultdict(set)
        for r in evidence:
            covered[r["file"]].update(range(r["first"]-1, r["last"]))
        total = sum(sizes[key][i] for key, indices in covered.items() for i in indices)
        items.append(dict(**item, evidence=evidence, owners=owners, covered_bytes=total,
                          status="keep" if item["action"] == "keep" else "needs_evidence"))
    report["review"] = items


def handoff(report, owner):
    require(owner in report["skills"] and "review" in report, "choose a reviewed producer")
    rows = []
    for item in report["review"]:
        if owner not in item["owners"] or item["action"] == "keep":
            continue
        rows.append(dict(id=item["id"], subject=item["proposal"], check="reduce-" + item["action"],
                         scope=dict(revision=report["skills"][owner]["revision"]),
                         evidence=[dict(**r, sha256=report["files"][r["file"]]["sha256"])
                                   for r in item["evidence"]] + [dict(keep=item["keep"], test=item["test"])]))
    require(rows, "no proposals for this producer")
    findings = dict(skill=owner, schema="skill-findings/0.1", complete=True, findings=rows,
                    inputs=dict(snapshot=report["snapshot"]), stats=dict(issues=len(rows)))
    validate(findings)
    return findings


def render(report):
    totals = report["totals"]
    lines = ["# RSI 做减法 · 只读审计", "", "所有命中均待复核。没有修改技能、执行示例或发布资料。",
             "入口与按需文档按源文件字节计量。多个范围可能重叠，不能相加作为节省量。",
             f"共 {len(report['skills'])} 个技能，{totals['markdown']} 份 Markdown，"
             f"入口 {totals['entry_bytes']} B，其他文档 {totals['reference_bytes']} B。",
             "", "| 技能 | 默认 | 入口 B | 其中代码围栏 B | 其他文档 B | 记录数 / 同版本 |",
             "|---|---|---:|---:|---:|---:|"]
    for name, s in sorted(report["skills"].items(), key=lambda kv: -kv[1]["entry_bytes"]):
        u = s["usage"]
        uses = "—" if u is None else f"{u['finished']} / {u['matching_revision']}"
        lines.append(f"| {name} | {'是' if s['default'] else '否'} | {s['entry_bytes']} | "
                     f"{s['entry_code_bytes']} | {s['reference_bytes']} | {uses} |")
    lines.extend(["", "记录只含指定账本已结束的自动调用，零记录不足以判断是否有用。",
                  "", "## 保护线索", "", "重复检测跳过元数据、标题、围栏分隔符与命中保护词的行。未命中仍需人工确认。", ""])
    for name, meta in report["files"].items():
        if meta["guard_lines"]:
            lines.append(f"- {name} · L" + ", L".join(map(str, meta["guard_lines"])))
    reasons = {"measurable_rule": "含核对动作和可测对象", "inline_program": "内嵌长代码候选",
               "large_entry": "大入口，先查按需加载", "topic_heading": "主题资料候选",
               "repeated_lines": "跨文件相同行", "unclosed_fence": "代码围栏有歧义，暂停建议",
               "unclosed_frontmatter": "元数据未闭合", "empty_entry": "入口缺正文"}
    for key, heading in (("review", "人工复核建议"), ("hints", "自动线索")):
        if key not in report:
            continue
        lines.extend(["", "## " + heading, ""])
        for row in report[key]:
            where = " ↔ ".join(f"{x['file']} L{x['first']}–{x['last']}" for x in row["evidence"])
            flag = " · 涉及保护词" if any(x["guard_lines"] for x in row["evidence"]) else ""
            label = reasons[row["reason"]] if key == "hints" else row["proposal"]
            lines.append(f"- {LABELS[row['action']]} · {label} · {where}{flag}")
            if key == "review":
                lines.extend(["  - 保护 " + row["keep"], "  - 验收 " + row["test"]])
    if "ablation" in report:
        lines += ["", "## 消融结果核对", "",
                  "只关联给定实验。声明的节选要核实范围，未匹配的版本不转用结果。", ""]
        for row in report["ablation"]["rows"]:
            lines.append(f"- {row['skill']} · {row['task']} · {row['binding']} · "
                         f"输入减少 {row['input_pct']:.2f}% · {row['observed']} · {row['action']}")
    return "\n".join(lines) + "\n"


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo", type=Path, default=WORKSPACE, required=WORKSPACE is None)
    p.add_argument("--out", type=Path, required=True, help="new private directory outside the repository")
    p.add_argument("--ledger", type=Path, help="optional read-only RSI ledger.sqlite3")
    p.add_argument("--plan", type=Path, help="source-bound review annotations, never edits")
    p.add_argument("--handoff", metavar="SKILL", help="export one reviewed producer for RSI review")
    p.add_argument("--study", type=Path, help="completed, private ablation directory")
    p.add_argument("--pin", help="previously recorded study fingerprint")
    p.add_argument("--spec", type=Path, help="original private experiment, for declared entry hashes")
    a = p.parse_args(argv)
    try:
        root, dest = a.repo.expanduser().resolve(), a.out.expanduser().resolve()
        require(not dest.is_relative_to(root) and (WORKSPACE is None or not dest.is_relative_to(WORKSPACE)),
                "keep reports outside the repository")
        require(not dest.exists(), "choose a new output directory")
        result, sizes = scan(root, a.ledger.expanduser() if a.ledger else None)
        require(bool(a.study)==bool(a.pin) and (not a.spec or a.study), "select both study and pin")
        if a.study:
            import ablation
            result["ablation"] = ablation.for_audit(result, a.study, a.pin,
                                                     ablation.load(a.spec) if a.spec else None)
        if a.plan:
            assess(result, sizes, read(a.plan))
        packet = handoff(result, a.handoff) if a.handoff else None
        dest.mkdir(mode=0o700, parents=True)
        write(dest / "audit.json", result)
        write(dest / "audit.md", render(result))
        if not a.plan:
            write(dest / "plan-template.json", dict(
                schema="rsi-reduction-plan/1", snapshot=result["snapshot"], items=[],
                actions=list(ACTIONS), item_format=dict(
                    id="short-id", action="keep", spans=[["skill/SKILL.md", 1, 2]],
                    proposal="建议及理由", keep="保留条件", test="验收和负例")))
        if packet:
            write(dest / "findings.json", packet)
        print(json.dumps(dict(mode=result["mode"], skills=len(result["skills"]), **result["totals"],
                              hints=Counter(x["reason"] for x in result["hints"]),
                              reviewed=len(result.get("review", [])))))
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
        p.error(str(exc))


if __name__ == "__main__":
    main()
