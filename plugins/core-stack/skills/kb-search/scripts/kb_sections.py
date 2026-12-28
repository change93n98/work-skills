"""Tie-breaking for an exact heading shared by several multi-section documents."""
from collections import Counter
import json
import re
from xml.etree import ElementTree as ET

if __name__=="__main__":
    from pathlib import Path
    import sys
    sys.path.insert(0,str(Path(__file__).resolve().parent))

import kb_catalog as cat

SEPARATOR = re.compile(r"\s*[›»→]\s*|\s+[>/]\s+")


def keys(text):
    words = cat.context_terms(text)
    # Make names such as Library2.4 searchable as "Library 2.4" as well.
    split = re.sub(r"(?<=[a-z])(?=\d)", " ", cat.normalize(text))
    return {cat.digest(word).hex() for word in words | cat.context_terms(split)}


def path_parts(text):
    for part in re.split(r"\s+[·|]\s+",text[:512]):
        pieces = [s.strip() for s in SEPARATOR.split(part) if s.strip()]
        if len(pieces)>1:
            return pieces
    return []


def annotate(hit, text, q, prefer):
    """Pair the excerpt and path from one returned section. Never infer text from a hint."""
    query = cat.normalize(q)
    wanted = keys(prefer)
    options = []
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for i,line in enumerate(lines[:-1]):
        heading = line.lstrip("# ").strip("*")
        title = cat.normalize(heading)
        if title != query and cat.NUMBER.sub("",title)!=query:
            continue
        parts = path_parts(lines[i+1])
        if not parts:
            continue
        path = " › ".join(parts)
        if any(x in path for x in ("<",">","http://","https://")):
            continue
        following = lines[i+2] if i+2 < len(lines) else ""
        excerpt = heading
        if (query in cat.normalize(following) and cat.normalize(following)!=query
                and not following.startswith(("#","<","["))):
            excerpt = following
        options.append((len(wanted & keys(path)),path,heading,excerpt))
    if not options:
        return
    best = max(score for score, *_ in options)
    winners = [item for item in options if item[0]==best]
    hit["section_count"] = len({item[1] for item in options})
    if len({item[1] for item in winners})==1:
        _,path,heading,excerpt = winners[0]
        hit["section_path"] = path[:240]
        hit["excerpt"] = excerpt[:230]
    else:
        # Several editions match. Do not quote an arbitrary edition as the answer.
        hit["excerpt"] = winners[0][2][:230]
        hit["section_ambiguous"] = True


def profiles(xml):
    """Keep only digests and counts. A path can describe one section, never its neighbors."""
    if not isinstance(xml, str) or re.search(r"<!DOCTYPE|<!ENTITY", xml, re.I):
        raise ValueError("plain XML required")
    root = ET.fromstring("<r>"+xml+"</r>")
    levels = Counter(block.tag for block in root)
    size = sum(len(v) for v in root.itertext())
    rows = {}
    ancestors = {}
    for i, block in enumerate(root):
        if not re.fullmatch(r"h[1-9]", block.tag):
            continue
        level = int(block.tag[1])
        title = cat.normalize("".join(block.itertext()))
        ancestors = {k:v for k,v in ancestors.items() if k < level}
        path = list(ancestors.values())
        ancestors[level] = title
        if i+1 < len(root) and root[i+1].tag == "p":
            line = cat.normalize("".join(root[i+1].itertext())[:512])
            # Exporters often put a breadcrumb and a version on the first line.
            path.extend(path_parts(line))
        segments = sorted({cat.digest(x).hex() for x in path if x})
        words = sorted(keys(" ".join(path)))
        for variant in {title,cat.NUMBER.sub("",title)}:
            if not variant or len(variant)>256:
                continue
            term = cat.digest(variant).hex()
            if term not in rows or level < rows[term][0]:
                rows[term] = [level,levels[block.tag],size,[]]
            if rows[term][0] == level:
                rows[term][3].append([segments,words])
    for block in root:
        if block.tag=="title":
            title = cat.normalize("".join(block.itertext()))
            for value in {title,cat.NUMBER.sub("",title)}:
                if value and len(value)<=256:
                    rows.setdefault(cat.digest(value).hex(),[0,1,size,[[[],[]]]])
    return rows


def ensure(db):
    db.execute("""CREATE TABLE IF NOT EXISTS heading_stats (
        page INTEGER,term BLOB,profile TEXT,PRIMARY KEY(page,term)) WITHOUT ROWID""")
    db.execute("CREATE INDEX IF NOT EXISTS heading_term ON heading_stats(term)")


def write(db, page, xml):
    rows = profiles(xml)
    db.executemany("INSERT INTO heading_stats VALUES(?,?,?)",
                   ((page,bytes.fromhex(k),json.dumps(p,separators=(',',':'))) for k,p in rows.items()))


def load(db, term, prefer):
    """V1.0 indexes stay usable until backfilled, rebuilt or incrementally refreshed."""
    if not db.execute("SELECT 1 FROM sqlite_schema WHERE name='heading_stats' AND type='table'").fetchone():
        return {}
    origin = prefer and db.execute("SELECT 1 FROM sqlite_schema WHERE name='page_origin' AND type='table'").fetchone()
    if origin:
        sql = """SELECT h.page,h.profile,o.manual,o.version FROM heading_stats h
            JOIN pages p ON p.id=h.page LEFT JOIN page_origin o ON p.url=o.url AND p.revision=o.revision
            WHERE h.term=?"""
    else:
        sql = "SELECT page,profile,NULL,NULL FROM heading_stats WHERE term=?"
    return {page:(json.loads(profile), (manual or "")+" "+(version or ""))
            for page,profile,manual,version in db.execute(sql,(term,))}


