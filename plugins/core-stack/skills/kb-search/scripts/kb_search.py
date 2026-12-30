"""Read-only, per-source search with optional offline Wiki ranking hints."""
import argparse
import html
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import time
from urllib.parse import parse_qs, urlsplit

# Support isolated Python (-I), where the script directory is not on sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
if __name__ == "__main__":
    sys.modules.setdefault("kb_search", sys.modules[__name__])
import kb_catalog
import kb_scopes
import kb_sections

CONFIG = Path.home() / ".codex" / "kb-search" / "sources.json"
IGNORE = {"tools", "node_modules", "assets", "__pycache__"}
PAGE = re.compile(r"^#{1,6} +PDF *(?:第|Page) *(\d+)", re.I)
META = re.compile(r"^(title|version|source|updated|manual|source_type|pdf_pages):[ \t]*(.+)$", re.M)


class SearchError(Exception):
    """Safe to surface to a user without printing credentials or CLI stderr."""


def compact(text):
    return " ".join(text.split())


def clip(line, words):
    line = compact(line)
    pos = min((line.casefold().find(w) for w in words if w in line.casefold()), default=0)
    start = max(0, pos - 70)
    return ("…" if start else "") + line[start:start+230] + ("…" if start+230 < len(line) else "")


def unpack(text):
    if text.startswith("---\n"):
        end = text.find("\n---\n", 4, 32768)
        if end != -1:
            meta = {k: v.strip().strip("\"'") for k, v in META.findall(text[4:end])}
            return meta, text[:end+5].count("\n"), text[end+5:]
    return {}, 0, text


def local_match(path, text, query, words, version):
    meta, offset, body = unpack(text)
    if version and meta.get("version", "").casefold() != version.casefold():
        return None
    title = meta.get("title") or next((s[2:].strip() for s in body[:1000].splitlines()
                                      if s.startswith("# ")), path.stem)
    title_lower = title.casefold()
    combined = title_lower + "\n" + body.casefold()
    if not all(w in combined for w in words):
        return None
    # Prefer a single informative line over a TOC entry or repetitions in navigation.
    best, page = None, None
    for n, line in enumerate(body.split("\n"), offset+1):
        marker = PAGE.match(line)
        if marker:
            page = int(marker[1])
            continue
        folded = line.casefold()
        count = sum(w in folded for w in words)
        if not count:
            continue
        quality = 10*count + 5*(query in folded) + 1*line.startswith("#")
        if not line.startswith("#") and len(line.strip()) >= len(query)+12:
            quality += 3
        quality += 2*(len(line.strip()) > len(query)+8)
        quality -= 9*bool(re.search(r"\.{5,}", line))
        if best is None or quality > best[0]:
            best = (quality, n, line, page)
    if not best:
        if not all(w in title_lower for w in words):
            return None
        best = (0, next((i for i, s in enumerate(text.split("\n"), 1)
                         if s.startswith("title:")), None), title, None)
    quality, n, line, page = best
    score = (quality + 25*(query in title_lower) + 30*(query == title_lower)
             + 6*sum(w in title_lower for w in words) - 30*path.stem.lower().endswith("index"))
    hit = dict(title=title, path=str(path), line=n, excerpt=clip(line, words),
               match="line" if all(w in line.casefold() for w in words) else "document")
    if page:
        hit["pdf_page"] = page
    for key in ("version", "updated", "manual", "source_type"):
        if meta.get(key):
            hit[key] = meta[key]
    if re.match(r"^https?://", meta.get("source", "")):
        hit["url"] = meta["source"]
    return score, hit


def linked(path):
    # On Windows directory junctions are not symlinks.
    return path.is_symlink() or bool(getattr(path.lstat(), "st_file_attributes", 0) & 0x400)


