"""Check a reviewed set of chat-completions cases. Offline unless explicitly executed."""
import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
import http.client
import json
import math
import os
from pathlib import Path
import re
from urllib.parse import urlsplit


def require(ok):
    if not ok:
        raise ValueError('invalid smoke-suite/1 input')


def unique(pairs):
    require(len(pairs)==len(dict(pairs)))
    return dict(pairs)


def text(value):
    return isinstance(value,str) and 0<len(value.strip())<=65536


def validate(suite,live):
    fields={'schema','cases'} if live else {'schema','cases','ready','alive'}
    require(set(suite)==fields and suite['schema']=='smoke-suite/1')
    cases=suite['cases']
    require(isinstance(cases,list) and 0<len(cases)<=64)
    seen=set()
    for case in cases:
        allowed={'id','expect','max_tokens','logprobs','image_data','prompt'} if live else {
            'id','expect','observed','logprobs'}
        require(set(case)<=allowed and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}',case['id'])
                and case['id'] not in seen and type(case.get('logprobs',False)) is bool)
        seen.add(case['id'])
        exp=case['expect']
        require(isinstance(exp,dict) and exp.keys()<={'equals','contains','finish','tokens','allow_repetition'})
        if 'equals' in exp:
            require(text(exp['equals']) and 'contains' not in exp)
        if 'contains' in exp:
            terms=exp['contains']
            require(isinstance(terms,list) and terms and all(text(t) for t in terms))
        if 'finish' in exp:
            require(text(exp['finish']))
        if 'tokens' in exp:
            require(type(exp['tokens']) is int and exp['tokens']>0)
        require(type(exp.get('allow_repetition',False)) is bool)
        if live:
            require(text(case['prompt']) and type(case['max_tokens']) is int and 1<=case['max_tokens']<=4096)
            if 'image_data' in case:
                source=case['image_data']
                require(isinstance(source,str) and len(source)<5*1024**2)
                kind,encoded=source.split(',',1)
                raw=base64.b64decode(encoded,validate=True)
                require((kind=='data:image/png;base64' and raw.startswith(b'\x89PNG\r\n\x1a\n')) or
                        (kind=='data:image/jpeg;base64' and raw.startswith(b'\xff\xd8\xff')))
        else:
            observed=case['observed']
            require(isinstance(observed,dict) and observed.keys()<={
                'http','content','finish','tokens','logprobs_ok','request_ok'})
            if 'http' in observed:
                require(type(observed['http']) is int and 100<=observed['http']<=599)
            for field in ('logprobs_ok','request_ok'):
                require(field not in observed or type(observed[field]) is bool)
            if 'tokens' in observed:
                require(type(observed['tokens']) is int and observed['tokens']>=0)
            for field in ('content','finish'):
                require(field not in observed or isinstance(observed[field],str))
    if not live:
        require(all(type(suite[k]) is bool or suite[k] is None for k in ('ready','alive')))


def assess(case,response):
    exp=case['expect']
    bad=[]
    missing=[]
    if 'http' in response:
        if not 200<=response['http']<300:
            bad.append('http_error')
    elif 'request_ok' not in response:
        missing.append('response_status')
    if response.get('request_ok') is False:
        bad.append('request_failed')
    value=response.get('content')
    if value is None:
        missing.append('content')
    elif not text(value):
        bad.append('empty_or_invalid_content')
    else:
        if 'equals' in exp:
            if value.strip()!=exp['equals'].strip():
                bad.append('semantic_mismatch')
        elif 'contains' in exp:
            if not all(term in value for term in exp['contains']):
                bad.append('semantic_mismatch')
        else:
            missing.append('semantic_oracle')
        # A repeat is a symptom. Explicitly expected repeats are valid.
        if (not exp.get('allow_repetition') and value.strip()!=exp.get('equals','').strip()
                and re.search(r'(\S)\1{15,}',value)):
            missing.append('review_repetition')
    for k in ('finish','tokens'):
        if k in exp and response.get(k)!=exp[k]:
            (bad if k in response else missing).append(k)
    if case.get('logprobs') and response.get('logprobs_ok') is not True:
        (bad if response.get('logprobs_ok') is False else missing).append('logprobs')
    return dict(id=case['id'],status='failed' if bad else 'review' if missing else 'passed',
                http=response.get('http'),failed=bad,review=missing)


