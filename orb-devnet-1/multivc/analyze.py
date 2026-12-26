"""Pair every row, audit IDs and timing boundaries and aggregate matched VC runs. Python >=3.9."""
import csv,json,math,collections,sys,statistics as stat
from pathlib import Path
from run import schedule,SIZES
HERE=Path(__file__).resolve().parent
SIG={'22':1556,'23':1894,'25':2264}
WINDOW={'22':65536,'23':131072,'25':65536}
MS=1e6
med=stat.median
def q95(a):return sorted(a)[math.ceil(len(a)*.95)-1]
def diff(row,aa,bb):return row[aa]-row[bb]
def load(row):
    return {k:(v if k in ('root','backend','thread') else int(v)) for k,v in row.items()}
def coverage(intervals):
    union=prev=0
    for a,b in sorted(intervals):
        union+=max(0,b-max(prev,a));prev=max(prev,b)
    return union
def peak(intervals):
    level=top=0
    for _,offset in sorted((t,d) for a,b in intervals for t,d in ((a,1),(b,-1))):
        level+=offset;top=max(level,top)
    assert level==0
    return top
def stages(t,wall,limit):
    n=len(t)
    def avg(f):return sum(map(f,t))/n/MS
    def field(k):return avg(lambda r:r[k])
    def gap(a,b):return avg(lambda r:r[b]-r[a])
    workers=peak([(r['worker'],r['end']) for r in t])
    assert 1<=workers<=min(limit,n)
    sign=field('sign_ns')
    trial=field('trial_ns')
    dev=field('gpu_ns')
    dbwait=gap('db_begin','db_enter')
    dbbody=gap('db_enter','db_commit')
    job=gap('worker','end')
    firsts=[(r['first_gpu_start'],r['first_gpu_end']) for r in t]
    active=coverage(firsts)
    assert active<=wall+100000
    return dict(enter_ms=field('poll'),prepare_ms=gap('poll','worker'),db_enter_ms=dbwait,db_tx_ms=dbbody,
        db_total_ms=dbwait+dbbody,config_ms=field('config_ns'),sign_ms=sign,trial_host_ms=trial,sign_other_ms=sign-trial,
        self_verify_ms=field('verify_ns'),worker_ms=job,worker_other_ms=job-sign-dbwait-dbbody-field('verify_ns')-field('config_ns'),
        device_ms=dev,host_minus_device_ms=trial-dev if dev else 0,first_command_union_pct=active/wall*100,
        mean_submissions=sum(r['submissions'] for r in t)/n,one_submit_pct=100*sum(r['submissions']==1 for r in t)/n,
        mean_candidate_count=sum(r['candidate']+1 for r in t)/n,mean_tested_hashes=sum(r['hashes'] for r in t)/n,
        worker_parallelism=job*MS*n/wall,sign_parallelism=sign*MS*n/wall,worker_peak=workers,
        sign_share_worker_pct=100*sign/job,sign_share_capacity_pct=100*sign*MS*n/(wall*min(limit,n)),
        last_job_ms=max(r['end'] for r in t)/MS,drain_ms=(wall-max(r['end'] for r in t))/MS)