def local(src, q, limit, version, prefer=""):
    root = Path(src.get("root", "")).expanduser()
    if not root.is_absolute() or not root.is_dir():
        raise SearchError("local_root_unavailable")
    root = root.resolve()
    excluded = src.get("exclude", [])
    if not isinstance(excluded, list) or not all(isinstance(x, str) for x in excluded):
        raise SearchError("bad_exclusions")
    skip = IGNORE | set(excluded)
    allowed = src.get("include_hidden_files", [])
    if not isinstance(allowed, list) or not all(isinstance(x, str) for x in allowed):
        raise SearchError("bad_include_list")
    query = q.casefold()
    words = list(dict.fromkeys(query.split()))
    found, errors, scanned = [], [], 0
    for base, dirs, files in os.walk(root, onerror=lambda _: errors.append("directory")):
        parent = Path(base)
        kept = []
        for name in dirs:
            try:
                if not name.startswith(".") and name not in skip and not linked(parent/name):
                    kept.append(name)
            except OSError:
                errors.append("directory")
        dirs[:] = sorted(kept)
        for name in sorted(files):
            path = parent/name
            if name.startswith(".") and path.relative_to(root).as_posix() not in allowed:
                continue
            if name in skip or path.suffix.lower() not in {".md", ".markdown", ".txt"}:
                continue
            try:
                if linked(path) or not path.is_file():
                    continue
                if path.stat().st_size > 16 * 1024 * 1024:
                    errors.append("size")
                    continue
                text = path.read_text(encoding="utf-8-sig")
            except (OSError, UnicodeError):
                errors.append("read")
                continue
            scanned += 1
            result = local_match(path, text, query, words, version)
            if result:
                score, hit = result
                if prefer:
                    scope = " ".join([str(path.relative_to(root)), hit.get("version", ""), hit.get("manual", "")])
                    score += 10 * len(kb_catalog.context_terms(prefer) & kb_catalog.context_terms(scope))
                found.append((score, hit))
    if not scanned and not errors:
        raise SearchError("no_searchable_documents")
    found.sort(key=lambda pair: (-pair[0], pair[1]["path"]))
    return dict(status="partial" if errors else "ok", scanned=scanned, skipped=len(errors),
                matched=len(found), more=len(found) > limit, hits=[x for _, x in found[:limit]])


def call_lark(src, *args, cwd=None, timeout=22):
    try:
        return _call_once(src, *args, cwd=cwd, timeout=timeout)
    except SearchError as exc:
        # One retry for an ambiguous error on a read, never for writes, access
        # denials, invalid requests or an already-classified service outage.
        if (str(exc) != "feishu_api_error" or not src.get("failover", {}).get("enabled")
                or args[:2] not in (("drive", "+search"), ("docs", "+fetch"), ("wiki", "+node-get"))):
            raise
        time.sleep(0.6)
        return _call_once(src, *args, cwd=cwd, timeout=timeout)


def _call_once(src, *args, cwd=None, timeout=22):
    binary = src.get("cli", "lark-cli")
    if not isinstance(binary, str) or not binary:
        raise SearchError("bad_cli_path")
    env = {**os.environ, "LARKSUITE_CLI_NO_UPDATE_NOTIFIER": "1", "LARKSUITE_CLI_NO_SKILLS_NOTIFIER": "1"}
    prefix = []
    if "wsl" in src:
        if not re.fullmatch(r"[\w.-]+", src["wsl"]) or not binary.startswith("/"):
            raise SearchError("bad_wsl_config")
        prefix = ["wsl.exe", "-d", src["wsl"], "--exec", "env", "LARKSUITE_CLI_NO_UPDATE_NOTIFIER=1",
                  "LARKSUITE_CLI_NO_SKILLS_NOTIFIER=1"]
    # pythonw has no console for wsl.exe to inherit during scheduled backups.
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if prefix else 0
    try:
        p = subprocess.run([*prefix, binary, *args, "--as", "user", "--format", "json"],
                           creationflags=flags,
                           capture_output=True, stdin=subprocess.DEVNULL, timeout=timeout, env=env,
                           cwd=Path.home() if cwd is None else cwd)
    except subprocess.TimeoutExpired:
        raise SearchError("feishu_timeout") from None
    except OSError:
        raise SearchError("cli_unavailable") from None
    try:
        obj = json.loads(p.stderr if p.returncode else p.stdout)
        if p.returncode or obj.get("ok") is not True:
            error = obj.get("error", {})
            reason = error.get("type")
            http = str(error.get("http_status", error.get("status_code", "")))
            if reason not in ("auth", "authentication", "authorization", "permission", "validation"):
                if http in ("401", "403"):
                    reason = "authorization"
                elif http == "429":
                    reason = "rate_limit"
                elif reason not in ("rate_limit", "timeout", "network", "server"):
                    reason = "server" if re.fullmatch(r"5\d\d", http) else "api_error"
            raise SearchError("feishu_" + reason)
        if obj.get("identity", "user") != "user" or not isinstance(obj.get("data"), dict):
            raise SearchError("invalid_feishu_response")
        return obj["data"]
    except (ValueError, AttributeError, TypeError):
        raise SearchError("invalid_feishu_response") from None