def request(base,path,token,timeout,payload=None):
    client=http.client.HTTPSConnection if base.scheme=='https' else http.client.HTTPConnection
    conn=client(base.hostname,base.port,timeout=timeout)
    try:
        headers={'Accept':'application/json','Content-Type':'application/json'}
        if token:
            headers['Authorization']='Bearer '+token
        raw=None if payload is None else json.dumps(payload,ensure_ascii=False).encode('utf8')
        conn.request('GET' if raw is None else 'POST','/v1/'+path,raw,headers)
        res=conn.getresponse()
        value=res.read(4*1024*1024+1)
        if not 200<=res.status<300 or len(value)>4*1024*1024:
            return res.status,{}
        doc=json.loads(value,object_pairs_hook=unique)
        return res.status,doc if isinstance(doc,dict) else {}
    except (OSError,ValueError,http.client.HTTPException,RecursionError):
        return None,{}
    finally:
        conn.close()


def run(suite,base=None,model=None,token=None,timeout=20,jobs=1):
    live=base is not None
    validate(suite,live)
    require(type(jobs) is int and 1<=jobs<=4 and type(timeout) is int and 1<=timeout<=180)
    if live:
        address=urlsplit(base)
        require(address.scheme in ('https','http') and address.hostname and not address.username
                and not address.password and not address.query and not address.fragment
                and address.path.rstrip('/') in ('','/v1') and text(model))
        def reachable():
            status,body=request(address,'models',token,timeout)
            items=body.get('data')
            return status==200 and isinstance(items,list) and any(isinstance(row,dict)
                      and row.get('id')==model for row in items)
        def ask(case):
            prompt=case['prompt']
            if 'image_data' in case:
                prompt=[dict(type='text',text=prompt),dict(type='image_url',image_url={'url':case['image_data']})]
            body=dict(model=model,temperature=0,max_tokens=case['max_tokens'],
                      messages=[dict(role='user',content=prompt)])
            if case.get('logprobs'):
                body['logprobs']=True
            status,doc=request(address,'chat/completions',token,timeout,body)
            obs={'request_ok':False} if status is None else {'http':status}
            try:
                choice=doc['choices'][0]
                require(isinstance(choice,dict) and isinstance(choice['message'],dict))
                obs['content']=choice['message'].get('content') or ''
                obs['finish']=choice.get('finish_reason')
                obs['tokens']=(doc.get('usage') or {}).get('completion_tokens')
                if case.get('logprobs'):
                    lp=(choice.get('logprobs') or {}).get('content')
                    obs['logprobs_ok']=isinstance(lp,list) and bool(lp) and all(
                        isinstance(entry,dict) and isinstance(entry.get('token'),str)
                        and type(entry.get('logprob')) in (int,float) and math.isfinite(entry['logprob'])
                        for entry in lp)
            except (AttributeError,ValueError,KeyError,IndexError,TypeError,OverflowError):
                if status is not None and 200<=status<300:
                    obs['request_ok']=False
            return assess(case,obs)
        ready=reachable()
        with ThreadPoolExecutor(max_workers=jobs) as pool:
            checks=list(pool.map(ask,suite['cases'])) if ready else []
        alive=reachable() if ready else None
    else:
        ready,alive=suite['ready'],suite['alive']
        checks=[assess(c,c['observed']) for c in suite['cases']]
    states={c['status'] for c in checks}
    status=('failed' if ready is False or alive is False or 'failed' in states
            else 'review' if None in (ready,alive) or 'review' in states else 'passed')
    return dict(schema='service-check/1',mode='live' if live else 'replay',
                ready=ready,alive=alive,checks=checks,status=status)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('input',type=Path)
    p.add_argument('--execute',action='store_true')
    p.add_argument('--base-url')
    p.add_argument('--model')
    p.add_argument('--key-env',help='environment variable name for this authorized endpoint only')
    p.add_argument('--timeout',type=int,default=20)
    p.add_argument('--jobs',type=int,default=1)
    a=p.parse_args()
    try:
        require(a.input.is_file() and a.input.stat().st_size<=16*1024**2)
        require((a.execute and a.base_url and a.model) or
                (not a.execute and not a.base_url and not a.model and not a.key_env))
        key=os.environ[a.key_env] if a.key_env else None
        if key:
            require(urlsplit(a.base_url).scheme=='https' or
                    urlsplit(a.base_url).hostname in ('localhost','127.0.0.1','::1'))
        data=json.loads(a.input.read_text(encoding='utf-8-sig'),object_pairs_hook=unique)
        result=run(data,a.base_url,a.model,key,a.timeout,a.jobs)
    except (OSError,TypeError,KeyError,AttributeError,ValueError,OverflowError,RecursionError):
        p.error('check the suite, explicit service address, model and authorization')
    print(json.dumps(result,allow_nan=False))
    return 0 if result['status']=='passed' else 1


if __name__=='__main__':
    raise SystemExit(main())
