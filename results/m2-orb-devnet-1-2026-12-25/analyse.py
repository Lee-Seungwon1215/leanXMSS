"""Recompute descriptive statistics from raw paired trial records (Python 3.9+)."""
import csv, math, hashlib, json, random, statistics as st
from pathlib import Path
base=Path(__file__).resolve().parent
data=base/'data'
out=base/'tables'
out.mkdir(exist_ok=True)
versions=['22','23','25']
read=lambda p:list(csv.DictReader(p.open()))
def write(name,rows):
    with (out/name).open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=rows[0].keys())
        w.writeheader()
        w.writerows(rows)
def percentile(x,q):
    return sorted(x)[math.ceil(len(x)*q/100)-1]
def stats(v,experiment,metric,c,g):
    assert len(c)>0 and len(c)==len(g)
    row=dict(version='0.'+v,experiment=experiment,metric=metric,n_per_backend=len(c))
    for k,z in [('cpu',c),('gpu',g)]:
        vals=[a/1e6 for a in z]
        row.update({k+'_p50_ms':st.median(vals),k+'_p95_ms':percentile(vals,95),k+'_p99_ms':percentile(vals,99),k+'_max_ms':max(vals)})
    speed=st.median(c)/st.median(g)
    row.update(ratio_p50=speed,cut_pct=100*(1-1/speed),ratio_p95=percentile(c,95)/percentile(g,95))
    results.append(row)
    return row
def bootstrap(rows):
    # Marginal uncertainty from paired timings for this fixed fixture only.
    rng=random.Random(655366)
    logs=[math.log(int(a['cpu_ns'])/int(a['gpu_wall_ns'])) for a in rows]
    trials=sorted(math.exp(st.median(rng.choices(logs,k=len(logs)))) for _ in range(4000))
    return math.exp(st.median(logs)),percentile(trials,2.5),percentile(trials,97.5)
results=[]; ratios=[]; cold=[]; checks=[]
for v in versions:
    a=data/('v'+v)
    d=data/('slot'+v)
    row=json.loads((d/'genesis.json').read_text())
    assert [row[k] for k in ('validators','core','orbit','assigned_core','assigned_orbit')]==['16000','7168','1024','224','32']
    h=json.loads((base/'log'/f'reference{v}.json').read_text())
    assert h['unique_inputs_resigned']==416 and h['vc_verified']=={'cpu':416,'gpu':416} and h['kat_passed'] and h['wrong_message_rejected']==832
    assert json.loads((base/'log'/f'refslot{v}.json').read_text())['official_cpu_byte_exact']==256
    for label,path in [('vc',a),('slot',d)]:
        trials={b:[read(p) for p in sorted(path.glob('*-'+b+'.csv'))] for b in ['cpu','gpu']}
        assert all(len(g)==(4 if label=='vc' else 2) for g in trials.values())
        calls={b:[x for run in trials[b] for x in run if x.get('phase')!='warm'] for b in trials}
        assert len(calls['cpu'])==len(calls['gpu'])==(384 if label=='vc' else 512)
        for x,y in zip(calls['cpu'],calls['gpu']):
            for k in ['leaf','signature']+(['index','pk','root','committee'] if label=='slot' else ['key_id','signing_root','pubkey']):
                assert x[k]==y[k]
            assert int(y['gpu_ns'])>0 and int(y['submissions'])>0 and int(x['gpu_ns'])==0
        for metric in ['vc_ns','sign_ns','db_ns','self_verify_ns']:
            stats(v,label,metric,*[[int(x[metric]) for x in calls[b]] for b in ['cpu','gpu']])
        for b,runs in trials.items():
            for i,run in enumerate(runs):
                cold.append(dict(version='0.'+v,experiment=label,backend=b,run=i,
                      first_vc_ms=int(run[0]['vc_ns'])/1e6,first_sign_ms=int(run[0]['sign_ns'])/1e6,
                      rest_vc_p50_ms=st.median(int(x['vc_ns']) for x in run[1:] if x.get('phase')!='warm')/1e6))
    for folder,mode in [('replay','serial'),('parallel','rayon8')]:
        raw=read(d/folder/'raw.csv')
        if mode=='rayon8':assert 'ORB_RAYON threads=8' in (d/folder/'replay.log').read_text()
        for n in ([1,256] if mode=='serial' else [256]):
            rows=[x for x in raw if x['batch']==str(n) and x['phase']=='measure']
            assert len(rows)==80 and sum(x['order']=='AB' for x in rows)==40
            assert all(int(x['gpu_rows'])==n and int(x['gpu_ns'])>0 for x in rows)
            r=stats(v,'slot_verify_'+mode,str(n),*[list(map(lambda x:int(x[k]),rows)) for k in ('cpu_ns','gpu_wall_ns')])
            med,lo,hi=bootstrap(rows)
            ratios.append(dict(version='0.'+v,cpu=mode,batch=n,ratio_of_medians=r['ratio_p50'],
                        paired_geometric_median=med,conditional_ci95_lo=lo,conditional_ci95_hi=hi,
                        gpu_wins=sum(int(x['gpu_wall_ns'])<int(x['cpu_ns']) for x in rows)))
    net=read(data/'pair'/v/'votes.csv')
    assert len(net)==16
    for m in ['vc_ns','verify_ns','verify_to_pool_ns','sign_to_ack_ns']:
        stats(v,'local_net',m,*[[int(x[m]) for x in net if x['backend']==b] for b in ('cpu','gpu')])
    checks.append(dict(version='0.'+v,vc_reproduced=416,slot_reproduced=256,net_included=len(net),
                       net_duties=len({x['attester'] for x in net}),slot_core=row['assigned_core'],slot_orbit=row['assigned_orbit']))
write('metrics.csv',results); write('paired.csv',ratios); write('first.csv',cold);write('checks.csv',checks)
for r in results:
    if r['metric'] in ('vc_ns','sign_ns','1','256','verify_ns','sign_to_ack_ns'):
        print(f"{r['version']} {r['experiment']} {r['metric']} {r['cpu_p50_ms']:.4f} {r['gpu_p50_ms']:.4f} {r['ratio_p50']:.3f}x")