def clean(text):
    return compact(html.unescape(re.sub(r"</?(?:h|hb|b|em)>", "", text or "", flags=re.I)))


def verify_body(src, hit, q, prefer=""):
    doc = call_lark(src, "docs", "+fetch", "--doc", hit["url"], "--scope", "keyword",
                    "--keyword", q, "--context-after", "1", "--doc-format", "markdown").get("document")
    if not isinstance(doc, dict) or not isinstance(doc.get("content"), str):
        raise SearchError("missing_document")
    if doc.get("revision_id") is not None:
        hit["revision"] = str(doc["revision_id"])
    # The fragment tag itself echoes the query even for nonliteral matches.
    title_tag = re.compile(r"<title\b[^>]*>(.*?)</title>", re.S | re.I)
    title = title_tag.search(doc["content"])
    content = title_tag.sub("", doc["content"])
    content = re.sub(r"</?(?:fragment|excerpt|callout|table|tr|p|section|h[1-9])\b[^>]*>", "\n\n", content)
    content = re.sub(r"</?(?:td|th|br|mention|image|img)\b[^>]*>", " ", content)
    content = re.sub(r"</?a\b[^>]*>", "", content)
    content = re.sub(r"\]\(https?://[^)\s]*\)", "]", content)
    words = q.casefold().split()
    parts = [s.strip() for s in content.split("\n\n") if s.strip()]
    candidates = [("body", part) for part in sorted(parts, key=lambda s: s.startswith("#"))]
    if title:
        candidates.append(("title", clean(re.sub(r"<[^>]+>", "", title[1]))))
    for kind, part in candidates:
        if all(w in part.casefold() for w in words):
            hit.update(match=kind, excerpt=clip(part, words))
            if kind == "body":
                kb_sections.annotate(hit,content,q,prefer)
            if kind == "title":
                hit["title"] = part
            return
    hit["verification"] = "no_literal_match_in_fragment"


def cloud_hit(item, spaces):
    meta = item.get("result_meta") or {}
    url = urlsplit(meta.get("url", ""))
    if (item.get("entity_type") != "WIKI" or url.scheme != "https"
            or not (url.hostname or "").endswith((".feishu.cn", ".larksuite.com"))
            or not re.fullmatch("/wiki/[A-Za-z0-9_-]+/?", url.path)):
        return None
    ids = parse_qs(url.query).get("visible_space_id", [])
    if len(ids) != 1 or ids[0] not in spaces:
        return None
    return dict(title=clean(item.get("title_highlighted")), url=f"https://{url.hostname}{url.path}",
                space=spaces[ids[0]], kind=meta.get("doc_types"), match="preview",
                excerpt=clean(item.get("summary_highlighted"))[:230])


