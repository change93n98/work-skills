"""Search authenticated snapshot text without materializing a plaintext restoration."""
from collections import defaultdict
import json
import os
from pathlib import Path
import zlib

import kb_catalog as cat
import kb_offline
import kb_sections
import kb_snapshot as stream
import kb_vault as store
from cryptography.exceptions import InvalidTag

# Only one materialized generation per worker. The key, current selection and
# source binding are checked again on every request, including warm reads.
_last = None


def selected(src):
    if src.get("space_backup",{}).get("enabled") is True:
        import kb_space
        vault=kb_space.store(src)
        release=vault.choose()
        if release["origin"]!=kb_space.binding(src):
            raise ValueError("unexpected scope")
        alias=src.get("root_alias")
        if alias and not src.get("roots",{}).get(alias,"").startswith(release["origin"]["site"]):
            raise ValueError("unbound alias")
        return vault,release
    vault = store.Vault(*store.paths(src))
    release = vault.choose()
    if (release["origin"] != store.descriptor(src)
            or str(src["snapshots"]["space_id"]) not in {s["id"] for s in src["spaces"]}
            or src.get("root_alias") and src["root_alias"] not in src["roots"]):
        raise ValueError("backup not bound to this source")
    return vault, release


def rebuild(reader, previous):
    pages, objects = stream.fold(stream.history(reader))
    if stream.state_hash(pages, objects) != reader.item["state"]:
        raise ValueError("incorrect snapshot state")
    labels = defaultdict(set)
    for item in (reader.source_spec() or {}).get("sections", []):
        for url in item["urls"]:
            labels[url].add((str(item["manual"])[:100], str(item["version"])[:100]))
    return build_rows(pages,labels,previous)


def build_rows(pages,labels,previous,source=None):
    names = {p["node"]: p["title"] for p in pages.values()}
    rows = {}
    changed = 0
    for url, p in sorted(pages.items()):
        if p["kind"] != "docx":
            continue
        parent = names.get(p["parent"], "")
        manual, version = next(iter(labels[url])) if len(labels[url]) == 1 else ("", "")
        tag = stream.fingerprint([p["xml_sha"],p["title"],p["revision"],p["root"],p["parent"],
                                  parent,manual,version,p.get("aliases",[])])
        if previous.get(url, {}).get("tag") == tag:
            rows[url] = previous[url]
            continue
        changed += 1
        xml=source.get(p["xml_sha"]).decode("utf-8") if source else p["xml"]
        terms, context = cat.terms(xml)
        text = kb_offline.visible(p["title"],xml)
        rows[url] = dict(tag=tag, title=p["title"], root=p["root"], revision=str(p["revision"]),
                         manual=manual, version=version, body=text, normalized=cat.normalize(text),
                         family=cat.digest(str(p["space_id"])+"/"+p["parent"]).hex(),
                         headings=kb_sections.profiles(xml),aliases=p.get("aliases",[]),
                         terms={h.hex(): w for h, w in terms.items()},
                         context=sorted(context | cat.context_terms(parent)))
    return rows, changed, len(previous.keys() - rows.keys())


def index(src):
    """Sealed cache outside the vault. Its failure never advances a backup pointer."""
    global _last
    vault, release = selected(src)
    whole=src.get("space_backup",{}).get("enabled") is True
    path = Path(src["catalog"]).expanduser().resolve().with_suffix(
        ".space-standby.bin" if whole else ".standby.bin")
    boundary=[release["origin"],src.get("roots",{}),src["spaces"]] if whole else release["origin"]
    aad = vault.salt + b"standby-search/2/" + stream.fingerprint(boundary).encode()
    tip = release["tip"]
    key = (path, aad, tip)
    stats = dict(indexed=0, removed=0)
    if _last and _last[0] == key:
        return release, _last[1], stats
    saved = {}
    try:
        blob = path.read_bytes()
        if len(blob) >= 28:
            payload = vault.cipher.decrypt(blob[:12], blob[12:], aad)
            saved = json.loads(zlib.decompress(payload))
    except (OSError, InvalidTag, ValueError, zlib.error):
        pass  # Missing, damaged or from a different vault. Recreate from authenticated records.
    rows = saved.get("rows", {})
    if saved.get("tip") != tip:
        if whole:
            import kb_space
            docs,labels=kb_space.searchable(src,vault,release)
            rows,stats["indexed"],stats["removed"]=build_rows(docs,labels,rows,vault)
        else:
            reader = store.ArchiveReader(vault, release)
            rows, stats["indexed"], stats["removed"] = rebuild(reader, rows)
        nonce = os.urandom(12)
        data = zlib.compress(stream.encode(dict(tip=tip, rows=rows)), 1)
        try:
            store.replace_file(path, nonce + vault.cipher.encrypt(nonce, data, aad))
        except OSError:
            stats["memory_only"] = True
    _last = (key, rows)
    return release, rows, stats


def search(src, q, limit, version=None, prefer=""):
    release, rows, stats = index(src)
    alias = src.get("root_alias")
    query = cat.normalize(q)
    words = list(dict.fromkeys(query.split()))
    key = cat.digest(query).hex()
    wanted = cat.context_terms(prefer)
    found, hints = [], {}
    context = kb_sections.keys(prefer)
    aliases = {u for u,r in rows.items() if key in r.get("aliases",[])
               and (not alias or r["root"]==alias)
               and (not version or version.casefold()==r["version"].casefold())}
    for url, row in rows.items():
        if alias and alias != row["root"]:
            continue
        if version and version.casefold() != row["version"].casefold():
            continue
        alias_hit=len(aliases)==1 and url in aliases
        if not words or not alias_hit and not all(w in row["normalized"] for w in words):
            continue
        if alias_hit and query not in row["normalized"]:
            hit=dict(title=row["title"],url=url,space=row["root"],revision=row["revision"],
                     match="title",via="offline_snapshot",excerpt=row["title"],snapshot=release["tip"],
                     matched_by="reviewed_alias")
            found.append(((0,6,True,1),hit))
            continue
        weight = row["terms"].get(key)
        hint = None
        if weight:
            profile = row["headings"].get(key)
            info = (profile, row["manual"]+" "+row["version"]) if profile else None
            raw = (None,row["family"],row["revision"],weight,len(wanted.intersection(row["context"])))
            hint = hints[url] = kb_sections.enrich(raw, info, context)
        score, hit = kb_offline.rank_document(url, row["root"], row["title"], row["body"],
                                             row["revision"], release["tip"], query, words, hint)
        for field in ("manual", "version"):
            if row[field]:
                hit[field] = row[field]
        found.append((score, hit))
    hits = kb_offline.order(found,hints,q,prefer,limit)
    for hit in hits:
        u = hit["url"]
        if u in hints and hints[u][3]>=4:
            kb_sections.annotate(hit,rows[u]["body"],q,prefer)
    detail = kb_sections.describe(hits,hints)
    roots=sorted(src.get("roots",{}))
    if src.get("space_backup",{}).get("enabled") is True:
        roots=[x["name"] for x in src["spaces"] if str(x["id"])==release["origin"]["space_id"]]
    return dict(status="ok", snapshot=release["tip"], snapshot_seq=release["seq"],
                **({"disambiguation":detail} if detail else {}),
                snapshot_time=release["created"], coverage="backup_only",
                roots=[alias] if alias else roots, cache=stats,
                matched=len(found), more=len(found)>limit, hits=hits)
