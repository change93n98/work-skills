#!/usr/bin/env python3
"""Build and activate one content-identified work-skills tree. Default to a dry run."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ".work-skills.json"
LOCAL = "scripts/catalog_retry.py"
BEGIN = "<!-- work-skills-release:begin -->"
END = "<!-- work-skills-release:end -->"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def linked(p):
    if p.is_symlink():
        return True
    return bool(p.exists() and getattr(p.lstat(), "st_file_attributes", 0) & 1024)


def exists(p):
    return p.exists() or p.is_symlink()


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def write(path, value):
    with path.open("x", encoding="utf8", newline="\n") as out:
        out.write(json.dumps(value, sort_keys=True, ensure_ascii=False, indent=2) + "\n")


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def address(root, name):
    require(isinstance(name,str) and name and "\\" not in name and ":" not in name and
            not any(x in ("", ".", "..") for x in name.split("/")) and not PurePosixPath(name).is_absolute(),
            "bad package path")
    dest = root/name
    require(dest.resolve() == dest and not linked(dest), "linked package path")
    return dest


def describe(root, names, *, staged=None):
    hashes = {}
    for name in sorted(names):
        require(name == "VERSION" or name.startswith(("scripts/", "plugins/")), "non-runtime input")
        require(name != LOCAL, "machine-local adapters cannot be packaged")
        p = address(root, name)
        require(p.is_file(), "missing package member " + name)
        if staged is None:
            hashes[name] = sha(p)
        else:
            raw=p.read_bytes()
            require(staged[name] in (raw,raw.replace(b"\r\n",b"\n")), "working copy differs: "+name)
            hashes[name]=hashlib.sha256(staged[name]).hexdigest()
    require(len({name.casefold() for name in hashes}) == len(hashes), "case-colliding package paths")
    require({"scripts/rsi_auto.py","scripts/workskills.py","scripts/rsi.py","VERSION"} <= hashes.keys(),
            "incomplete package")
    version = (root/'VERSION').read_text(encoding='ascii').strip()
    require(re.fullmatch(r"\d+\.\d+\.\d+",version), "invalid version")
    plugins, skills = {}, {}
    for name in hashes:
        match = re.fullmatch(r"plugins/([\w.-]+)/plugin.json",name)
        if match:
            meta = load(root/name)
            require(meta["name"] == match[1], "plugin name mismatch")
            plugins[match[1]] = not bool(meta.get("disabled",False))
    for name in hashes:
        match = re.fullmatch(r"plugins/([\w.-]+)/skills/([\w.-]+)/SKILL.md", name)
        if match:
            plugin, skill = match.groups()
            require(skill not in skills and plugin in plugins, "ambiguous or unmanaged skill")
            skills[skill] = plugin
    require(skills and set(skills.values()) == set(plugins), "empty or incomplete skill catalog")
    identity = hashlib.sha256(json.dumps(hashes, sort_keys=True, separators=(",",":")).encode()).hexdigest()
    return dict(schema="work-skills-release/1", version=version, build=identity,
                plugins=plugins, skills=skills, files=hashes)


def package(source):
    # Only the selected Git index is a source. Untracked experiments must not leak into a release.
    def git(*args):
        return subprocess.check_output(["git","-C",str(source),*args])
    names = {}
    for record in git("ls-files","--stage","-z","--","VERSION","scripts","plugins").split(b"\0"):
        if not record:
            continue
        fields,path=record.split(b"\t",1)
        mode,oid,stage=fields.split()
        require(mode in (b"100644",b"100755") and stage==b"0", "unmerged or linked source")
        names[path.decode("utf8")]=oid
    require(not git("diff","--name-only","--","VERSION","scripts","plugins"),
            "unstaged runtime edits; review and stage them before building")
    from io import BytesIO
    response=BytesIO(subprocess.check_output(["git","-C",str(source),"cat-file","--batch"],
                                             input=b"".join(v+b"\n" for v in names.values())))
    staged={}
    for name,expected in names.items():
        oid,kind,size=response.readline().split()
        require(oid==expected and kind==b"blob","unexpected Git object")
        staged[name]=response.read(int(size))
        require(response.read(1)==b"\n","truncated Git object")
    return describe(source,names,staged=staged)


def verify(root):
    require(not linked(root) and not linked(root/MANIFEST), "expected a plain release tree")
    doc = load(root/MANIFEST)
    require(doc == describe(root, doc["files"]), "release digest mismatch")
    for path in root.rglob("*"):
        require(not linked(path), "linked release object")
        if path.is_dir():
            continue
        name = path.relative_to(root).as_posix()
        if "__pycache__" in path.parts and path.suffix == ".pyc":
            continue
        require(name in doc["files"] or name in (MANIFEST,LOCAL), "unmanaged runtime file: "+name)
    return doc


def materialize(src, target, doc):
    require(not exists(target) and not target.is_relative_to(src), "choose a new destination outside source")
    target.mkdir(parents=True,mode=0o700)
    for name in doc["files"]:
        origin = address(src,name)
        out = target/name
        out.parent.mkdir(parents=True, exist_ok=True)
        raw=origin.read_bytes()
        if hashlib.sha256(raw).hexdigest()!=doc["files"][name]:
            raw=raw.replace(b"\r\n",b"\n")
        require(hashlib.sha256(raw).hexdigest()==doc["files"][name],"changed during packaging: "+name)
        out.write_bytes(raw)
        if os.name != "nt" and out.suffix == ".sh":
            out.chmod(0o700)
    write(target/MANIFEST, doc)
    verify(target)


def link(path, target):
    if os.name == "nt":
        script = ("$ErrorActionPreference='Stop'; New-Item -ItemType Junction "
                  "-Path $env:WS_LINK_PATH -Target $env:WS_LINK_TARGET | Out-Null")
        subprocess.run(["powershell.exe","-NoLogo","-NoProfile","-NonInteractive","-Command",script],
                       env={**os.environ, "WS_LINK_PATH":str(path),"WS_LINK_TARGET":str(target)},
                       check=True, creationflags=subprocess.CREATE_NO_WINDOW)
    else:
        path.symlink_to(target, target_is_directory=True)
    require(path.is_dir() and path.samefile(target), "link validation failed")


def bindings(doc, clients, all_skills):
    if "codex" in clients:
        for name, kit in doc["skills"].items():
            if doc["plugins"][kit] or all_skills:
                yield ".codex/skills/"+name, f"plugins/{kit}/skills/{name}"
    if "agy" in clients:
        for kit in doc["plugins"]:
            yield ".gemini/config/plugins/"+kit, "plugins/"+kit


def managed_rules(old):
    py = "python" if os.name == "nt" else "python3"
    tool = py+' -I -B "$HOME/.codex/rsi-auto/scripts/rsi_auto.py"'
    block = "\n".join([BEGIN, "## work-skills 统一发行包",
        "沿用个人 work-skills 自动 RSI 规则，范围包含 ~/.codex/rsi-auto/plugins/*/skills/ 的发行包及其安装链接。与源码规则共用一次登记，已有编号不得重复。仅浏览、编辑、隔离测试、记账本身及其他来源同名技能不触发。用户要求跳过时遵从。",
        "- 开始前执行 "+tool+' start "实际的 SKILL.md 完整路径"。同批可传多个路径，保存每个 auto 编号，每次使用只登记一次。',
        "- 结束前执行 "+tool+" finish passed auto-编号。实际失败或阻塞改用 failed 或 blocked。可附 --retries N、--corrections N。未知值省略。",
        "- 有本次明确授权的可验证产物时，用 --artifact 文件。独立样本用 --sample 文件。结构化问题用 --findings 文件，并按知识复盘流程交给 collect。无报告但有明确异常时可传 --issue 短分类码。证据只绑定单个所属任务。没有实证时仅留回执。",
        "- 收尾自动记录用时和状态。实际复用已在线核实的旧知识时，在同一生产者的 finish 上附 --used 条目ID、--sample 原始输入和 --artifact 验证产物。存在独立对照时附 --effect 验收文件，参见 learn/references/effects.md。回放与样例分别用 --mode replay 或 fixture。仅命中、未复用或无证据时不声明收益。",
        "- 不传对话、命令、凭据、业务正文，不自动发布或推送。收到 review 时检查复核项。记录失败不阻塞原任务。", END])
    if BEGIN not in old and END not in old:
        return old + ("\n" if old else "") + block + "\n"
    require(old.count(BEGIN) == old.count(END) == 1 and old.index(BEGIN)<old.index(END),
            "ambiguous managed rule markers")
    return old[:old.index(BEGIN)] + block + old[old.index(END)+len(END):]


def location(home, rel):
    allowed = (".codex/AGENTS.md",".codex/rsi-auto")
    require(rel in allowed or re.fullmatch(
        r"(?:\.codex/skills|\.gemini/config/plugins(?:/migrated-settings/skills)?)/[a-zA-Z0-9][\w.-]*", rel),
            "outside managed target set")
    path = home/rel
    require(path.parent.resolve()==path.parent and path.parent.is_relative_to(home), "linked parent of target")
    return path


def plan(home, doc, clients, all_skills, origins, adopt):
    active = location(home, ".codex/rsi-auto")
    todo = []
    if exists(active):
        require(active.is_dir() and not linked(active), "unmanaged runtime")
        if (active/MANIFEST).exists():
            current = verify(active)
            require(set(current["skills"]) <= set(doc["skills"]), "would remove installed skills")
            if current["build"] != doc["build"]:
                todo.append((".codex/rsi-auto","runtime"))
        else:
            require(adopt and (active/"scripts/rsi_auto.py").is_file() and (active/"scripts/knowledge.py").is_file(),
                    "inspect previous runtime before --adopt")
            todo.append((".codex/rsi-auto","runtime"))
    else:
        todo.append((".codex/rsi-auto","runtime"))
    if "agy" in clients:
        for name in doc["skills"]:
            rel = ".gemini/config/plugins/migrated-settings/skills/" + name
            p = location(home, rel)
            if exists(p):
                require(adopt and p.is_dir() and not linked(p) and (p/"SKILL.md").is_file(),
                        "inspect legacy AGY copy before --adopt: " + name)
                todo.append((rel,"preserve"))
    for rel, suffix in bindings(doc,clients,all_skills):
        dest = location(home, rel)
        if exists(dest):
            require(linked(dest), "refusing to replace unowned directory: " + rel)
            if dest.resolve() == active/suffix:
                continue
            require(adopt and any(dest.resolve() == root/suffix for root in origins),
                    "unmanaged link target: "+rel)
        todo.append((rel,suffix))
    if "codex" in clients:
        rules = location(home, ".codex/AGENTS.md")
        require(not linked(rules), "unmanaged AGENTS.md link")
        old = rules.read_bytes().decode("utf8") if rules.exists() else ""
        if old != managed_rules(old):
            todo.append((".codex/AGENTS.md","rules"))
    return todo


def check(home, clients, all_skills):
    root = location(home, ".codex/rsi-auto")
    doc = verify(root)
    counts = {"codex":0, "agy":0}
    for rel, suffix in bindings(doc, clients, all_skills):
        p = location(home,rel)
        require(linked(p) and p.resolve() == root/suffix and p.is_dir(), "link mismatch: "+rel)
        counts["codex" if rel.startswith(".codex/") else "agy"] += 1
    if "agy" in clients:
        for name in doc["skills"]:
            require(not exists(location(home,".gemini/config/plugins/migrated-settings/skills/"+name)),
                    "duplicate migrated skill: "+name)
    if "codex" in clients:
        rules_path=location(home, ".codex/AGENTS.md")
        require(not linked(rules_path),"unmanaged rules link")
        rules = rules_path.read_bytes().decode("utf8")
        require(BEGIN in rules and managed_rules(rules)==rules, "managed rule mismatch")
    return dict(version=doc["version"],build=doc["build"],files=len(doc["files"]),
                skills=len(doc["skills"]),links=counts,local_adapter=(root/LOCAL).is_file())


def archive_dir(home):
    root = home/".codex/work-skills/backups"
    require(root.resolve()==root, "linked backup path")
    return root


def active_id(home, new=None):
    path=archive_dir(home).parent/"active.json"
    require(not linked(path), "linked active transaction")
    if new is not None:
        pending=path.with_name(uuid.uuid4().hex+".tmp")
        write(pending,{"id":new})
        pending.replace(path)
    return load(path)["id"] if path.exists() else ""


@contextmanager
def exclusive(home):
    parent=archive_dir(home).parent
    parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    path=parent/"activation.lock"
    require(not linked(path), "linked activation lock")
    with path.open("a+b") as lock:
        if os.name=="nt":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def restore(home, backup, entries, *, interrupted=False):
    """Move replaced entries aside; restore the original links and files, including legacy copies."""
    tx=load(backup/"plan.json")
    if not (backup/"restoring.json").exists():
        write(backup/"restoring.json",dict(started=True))
    for item in reversed(entries):
        dest = location(home,item["path"])
        previous = backup/"previous"/item["path"]
        saved = backup/"replaced"/item["path"]
        if item["had"] and not exists(previous):
            continue
        if exists(dest) and not exists(saved):
            require(item["kind"] != "preserve", "legacy location was reused")
            saved.parent.mkdir(parents=True,exist_ok=True)
            dest.rename(saved)
        if exists(previous):
            require(not exists(dest), "destination changed during recovery")
            previous.rename(dest)
    if not (backup/"restored.json").exists():
        write(backup/"restored.json",dict(interrupted=interrupted))
    active_id(home,tx["parent"])


def rollback(home, ident, apply):
    require(re.fullmatch(r"[0-9]{14}-[a-f0-9]{12}",ident), "invalid backup identifier")
    folder=archive_dir(home)/ident
    require(folder.resolve()==folder and active_id(home)==ident, "only the latest active transaction can be restored")
    tx=load(folder/"plan.json")
    active=location(home, ".codex/rsi-auto")
    done=(folder/"complete.json").exists()
    restoring=(folder/"restoring.json").exists()
    if done and not restoring:
        require(verify(active)["build"]==tx["build"], "active release changed")
    for item in tx["changes"]:
        path=location(home,item["path"])
        previous=folder/"previous"/item["path"]
        require(previous.parent.resolve()==previous.parent, "linked backup directory")
        saved=folder/"replaced"/item["path"]
        require(saved.parent.resolve()==saved.parent, "linked recovery directory")
        if (not done or restoring) and item["had"] and not exists(previous):
            continue
        if restoring and exists(saved):
            require(not exists(path),"entry changed during recovery")
            continue
        require(not item["had"] or exists(previous), "backup incomplete")
        if not exists(path):
            require(item["kind"]=="preserve" or not done, "active entry missing")
        elif item["kind"]=="rules":
            require(not linked(path) and sha(path)==tx["rules_sha"], "personal rules changed")
        elif item["kind"]=="runtime":
            require(verify(path)["build"]==tx["build"], "runtime mismatch")
        else:
            require(item["kind"]!="preserve" and linked(path) and path.resolve()==active/item["kind"],
                    "installation changed since activation")
    if apply:
        restore(home,folder,tx["changes"])
    return dict(backup=ident, restored=apply, changes=len(tx["changes"]))


def install(src, doc, home, clients, all_skills, origins, adopt, apply):
    parent=active_id(home)
    if parent:
        require(re.fullmatch(r"[0-9]{14}-[a-f0-9]{12}",parent),"invalid active transaction")
        prior=archive_dir(home)/parent
        require((prior/"complete.json").is_file() and not (prior/"restoring.json").exists(),
                "finish previous recovery first: "+parent)
    todo=plan(home,doc,clients,all_skills,origins,adopt)
    result=dict(version=doc["version"],build=doc["build"],skills=len(doc["skills"]),
                actions=len(todo), legacy_copies=sum(k=="preserve" for _,k in todo), dry_run=not apply)
    if not apply or not todo:
        if not todo:
            result["verified"]=check(home,clients,all_skills)
        return result
    active=location(home,".codex/rsi-auto")
    ident=datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")+"-"+uuid.uuid4().hex[:12]
    folder=archive_dir(home)/ident
    folder.mkdir(mode=0o700,parents=True)
    candidate=folder/"next"
    if any(k=="runtime" for _,k in todo):
        materialize(src,candidate,doc)
        if (active/LOCAL).exists():
            # A private, locally maintained legacy hook stays local and outside the manifest.
            require(not linked(active/LOCAL) and (active/LOCAL).resolve()==active/LOCAL,
                    "linked private extension")
            shutil.copy2(active/LOCAL,candidate/LOCAL)
    rule_path=location(home,".codex/AGENTS.md")
    new_rules=folder/"rules"
    if any(k=="rules" for _,k in todo):
        old=rule_path.read_bytes().decode("utf8") if rule_path.exists() else ""
        new_rules.write_bytes(managed_rules(old).encode('utf8'))
        new_rules.chmod(0o600)
    entries=[dict(path=r,kind=k,had=exists(location(home,r))) for r,k in todo]
    write(folder/"plan.json",dict(build=doc["build"],changes=entries,parent=parent,
                                 rules_sha=sha(new_rules) if new_rules.exists() else None))
    active_id(home,ident)
    applied=[]
    try:
        for item in entries:
            rel,kind=item["path"],item["kind"]
            dst=location(home,rel)
            dst.parent.mkdir(exist_ok=True,parents=True)
            require(exists(dst)==item["had"], "installation changed during activation")
            if item["had"]:
                prior=folder/"previous"/rel
                prior.parent.mkdir(parents=True,exist_ok=True)
                dst.rename(prior)
            applied.append(item)
            if kind=="runtime":
                candidate.rename(active)
            elif kind=="rules":
                new_rules.rename(dst)
            elif kind!="preserve":
                link(dst,active/kind)
        result["verified"]=check(home,clients,all_skills)
        write(folder/"complete.json",result["verified"])
    except BaseException:
        restore(home,folder,applied,interrupted=True)
        raise
    return dict(result,backup=ident)


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--home",type=Path,default=Path.home())
    commands=cli.add_subparsers(dest="command",required=True)
    make=commands.add_parser("build")
    make.add_argument("--out",required=True,type=Path)
    audit=commands.add_parser("check")
    sync=commands.add_parser("install")
    sync.add_argument("--bundle",type=Path)
    sync.add_argument("--previous-source",type=Path,action="append",default=[])
    sync.add_argument("--adopt",action="store_true",help="back up and replace known old links and migrated copies")
    undo=commands.add_parser("rollback")
    undo.add_argument("backup")
    for sub in (sync,undo):
        sub.add_argument("--apply",action="store_true")
    for sub in (sync,audit):
        sub.add_argument("--target",choices=("codex","agy","both"),default="both")
        sub.add_argument("--all",action="store_true",help="also link optional kits in Codex")
    args=cli.parse_args()
    try:
        home=args.home.expanduser().resolve()
        if args.command=="build":
            doc=package(ROOT)
            materialize(ROOT,args.out.expanduser().resolve(),doc)
            result={k:doc[k] for k in ("version","build")}
        elif args.command=="rollback":
            if args.apply:
                with exclusive(home):
                    result=rollback(home,args.backup,True)
            else:
                result=rollback(home,args.backup,False)
        else:
            clients=("codex","agy") if args.target=="both" else (args.target,)
            if args.command=="check":
                result=check(home,clients,args.all)
            else:
                source=args.bundle.expanduser().resolve() if args.bundle else ROOT
                doc=verify(source) if (source/MANIFEST).exists() else package(source)
                origins=[p.expanduser().resolve() for p in args.previous_source]+[ROOT]
                if args.apply:
                    with exclusive(home):
                        result=install(source,doc,home,clients,args.all,origins,args.adopt,True)
                else:
                    result=install(source,doc,home,clients,args.all,origins,args.adopt,False)
        print(json.dumps(result,ensure_ascii=True))
    except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as exc:
        cli.error(str(exc))


if __name__=="__main__":
    main()