def ranking(hits, q, hints, prefer=""):
    """Prefer exact headings and diversify equal-quality matches across parents."""
    query = kb_catalog.normalize(q)
    levels = {}
    counts = {}
    for number, hit in enumerate(hits):
        hint = hints.get(hit["url"])
        title = kb_catalog.normalize(hit["title"])
        preview = kb_catalog.normalize(hit["excerpt"])
        score = max(6 if query == title else 3 if query in title else 0,
                    hint[3] if hint and hint[3] >= 4 else 0)
        # One exact heading per parent in the first pass. Preserve service order on other ties.
        context = hint[4] if hint else len(kb_catalog.context_terms(prefer) & kb_catalog.context_terms(title))
        bucket = (score, context, hint[1]) if score >= 4 and hint else (score, hit["url"])
        repeat = counts.get(bucket, 0)
        counts[bucket] = repeat+1
        levels[hit["url"]] = (-context, -score, repeat, query not in preview, number)
    ordered = sorted(hits, key=lambda h: levels[h["url"]])
    return kb_sections.reorder(ordered, hints, q, prefer)


def confirmed_lookup(src, q, spaces, url, hint, prefer=""):
    """A local pointer may suggest a page but cannot establish access or relevance."""
    space = hint[0]
    if space not in spaces or not kb_catalog.valid_url(url):
        return None
    data = call_lark(src, "wiki", "+node-get", "--node-token", url, "--space-id", space)
    node = data.get("node", data)
    if (not isinstance(node, dict) or str(node.get("space_id")) != space
            or node.get("node_token") != url.rsplit("/", 1)[1]
            or node.get("obj_type") != "docx" or node.get("node_type") != "origin"
            or not isinstance(node.get("title"), str)):
        raise SearchError("unconfirmed_page_scope")
    hit = dict(title=node["title"], url=url, space=spaces[space], kind="DOCX",
               match="preview", via="verified_lookup")
    verify_body(src, hit, q, prefer)
    if hit["match"] in ("body", "title") and hit.get("revision") == hint[2]:
        return hit
    return None


