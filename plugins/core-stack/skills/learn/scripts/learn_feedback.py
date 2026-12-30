"""Join verified archive receipts and explicitly recorded skill adoptions to later reviews."""
from contextlib import closing
from pathlib import Path
import argparse
import json
import sqlite3
import time

from learn_input import require, rsi, readonly


def record(folder,target,package,pin,review,state):
    from learn_archive import checked_bundle
    import release
    from trial import sha
    target=target.resolve(strict=True)
    package=package.resolve(strict=True)
    bundle=checked_bundle(folder)
    status=release.switch(package,target,pin,'status')
    require(status['state'] in ('before','after') and not status['pending'],'unverified or interrupted release')
    manifest=rsi.read(package/'manifest.json')
    proof=manifest['proof']
    require(sha(review)==proof['inputs']['review'],'review digest mismatch')
    result=rsi.read(review)
    skill=result['skill']
    require(skill==proof['skill']==target.name and result['schema']=='skill-decisions/0.2',
            'wrong release producer')
    applied={uid for i,pr in enumerate(result['proposals'],1) if str(i) in proof['selected']
             for uid in pr['ids']}
    selected=[p for p in bundle['skills'] if p['skill']==skill and p['id'] in applied]
    require(applied and {p['id'] for p in selected}==applied,'unrelated proposal IDs')
    action='adopted' if status['state']=='after' else 'rolled_back'
    directory=state/'learn'
    directory.mkdir(parents=True,exist_ok=True,mode=0o700)
    with closing(sqlite3.connect(directory/'feedback.sqlite3')) as db,db:
        db.execute("""CREATE TABLE IF NOT EXISTS decisions(
            skill TEXT,item TEXT,task TEXT,version TEXT,pin TEXT,action TEXT,at INTEGER)""")
        db.execute("""CREATE TABLE IF NOT EXISTS releases(
            skill TEXT,item TEXT,version TEXT,pin TEXT,old_rev TEXT,new_rev TEXT,
            PRIMARY KEY(skill,item,pin))""")
        db.execute("""CREATE TABLE IF NOT EXISTS merged_items(
            skill TEXT,member TEXT,task TEXT,combined TEXT,pin TEXT,
            PRIMARY KEY(skill,member,task,pin))""")
        db.execute('BEGIN IMMEDIATE')
        count=0
        for item in selected:
            for member in item.get('members',[]):
                require(member['tasks'] and set(member['tasks'])<=set(item['tasks']),'invalid merged task')
                db.executemany('INSERT OR IGNORE INTO merged_items VALUES(?,?,?,?,?)',
                    [(skill,member['id'],t,item['id'],pin) for t in member['tasks']])
            db.execute('INSERT OR IGNORE INTO releases VALUES(?,?,?,?,?,?)',
                       (skill,item['id'],manifest['version'],pin,manifest['before'],manifest['after']))
            for task in item['tasks']:
                key=(skill,item['id'],task)
                last=db.execute("""SELECT action,pin FROM decisions WHERE skill=? AND item=? AND task=?
                                  ORDER BY rowid DESC LIMIT 1""",key).fetchone()
                if last==(action,pin):
                    continue
                if action=='rolled_back':
                    require(last==('adopted',pin),'cannot record rollback without adoption')
                db.execute("INSERT INTO decisions VALUES(?,?,?,?,?,?,?)",
                           (*key,manifest['version'],pin,action,int(time.time())))
                count+=1
    return dict(skill=skill,version=manifest['version'],status=action,items=len(selected),new_records=count)


def annotate(result,state):
    """Receipts record past outcomes, not present truth. Do not hide unrelated new tasks."""
    root=state/'learn'
    archived=root/'archive.sqlite3'
    if archived.is_file() and result['knowledge']:
        with closing(readonly(archived)) as db:
            backed=db.execute("SELECT 1 FROM sqlite_schema WHERE name='space_receipts'").fetchone()
            for item in result['knowledge']:
                row=db.execute("""SELECT status,url,revision,pin FROM journal
                    WHERE item=? AND state='indexed' ORDER BY rowid DESC LIMIT 1""",(item['id'],)).fetchone()
                if row:
                    item['archive']=dict(status=row[0],url=row[1],revision=row[2])
                    if backed:
                        receipt=db.execute("SELECT seq FROM space_receipts WHERE pin=? AND revision=?",
                                           (row[3],row[2])).fetchone()
                        if receipt:item['archive']['backup_seq']=receipt[0]
    recorded=[]
    decisions=root/'feedback.sqlite3'
    if decisions.is_file() and (result['skills'] or result['deferred']):
        active=[]
        with closing(readonly(decisions)) as db:
            merged=db.execute("SELECT 1 FROM sqlite_schema WHERE name='merged_items'").fetchone()
            for p in result['skills']+result['deferred']:
                events={}
                for task in p['tasks']:
                    where='d.item=:item'
                    if merged:
                        where+=''' OR EXISTS(SELECT 1 FROM merged_items m WHERE m.skill=d.skill
                            AND m.task=d.task AND m.member=:item AND m.combined=d.item AND m.pin=d.pin)'''
                    row=db.execute('SELECT d.action,d.version FROM decisions d WHERE d.skill=:skill '
                                   'AND d.task=:task AND ('+where+') ORDER BY d.rowid DESC LIMIT 1',
                                   dict(skill=p['skill'],item=p['id'],task=task)).fetchone()
                    if row:
                        events[task]=dict(status=row[0],version=row[1])
                if events:
                    p['feedback']=events
                if len(events)==len(p['tasks']) and all(v['status']=='adopted' for v in events.values()):
                    recorded.append(p)
                else:
                    active.append(p)
        result['skills'],result['deferred']=active[:3],active[3:]
        result['counts'].update(skills=len(result['skills']),deferred=len(result['deferred']))
    if recorded:
        result['adopted']=recorded
    result['counts'].update(adopted=len(recorded),archived=sum('archive' in item for item in result['knowledge']))
    return result


def main(argv):
    p=argparse.ArgumentParser(description=__doc__)
    for arg in ('bundle','target','package','review'):
        p.add_argument('--'+arg,required=True,type=Path)
    p.add_argument('--pin',required=True)
    p.add_argument('--state',type=Path,default=Path.home()/'.codex/rsi-state')
    p.add_argument('--record',required=True,action='store_true')
    a=p.parse_args(argv)
    result=record(a.bundle,a.target,a.package,a.pin,a.review,a.state)
    print(json.dumps(result,ensure_ascii=False))
    return 0
