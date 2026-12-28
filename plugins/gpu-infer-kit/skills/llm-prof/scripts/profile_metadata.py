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



def explicit_rank(path,limit=1024*1024):
    """Only accept a bounded top-level distributedInfo object before the event stream."""
    import gzip
    with Path(path).open('rb') as handle:
        magic=handle.read(2)
    try:
        opener=gzip.open if magic==b'\x1f\x8b' else open
        with opener(path,'rb') as stream:
            data=stream.read(limit)
    except (OSError,EOFError):
        return None
    def pairs(kv):
        if len(kv)!=len(dict(kv)):
            raise ValueError('duplicate header field')
        return dict(kv)
    decoder=json.JSONDecoder(object_pairs_hook=pairs)
    try:
        text=data.decode('utf-8-sig','strict')
    except UnicodeDecodeError as exc:
        if exc.end!=len(data):
            return None
        text=data[:exc.start].decode('utf-8-sig','strict')
    def skip(pos):
        while pos<len(text) and text[pos].isspace():pos+=1
        return pos
    pos=skip(0)
    if text[pos:pos+1]!='{':return None
    pos+=1
    distributed=None
    keys=set()
    try:
        while True:
            name,pos=decoder.raw_decode(text,skip(pos))
            if not isinstance(name,str) or name in keys:return None
            keys.add(name)
            pos=skip(pos)
            if text[pos:pos+1]!=':':return None
            pos=skip(pos+1)
            if name=='traceEvents':
                if text[pos:pos+1]!='[':return None
                break
            value,pos=decoder.raw_decode(text,pos)
            if name=='distributedInfo':distributed=value
            pos=skip(pos)
            if text[pos:pos+1]!=',':return None
            pos+=1
    except (ValueError,IndexError,RecursionError):
        return None
    rank=distributed.get('rank') if isinstance(distributed,dict) else None
    return rank if type(rank) is int and rank>=0 else None


def trace_identity(path):
    """The path is the CLI-selected trace, never one discovered inside a report."""
    path=Path(path)
    before=path.stat()
    result=validate(dict(source_sha256=digest_file(path),rank=explicit_rank(path)))
    after=path.stat()
    if (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):
        raise ValueError('trace changed during identity check')
    return result