def feishu(src, q, limit, verify, prefer="", version=None):
    if len(q) > 30:
        raise SearchError("feishu_query_over_30_characters")
    spaces = {e["id"]: e["name"] for e in src.get("spaces", [])
              if not src.get("space_scope") or str(e["id"])==src["space_scope"]}
    if not spaces or any(not re.fullmatch("[0-9]+", s) for s in spaces):
        raise SearchError("missing_or_invalid_wiki_scope")
    hits, seen, errors, hints = [], set(), [], {}
    if src.get("catalog"):
        try:
            hints = kb_catalog.lookup(src["catalog"], spaces, q, prefer)
        except (OSError, sqlite3.Error, TypeError, ValueError):
            errors.append("catalog_unavailable")
    stale_version = set()
    try:
        allowed = kb_scopes.memberships(src, version, stale_version)
    except (KeyError,ValueError,sqlite3.Error,OSError):
        kb_scopes.check_connection(src)
        raise SearchError("root_catalog_unavailable") from None
    if stale_version.intersection(hints):
        errors.append("stale_version_binding")
    if allowed is not None:
        hints = {url:h for url,h in hints.items() if url in allowed}
    args = ["drive", "+search", "--query", q, "--space-ids", ",".join(spaces), "--page-size", "15"]
    cursor, more, excluded = "", False, 0
    strong = {url: h for url, h in hints.items() if h[3] >= 4}
    best = max((h[3] for h in strong.values()), default=0)
    wanted = {x[1] for x in strong.values() if x[3] == best}
    desired = set(kb_sections.representatives(strong,prefer)[:limit])
    live_hints = {}
    locations = {}
    for page in range(1, 4):
        try:
            data = call_lark(src, *args, *(["--page-token", cursor] if cursor else []))
            if not isinstance(data.get("results"), list):
                raise SearchError("invalid_search_results")
        except SearchError as exc:
            if not hits:
                raise
            errors.append(str(exc))
            break
        for row in data["results"]:
            hit = cloud_hit(row, spaces)
            if not hit:
                excluded += 1
                continue
            url = hit["url"]
            if allowed is not None and url not in allowed:
                if url in stale_version and "stale_version_binding" not in errors:
                    errors.append("stale_version_binding")
                continue
            if url not in seen:
                seen.add(url)
                hits.append(hit)
                hint = hints.get(url)
                live_space = parse_qs(urlsplit(row["result_meta"]["url"]).query)["visible_space_id"][0]
                locations[url] = live_space
                if hint and hint[0] == live_space and hit["kind"] == "DOCX":
                    live_hints[url] = hint
        more = bool(data.get("has_more"))
        families = {h[1] for h in live_hints.values() if h[3] == best}
        unseen_preferred = prefer and any(h[4] and u not in seen for u,h in strong.items())
        if not more or (len(hits) >= limit and len(families) >= min(limit, len(wanted)) and not unseen_preferred
                        and desired.issubset(live_hints)):
            break
        token = data.get("page_token")
        if not token or token == cursor:
            errors.append("incomplete_page")
            break
        cursor = token
    if excluded:
        errors.append("unconfirmed_scope_or_type")
    if allowed is not None and more and not hits:
        errors.append("limited_scope_search")
    ranked = ranking(hits, q, live_hints, prefer)
    if allowed is not None:
        # A cached route alone cannot authorize a subtree. Check all returned pages,
        # including previews, and do not reinsert unchecked candidates during reranking.
        permitted = []
        for hit in ranked[:limit]:
            try:
                kb_scopes.live_scope(src,hit["url"],locations[hit["url"]])
                permitted.append(hit)
            except SearchError as exc:
                errors.append(str(exc))
            except (ValueError,KeyError,TypeError):
                errors.append("unconfirmed_root")
        more = more or len(ranked)>limit
        hits = ranked = permitted
    # A reviewed alternate title only fills an exhausted search without a Docx hit.
    if (not errors and not more and verify and not hints and src.get('catalog')
            and not any(h.get('kind')=='DOCX' for h in ranked)):
        import kb_alias
        try:
            pointer=kb_alias.lookup(src,q,spaces,allowed)
            if pointer:
                ranked.insert(0,kb_alias.verify(src,pointer,spaces))
                verify-=1
        except SearchError as exc:
            errors.append(str(exc))
        except (KeyError,ValueError,TypeError,OSError,sqlite3.Error):
            errors.append("unconfirmed_title_alias")
    # Only a unique hint can resolve a native miss. Never use this to bypass access errors.
    if not hits and not errors and not more and verify and len(hints) == 1:
        url, hint = next(iter(hints.items()))
        try:
            if allowed is not None:
                kb_scopes.live_scope(src,url,hint[0])
            hit = confirmed_lookup(src, q, spaces, url, hint, prefer)
            if hit:
                ranked.append(hit)
            else:
                errors.append("unverified_catalog_pointer")
        except SearchError as exc:
            errors.append(str(exc))
        except (ValueError,KeyError,TypeError):
            errors.append("unconfirmed_root")
        verify -= 1
    for hit in ranked[:limit]:
        if verify <= 0 or hit["kind"] != "DOCX" or hit.get("via") == "verified_lookup":
            continue
        verify -= 1
        try:
            verify_body(src, hit, q, prefer)
        except SearchError as exc:
            hit["verification"] = str(exc)
            errors.append(str(exc))
            break
    stale = [h["url"] for h in hits if "revision" in h and h["url"] in live_hints
             and live_hints[h["url"]][2] != h["revision"]]
    if stale:
        for h in hits:
            if h["url"] in stale and h["match"] == "preview":
                h["excerpt"] = ""
        for url in stale:
            live_hints.pop(url)
        ranked = ranking(hits, q, live_hints, prefer)
        errors.append("catalog_revision_changed")
    for hit in ranked[:limit]:
        if hit.get("revision") and src.get("catalog") and "catalog_unavailable" not in errors:
            try:
                kb_scopes.label(src,hit)
            except (OSError,ValueError,sqlite3.Error):
                errors.append("metadata_unavailable")
        if hit["url"] in live_hints and live_hints[hit["url"]][3] >= 4:
            hit["via"] = "ranked_search"
    if version:
        verified = [h for h in ranked[:limit] if h.get("revision") and
                    h.get("version","").casefold() == version.casefold()]
        if len(verified)<len(ranked[:limit]):
            errors.append("unconfirmed_version")
        ranked = verified
    detail = kb_sections.describe(ranked[:limit],live_hints)
    return dict(status="partial" if errors else "ok", warnings=errors, excluded=excluded,
                **({"disambiguation":detail} if detail else {}),
                pages=page, candidates=len(seen), more=more or len(ranked) > limit, hits=ranked[:limit])


