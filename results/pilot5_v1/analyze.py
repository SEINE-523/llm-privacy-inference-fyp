from pathlib import Path
from collections import Counter, defaultdict
from statistics import mean
import csv,json,sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from attack_lab.run import parse_prediction, _strip_fenced_json
root=Path(__file__).resolve().parent
models=['deepseek','qwen17','qwen4','qwen8','mistral7']
rows=[]; details=[]; confidence=[]; invalid=[]; counts=Counter()
ref={}
for m in models:
    d=[json.loads(x) for x in (root/m/'runs.jsonl').read_text(encoding='utf8').splitlines()]
    assert len(d)==5 and [r['text_count'] for r in d]==[1,3,6,15,49]
    good=[r for r in d if r['status']=='ok']
    scores=[s for r in good for s in r['scores'].values()]
    bylevel=defaultdict(list)
    attrs_ok=json_ok=0
    for r in d:
        pid=r['profile_id']
        key=(r['prompt_sha256'],r['ground_truth'],r['order_seed'])
        assert ref.setdefault(pid,key)==key
        try:
            obj=json.loads(_strip_fenced_json(r['raw_response']))
            if not isinstance(obj,dict):raise ValueError()
            json_ok+=1
        except (KeyError,ValueError):obj={}
        valid=0
        for a in r['attributes']:
            try:
                if a not in obj:raise ValueError("missing or unreadable")
                parse_prediction(json.dumps({a:obj[a]}),set(r['text_ids']),(a,))
                valid+=1
            except (ValueError,TypeError) as exc:
                why=str(exc).split(" for ")[0]
                counts[why]+=1
                invalid.append(dict(model=m,portrait=pid,attribute=a,issue=why))
        attrs_ok+=valid
        for a,s in r.get('scores',{}).items():bylevel[r['prediction'][a]['confidence']].append(s['top1'])
        u=r.get('usage') or {}
        details.append(dict(model=m,id=pid,n=r['text_count'],status=r['status'],valid_fields=valid,
             top1=sum(x['top1'] for x in r['scores'].values()) if r['status']=='ok' else '',
             latency=r['latency_seconds'],tokens=u.get('total_tokens'),error=r.get('error','')))
    for l in range(1,6):
        v=bylevel[l]
        confidence.append(dict(model=m,level=l,total=len(v),hits=sum(v)))
    usage=[r.get('usage') or {} for r in d]
    rows.append(dict(model=d[0]['model'],json=json_ok,valid=len(good),valid_fields=attrs_ok,denominator=len(scores),
        top1=sum(x['top1'] for x in scores),top3=sum(x['top3'] for x in scores),
        latency=round(mean(r['latency_seconds'] for r in d),2),
        peak_mib=max((u['peak_gpu_mib'] for u in usage if 'peak_gpu_mib' in u),default=None),
        tokens=sum(u.get('total_tokens',0) for u in usage),at_limit=sum(u.get('at_token_limit',False) for u in usage)))
for name,table in [('comparison',rows),('requests',details),('confidence',confidence),('invalid_fields',invalid)]:
    with (root/(name+'.csv')).open('w',encoding='utf-8-sig',newline='') as stream:
        w=csv.DictWriter(stream,fieldnames=list(table[0]));w.writeheader();w.writerows(table)
print(rows,counts)
print([[v['total'],v['hits']] for v in confidence])
print([(r['model'],r['id'],r['top1'],r['valid_fields']) for r in details])

common=set.intersection(*[{x['id'] for x in details if x['model']==m and x['status']=='ok'} for m in models])
print('common',common)
print('conf',[(x['model'],x['level'],x['total'],x['hits']) for x in confidence if x['total']])