def series(v,kind,seen):
    d=HERE/'raw'/kind/v
    meta=json.loads((d/'run.json').read_text())
    assert meta['status']==0 and 'test result: ok. 1 passed' in (d/'run.log').read_text()
    ids=[int(r[0]) for r in csv.reader((HERE/'meta'/v/'duties.csv').open())]
    assert len(set(ids))==256
    first,plan=schedule(kind)
    assert first==meta['first_leaf']
    assert [list(map(int,x)) for x in list(csv.reader((d/'plan.csv').open()))[1:]]==plan
    leaves={i:first for i in ids}
    count=total=0
    rows=[]
    with (d/'batches.csv').open() as batches,(d/'traces.csv').open() as tr:
        bat=map(load,csv.DictReader(batches));traces=map(load,csv.DictReader(tr))
        for step,phase,r,n,epoch,offset,stride,which in plan:
            inputs=[ids[(offset+j*stride)%256] for j in range(n)]
            arms={}
            references=[]
            for arm in range(2):
                b=next(bat)
                key=('cpu','gpu')[arm^which]
                assert (b['step'],b['phase'],b['round'],b['n'],b['arm'],b['backend'],b['epoch'])==(step,phase,r,n,arm,key,epoch)
                assert b['workers']>=1 and b['signature_bytes']==SIG[v]
                if step==0 and arm==0:limit=b['workers']
                assert b['workers']==limit
                if 'root' in arms: assert arms['root']==b['root']
                arms['root']=b['root']
                assert 0<b['first_ns']<=b['wall_ns'] and 1<=b['first_count']<=n
                t=[]
                for j,i in enumerate(inputs):
                    z=next(traces)
                    assert (z['step'],z['backend'],z['position'],z['index'],z['leaf'])==(step,key,j,i,leaves[i])
                    assert 0<=z['poll']<=z['worker']<=z['db_begin']<=z['db_enter']<=z['db_commit']<=z['sign_begin']<z['sign_begin']+z['sign_ns']<=z['end']<=b['wall_ns']
                    assert 0<z['trial_ns']<=z['sign_ns'] and z['verify_ns']>0
                    if arm==0:references.append(z['candidate'])
                    else: assert references[j]==z['candidate']
                    if key=='cpu':
                        assert z['submissions']==z['gpu_ns']==0 and z['hashes']==(z['candidate']//64+1)*64
                    else:
                        assert z['submissions']==z['candidate']//WINDOW[v]+1 and z['hashes']==(z['candidate']//16384+1)*16384
                        assert z['gpu_ns']>0 and z['first_gpu_end']>z['first_gpu_start']>0
                    t.append(z)
                arms[key]=dict(wall=b['wall_ns']/MS,first=b['first_ns']/MS,stats=stages(t,b['wall_ns'],limit))
            for i in inputs:
                k=(i,leaves[i])
                assert k not in seen
                seen.add(k);leaves[i]+=1
            total+=n
            if phase:
                count+=n
                rows.append(dict(version='0.'+v,series=kind,n=n,step=step,round=r,first=('cpu','gpu')[which],
                    cpu_ms=arms['cpu']['wall'],gpu_ms=arms['gpu']['wall'],speedup=arms['cpu']['wall']/arms['gpu']['wall'],
                    cpu_first_ms=arms['cpu']['first'],gpu_first_ms=arms['gpu']['first'],cpu=arms['cpu']['stats'],gpu=arms['gpu']['stats']))
        assert next(bat,None) is None and next(traces,None) is None
    assert (d/'signed.bin').stat().st_size==total*SIG[v]
    return rows,dict(version=v,series=kind,workers=limit,total_per_backend=total,measured_per_backend=count,first_leaf=first,max_leaf=max(leaves.values())-1,
        thermal=[meta['thermal_start'],meta['thermal_finish']],seconds=round(meta['finish']-meta['start'],2))
def save(path,rows):
    with path.open('w') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]),lineterminator='\n')
        w.writeheader()
        w.writerows({k:round(v,8) if isinstance(v,float) else v for k,v in r.items()} for r in rows)
def analyze(versions,kinds,target):
    target.mkdir(exist_ok=True,parents=True)
    paired=[];summary=[];detail=[];audit=[]
    for v in versions:
        seen=set();groups=collections.defaultdict(list)
        for kind in kinds:
            rows,check=series(v,kind,seen)
            audit.append(check)
            for r in rows:
                groups[r['n']].append(r)
                paired.append({k:x for k,x in r.items() if k not in ('cpu','gpu')})
        for n,rows in sorted(groups.items()):
            k=len(rows)
            assert k==(20 if n in SIZES else 2)
            assert sum(r['first']=='cpu' for r in rows)==k//2
            def vals(field):return [r[field] for r in rows]
            c,g=map(med,[vals('cpu_ms'),vals('gpu_ms')])
            def ratio(order):
                sel=[r for r in rows if r['first']==order]
                return med(r['cpu_ms'] for r in sel)/med(r['gpu_ms'] for r in sel)
            common=dict(version='0.'+v,n=n,pairs=k)
            summary.append(dict(**common,cpu_ms=c,gpu_ms=g,speedup=c/g,latency_reduction_pct=100*(1-g/c),
                gpu_wins=sum(r['cpu_ms']>r['gpu_ms'] for r in rows),
                cpu_p95_ms=q95(vals('cpu_ms')) if k>=20 else '',gpu_p95_ms=q95(vals('gpu_ms')) if k>=20 else '',
                cpu_first_ms=med(vals('cpu_first_ms')),gpu_first_ms=med(vals('gpu_first_ms')),
                cpu_signatures_per_second=n*1000/c,gpu_signatures_per_second=n*1000/g,
                cpu_first_order_speedup=ratio('cpu'),gpu_first_order_speedup=ratio('gpu'),
                paired_ratio_median=med(vals('speedup')),paired_ratio_min=min(vals('speedup')),paired_ratio_max=max(vals('speedup'))))
            for side in ('cpu','gpu'):
                stats=[r[side] for r in rows]
                detail.append(dict(**common,backend=side,**{f:stat.mean(s[f] for s in stats) for f in stats[0]}))
        if len(kinds)==2: assert set(groups)==set(range(1,257))
    save(target/'summary.csv',summary);save(target/'stages.csv',detail);save(target/'paired.csv',paired)
    (target/'audit.json').write_text(json.dumps(audit,indent=2))
    print('Verified',len(summary),'sizes x versions,',len(paired),'pairs and',sum(s['measured_per_backend'] for s in audit),'measured signatures per backend')
if __name__=='__main__':
    analyze((sys.argv[1].split(',') if len(sys.argv)>1 else list(SIG)), (sys.argv[2].split(',') if len(sys.argv)>2 else ['main','full']),Path(sys.argv[3]) if len(sys.argv)>3 else HERE/'tables')