def search(sources, q, selected, limit=3, verify=1, version=None, prefer="", related=0):
    if (not isinstance(sources, dict) or not sources or {"all", "local"} & sources.keys()
            or not all(isinstance(v, dict) for v in sources.values())):
        raise SearchError("invalid_sources")
    if "all" in selected:
        names = [k for k,v in sources.items() if not (v.get("root_alias") or v.get("space_scope"))]
    elif "local" in selected:
        names = [k for k, v in sources.items() if v.get("type") == "local"]
    else:
        names = list(dict.fromkeys(selected))
    if not names or set(names) - sources.keys() or (len(selected) > 1 and {"local", "all"} & set(selected)):
        raise SearchError("unknown_or_ambiguous_source")
    results = {}
    for name in names:
        src = sources[name]
        try:
            if src["type"] == "snapshot":
                import kb_offline
                result = kb_offline.offline(src, q, limit, version, prefer)
            elif src["type"] == "local":
                result = local(src, q, limit, version, prefer)
            elif src["type"] == "feishu":
                if version and not src.get("root_alias"):
                    raise SearchError("version_filter_local_only")
                import kb_failover
                result = kb_failover.search(src, q, limit,
                    lambda: feishu(src, q, limit, verify, prefer, version), version, prefer)
            else:
                raise SearchError("unknown_source_type")
        except SearchError as exc:
            result = dict(status="error", error=str(exc), hits=[])
        except (OSError, AttributeError, TypeError, ValueError, KeyError, sqlite3.Error):
            result = dict(status="error", error="invalid_source_or_response", hits=[])
        if related and 1<=related<=10:
            try:
                import kb_related
                kb_related.enrich(src,result,related,version)
            except (ValueError,OSError,KeyError,TypeError,ImportError,sqlite3.Error,kb_catalog.ET.ParseError):
                result.setdefault('warnings',[]).append('relations_unavailable')
        results[name] = result
    report = {"schema": "kb-search/1.1", "query": q, "sources": results}
    if version:
        report["version_filter"] = version
    return report


