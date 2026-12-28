"""Explicit capture facts. Never infer rank, graph mode or library identity from filenames."""
import hashlib
import json
import re
from pathlib import Path

FIELDS = ('source_sha256','rank','graph_mode','library_version','library_sha256')


def digest_file(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b''):
            h.update(chunk)
    return h.hexdigest()


def validate(values):
    if not isinstance(values,dict) or values.keys()-set(FIELDS):
        raise ValueError("Unexpected capture metadata")
    known={}
    for k,v in values.items():
        if v is None:
            continue
        if k.endswith('sha256'):
            if not isinstance(v,str) or not re.fullmatch('[a-fA-F0-9]{64}',v):
                raise ValueError('Invalid '+k)
            v=v.lower()
        elif k=='rank':
            if type(v) is not int or v<0:
                raise ValueError("Expected nonnegative rank")
        elif not isinstance(v,str) or not re.fullmatch(r"[\w.+-]{1,100}",v):
            raise ValueError('Invalid '+k)
        known[k]=v
    return known


def merge(*sources):
    result={}
    for source in sources:
        for k,v in validate(source).items():
            if k in result and result[k]!=v:
                raise ValueError("Conflicting capture metadata: "+k)
            result[k]=v
    return result


def capture(meta,source,explicit=None):
    def pairs(entries):
        obj=dict(entries)
        if len(obj)!=len(entries):
            raise ValueError("Duplicate metadata key")
        return obj
    declared=json.loads(Path(explicit).read_text(encoding='utf-8-sig'),object_pairs_hook=pairs) if explicit else {}
    facts=merge({k:meta.get(k) for k in FIELDS},declared,dict(source_sha256=digest_file(source)))
    return dict(meta,**facts)


def missing(scan):
    return {key:[name for name in FIELDS if row.get(name) is None]
            for key,row in scan["inputs"].items() if any(row.get(k) is None for k in FIELDS)}