def enrich(hint, info, wanted):
    if not info or hint[3] not in (4,5,6):
        return hint
    profile, label = info
    score = 0
    if wanted:
        common = keys(label)
        score = max((len(wanted.intersection(common.union(w))) for _,w in profile[3]), default=0)
    return (*hint, profile, score)


def representatives(hints, prefer=""):
    """Select complementary matches within the best heading tier, never add a URL."""
    if prefer:
        # Explicit section and edition evidence can outrank a higher-level namesake.
        matched = [u for u,h in hints.items() if len(h)>6 and h[6]]
        return sorted(matched, key=lambda u:(-hints[u][6],-hints[u][3],-hints[u][4]))
    best = max((v[3] for v in hints.values()),default=0)
    if best not in (4,5):
        return []
    tier = {u:h for u,h in hints.items() if h[3]==best and len(h)>6}
    if len(tier)<4 or len({h[1] for h in tier.values()})<2:
        return []
    paths = {u:{tuple(p) for p,_ in h[5][3] if p} for u,h in tier.items()}
    if not any(len(p)>1 for p in paths.values()):
        return []
    # Each page votes once per path segment. Repetitions in prose and code do not vote.
    df = Counter(k for p in paths.values() for k in set().union(*p))
    def breadth(u):
        return max(1,len(paths[u]))
    def focus(u):
        return breadth(u)/tier[u][5][1]
    def agreement(u):
        return sum(sum(df[k] for k in path)/len(path) for path in paths[u])/max(1,len(paths[u]))
    chosen = []
    families = set()
    for score in (lambda u:(breadth(u),focus(u)),lambda u:(agreement(u),),lambda u:(focus(u),)):
        options = [u for u,h in tier.items() if h[1] not in families]
        if not options:
            break
        winner = max(options, key=lambda u:(score(u),-tier[u][5][2]))
        chosen.append(winner)
        families.add(tier[winner][1])
    return chosen


def reorder(hits, hints, q, prefer=""):
    """Rerank only in-scope, actually returned hits. Preserve exact page titles."""
    if len(hits)<2:
        return hits
    query = cat.normalize(q)
    visible = {h["url"]:hints[h["url"]] for h in hits if h["url"] in hints}
    chosen = representatives(visible,prefer)
    if not chosen:
        return hits
    priority = {u:i for i,u in enumerate(chosen)}
    def key(h):
        if not prefer and cat.normalize(h.get("title",""))==query:
            return -1
        return priority.get(h["url"],len(priority))
    return sorted(hits,key=key)


def describe(hits, hints):
    """Give the user a reason to supply context without exposing hidden candidates."""
    competing = [h for h in hits if h['url'] in hints and hints[h['url']][3]>=4]
    if len(competing)<2 and not any(h.get("section_count",0)>1 for h in hits):
        return None
    return dict(multiple_sections=any(h.get("section_count",0)>1 for h in hits),
                visible_headings=len(competing),distinct_parents=len({hints[h['url']][1] for h in competing}))



def backfill(src):
    """Add optional hints to an existing catalog only at matching authenticated revisions."""
    from contextlib import closing
    import kb_delta
    import kb_snapshot as stream
    import kb_vault as store
    if src.get("vault",{}).get("enabled") is not True:
        raise ValueError("vault not enabled")
    vault = store.Vault(*store.paths(src))
    release = vault.choose("latest")
    if (release["origin"] != store.descriptor(src)
            or str(src["snapshots"]["space_id"]) not in {s["id"] for s in src["spaces"]}):
        raise ValueError("backup not bound to this source")
    pages, objects = stream.fold(stream.history(store.ArchiveReader(vault,release)))
    if stream.state_hash(pages,objects) != release["state"]:
        raise ValueError("snapshot state mismatch")
    prepared = {u:profiles(p["xml"]) for u,p in pages.items() if p["kind"]=="docx"}
    count = 0
    with closing(kb_delta.connect(src["catalog"])) as db,db:
        db.execute("BEGIN IMMEDIATE")
        ensure(db)
        for url, data in prepared.items():
            p = pages[url]
            row = db.execute("""SELECT id FROM pages WHERE url=? AND space=? AND revision=? AND family=?""",
                       (url,str(p["space_id"]),str(p["revision"]),cat.digest(str(p["space_id"])+"/"+p["parent"]))).fetchone()
            if not row:
                continue
            db.execute("DELETE FROM heading_stats WHERE page=?",row)
            db.executemany("INSERT INTO heading_stats VALUES(?,?,?)", ((row[0],bytes.fromhex(k),
                             json.dumps(profile,separators=(',',':'))) for k,profile in data.items()))
            count += 1
        if db.execute("PRAGMA quick_check").fetchone()[0]!="ok":
            raise ValueError("catalog integrity")
    return dict(matched=count, skipped=len(prepared)-count, snapshot=release["seq"])


if __name__=="__main__":
    import argparse
    import kb_search
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--config",type=Path,default=kb_search.CONFIG)
    args.add_argument("--backfill",required=True,metavar="SOURCE")
    opts = args.parse_args()
    try:
        src = json.loads(opts.config.read_text(encoding="utf-8-sig"))["sources"][opts.backfill]
        print(json.dumps(backfill(src)))
    except Exception as exc:
        sys.exit("Section hints unavailable: "+type(exc).__name__)