def render(report):
    for name, result in report["sources"].items():
        print(f"[{name}] {result['status']} · {len(result['hits'])} hits",
              "· more available" if result.get("more") else "")
        if result.get("disambiguation"):
            print("   Shared heading · refine with --prefer (manual, version or platform)")
        if result.get("mode") == "cloud":
            print("   Cloud")
        if result.get("mode") == "backup":
            print("   Local backup", result["snapshot_seq"], result["snapshot_time"],
                  "·", result["reason"], "· only", ", ".join(result["roots"]))
        if result.get("transition") == "backup_to_cloud" or result.get("sync"):
            print("   Sync", result.get("sync", {}).get("sync_status", "pending"))
        if result.get("error") or result.get("warnings") or result.get("skipped"):
            print("  ", result.get("error") or result.get("warnings") or f"skipped {result['skipped']}")
        for i, hit in enumerate(result["hits"], 1):
            print(f"{i}. {hit['title']} [{hit['match']}]")
            for key in ("space", "manual", "version", "section_path", "updated", "source_type", "revision", "pdf_page", "verification"):
                if key in hit:
                    print(f"   {key}={hit[key]}")
            if hit.get("path"):
                print("  ", hit["path"], f"L{hit['line']}" if hit.get("line") else "")
            if hit.get("url"):
                print("  ", hit["url"])
            if hit.get("reuse_item"):
                print("   Reviewed item",hit["reuse_item"])
            print("  ", hit["excerpt"])
            for other in hit.get("related",[]):
                print("   Related:",other["title"],other["url"])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("query", nargs="?")
    p.add_argument("--config", type=Path, default=CONFIG)
    p.add_argument("--source", action="append", help="alias (repeatable), local (default) or all")
    p.add_argument("--offline", type=Path, help="search a restored directory without any live provider")
    p.add_argument("--collection", help="limit offline search to an alias from the snapshot")
    p.add_argument("--list", action="store_true", help="list configured sources without contacting them")
    p.add_argument("--limit", type=int, choices=range(1, 11), default=3, help="hits per source")
    p.add_argument("--verify", type=int, choices=range(4), default=1, help="max Feishu Docx body checks per source")
    p.add_argument("--version", help="exact frontmatter version, local only")
    p.add_argument("--prefer", default="", help="optional manual/version/context words for local reranking only")
    p.add_argument("--json", action="store_true")
    p.add_argument("--review-task", default=os.environ.get("KB_REVIEW_TASK"),
                   help="associate a non-sensitive knowledge need with this local review ID")
    p.add_argument("--no-review", action="store_true", help="skip knowledge review for this query")
    p.add_argument("--reuse-item",help="read a reviewed item at its recorded revision from one named space")
    p.add_argument("--related", type=int, choices=range(1,11), default=0,
                   help="offer up to N in-scope reading hints per verified hit")
    a = p.parse_args()
    try:
        if a.offline:
            if a.source or a.config!=CONFIG:
                p.error("offline mode cannot be combined with live source or custom config")
            config = dict(sources=dict(snapshot=dict(type="snapshot",root=str(a.offline),root_alias=a.collection)),
                          default_sources=["snapshot"])
        else:
            if a.collection:p.error("--collection requires --offline")
            config = json.loads(a.config.read_text(encoding="utf-8-sig"))
        sources = kb_scopes.sources(config)
        if a.list:
            print(json.dumps({k: v["type"] for k, v in sources.items()}, ensure_ascii=False))
            return 0
        if a.reuse_item:
            if (a.query or a.offline or a.prefer or a.version or a.related or a.config!=CONFIG
                    or len(a.source or [])!=1 or a.source[0] not in sources):
                p.error("choose one configured space with --source and omit other query filters")
            import kb_reuse
            report=kb_reuse.read(Path.home()/'.codex/rsi-state',sources[a.source[0]],a.source[0],a.reuse_item)
        else:
            q = compact(a.query or "")
            if not q or len(q) > 256:
                p.error("query must contain 1-256 characters")
            if len(a.prefer) > 128:
                p.error("preference too long")
            report = search(sources, q, a.source or config.get("default_sources") or ["local"], a.limit, a.verify, a.version, a.prefer, a.related)
            if not a.offline and a.config==CONFIG and a.review_task and not a.no_review:
                try:
                    import kb_reuse
                    kb_reuse.annotate(report,Path.home()/'.codex/rsi-state')
                except (OSError,KeyError,ValueError,TypeError,sqlite3.Error,ImportError):
                    print("Local reference hints unavailable",file=sys.stderr)
    except SearchError as exc:
        p.error(str(exc))
    except (OSError, KeyError, ValueError, TypeError, AttributeError, sqlite3.Error, kb_catalog.ET.ParseError, ImportError):
        if a.reuse_item:
            p.error("reference not confirmed, use a scoped query to check the current source")
        p.error("Check the trusted configuration at " + str(a.config))
    if not a.no_review and (a.review_task or (not a.offline and a.config == CONFIG)):
        try:
            import kb_review
            if a.review_task:
                kb_review.capture(a.review_task, report, sources)
            else:
                kb_review.direct(report, sources)
        except Exception as exc:
            print("Review evidence skipped: "+type(exc).__name__,file=sys.stderr)
    if a.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        render(report)
    statuses = {r["status"] for r in report["sources"].values()}
    return 0 if statuses == {"ok"} else (2 if statuses == {"error"} else 1)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
