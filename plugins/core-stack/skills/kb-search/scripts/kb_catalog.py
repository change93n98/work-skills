"""Build/query a local hint index from authorized Wiki exports. Does not store XML or query history."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import unicodedata
from contextlib import closing
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET

VERSION = 2
SYMBOL = re.compile(r"(?<![a-zA-Z0-9_])[a-zA-Z][a-zA-Z0-9_]{4,119}(?![a-zA-Z0-9_])")
SPLIT = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])|(?<=_)")
NUMBER = re.compile(r"^(?:\d+(?:\.\d+)*[.)、]?\s+|第[一二三四五六七八九十百千\d]+[节章篇]\s*)")


def normalize(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).digest()


def context_terms(text):
    words = re.findall(r"[a-z0-9]+(?:\.[0-9]+)*|[\u3400-\u9fff]+", normalize(text))
    return {word for word in words if 1 < len(word) <= 64}


def valid_url(url):
    if not isinstance(url, str) or not re.fullmatch(
        r"https://(?:[a-zA-Z0-9-]+\.)+(?:feishu\.cn|larksuite\.com)/wiki/[a-zA-Z0-9_-]+", url
    ):
        return False
    return bool(urlsplit(url).hostname)


def terms(xml):
    if not isinstance(xml, str) or re.search(r"<!DOCTYPE|<!ENTITY", xml, re.I):
        raise ValueError("Expected a plain DocxXML fragment")
    doc = ET.fromstring("<root>" + xml + "</root>")
    found = {}

    def add(key, weight):
        if key and len(key) <= 256:
            h = digest(key)
            found[h] = max(weight, found.get(h, 0))

    context = []
    previous_heading = False
    for element in doc:
        heading = bool(re.fullmatch(r"h[1-9]", element.tag))
        if heading or element.tag == "title" or (previous_heading and element.tag == "p"):
            context.append("".join(element.itertext())[:200])
        previous_heading = heading
    for element in doc.iter():
        if element.tag == "title" or re.fullmatch(r"h[1-9]", element.tag):
            value = normalize("".join(element.itertext()))
            weight = 6 if element.tag == "title" else (5 if element.tag == "h1" else 4)
            add(value, weight)
            add(NUMBER.sub("", value), weight)
    # Work on visible text nodes only. Do not ingest XML attributes, links or media IDs.
    for text in doc.itertext():
        for symbol in set(SYMBOL.findall(text)):
            boundaries = list(SPLIT.finditer(symbol))
            if not boundaries:
                continue
            add(normalize(symbol), 2)
            for boundary in boundaries:
                tail = symbol[boundary.end():]
                if len(tail) >= 6:
                    add(normalize(tail), 1)
    return found, context_terms(" ".join(context))


def build(records, output, *, allow_empty=False):
    """Create a new file and replace the old index only after all validations pass."""
    output = Path(output)
    if output.exists():
        with closing(sqlite3.connect(output.resolve().as_uri() + "?mode=ro", uri=True)) as old:
            if old.execute("PRAGMA application_id").fetchone()[0] != 0x4B425331:
                raise ValueError("Refusing to replace an unrelated file")
    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fp = tempfile.NamedTemporaryFile(dir=output.parent, delete=False)
    tmp = Path(fp.name)
    fp.close()
    count = postings = 0
    try:
        with closing(sqlite3.connect(tmp)) as db:
            db.executescript("""
                PRAGMA application_id=0x4B425331;
                CREATE TABLE pages(id INTEGER PRIMARY KEY, url TEXT UNIQUE NOT NULL,
                    space TEXT NOT NULL, family BLOB NOT NULL, revision TEXT NOT NULL);
                CREATE TABLE postings(term BLOB NOT NULL, page INTEGER NOT NULL,
                    weight INTEGER NOT NULL, PRIMARY KEY(term,page)) WITHOUT ROWID;
                CREATE TABLE context(term BLOB NOT NULL, page INTEGER NOT NULL,
                    PRIMARY KEY(term,page)) WITHOUT ROWID;
            """)
            import kb_sections
            kb_sections.ensure(db)
            db.execute(f"PRAGMA user_version={VERSION}")
            for record in records:
                url, space = record["url"], str(record["space_id"])
                if not valid_url(url) or not re.fullmatch("[0-9]+", space):
                    raise ValueError("Invalid Wiki page or space ID")
                parent = str(record.get("parent") or url)
                revision = str(record["revision"])
                if not revision.isdigit():
                    raise ValueError("Missing page revision")
                values, context = terms(record["xml"])
                context.update(context_terms(str(record.get("context") or "")))
                if not values and not allow_empty:
                    continue
                row = db.execute("INSERT INTO pages(url,space,family,revision) VALUES (?,?,?,?)",
                                 (url, space, digest(space + "/" + parent), revision)).lastrowid
                db.executemany("INSERT INTO postings VALUES (?,?,?)", ((k, row, v) for k, v in values.items()))
                db.executemany("INSERT INTO context VALUES (?,?)", ((digest(w), row) for w in context))
                kb_sections.write(db,row,record["xml"])
                count += 1
                postings += len(values)
            if not count and not allow_empty:
                raise ValueError("No indexable pages")
            db.commit()
            if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("Invalid index")
        os.replace(tmp, output)
        return {"pages": count, "postings": postings}
    finally:
        tmp.unlink(missing_ok=True)


def lookup(filename, spaces, query, prefer=""):
    """Return only in-scope routing metadata; callers must obtain live search or read evidence."""
    path = Path(filename).expanduser()
    if not path.is_absolute() or not path.is_file():
        raise ValueError("Use an absolute path to a local catalog")
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        if (db.execute("PRAGMA application_id").fetchone()[0] != 0x4B425331
                or db.execute("PRAGMA user_version").fetchone()[0] != VERSION):
            raise ValueError("Unsupported catalog")
        match = {}
        for word in context_terms(prefer):
            for (page,) in db.execute("SELECT page FROM context WHERE term=?", (digest(word),)):
                match[page] = match.get(page, 0) + 1
        rows = db.execute("""SELECT url, space, family, revision, weight, pages.id
            FROM postings JOIN pages ON pages.id=postings.page WHERE term=?
            ORDER BY weight DESC, pages.id""", (digest(normalize(query)),))
        import kb_sections
        info = kb_sections.load(db,digest(normalize(query)),prefer)
        wanted = kb_sections.keys(prefer)
        return {url: kb_sections.enrich((space, family, revision, weight, match.get(page, 0)),
                                        info.get(page), wanted)
                for url, space, family, revision, weight, page in rows
                if space in spaces and valid_url(url) and weight in (1, 2, 4, 5, 6)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    try:
        print(json.dumps(build((json.loads(s) for s in sys.stdin.buffer if s.strip()), a.output)))
    except (KeyError, TypeError, AttributeError, OSError, ValueError, sqlite3.Error, ET.ParseError) as exc:
        p.error("Index build failed: " + type(exc).__name__)


if __name__ == "__main__":
    main()
