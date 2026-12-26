"""Audit Lighthouse four-arm cache records and produce unrounded paired statistics."""
import csv, json, math, hashlib, collections, sys
from pathlib import Path
from statistics import median, mean
from run import schedule, LABELS, ORDERS, SIZES
HERE = Path(__file__).resolve().parent
SIG = {'22':1556, '23':1894, '25':2264}
WINDOW = {'22':65536, '23':131072, '25':65536}
KIND = {0:'warmup',1:'hit',2:'hit',3:'refill'}
MS = 1_000_000

def parse(r):
    return {k:(v if k in ('root','backend','thread') else int(v)) for k,v in r.items()}

def rows(path):
    with path.open(newline='') as f:
        for item in csv.DictReader(f):
            yield parse(item)

def check_traces(t,wall,limit):
    n=len(t)
    def avg(f):return sum(map(f,t))/n/MS
    def field(k):return avg(lambda r:r[k])
    def gap(a,b):return avg(lambda r:r[b]-r[a])
    job=gap('worker','end')
    sign=field('sign_ns')
    trial=field('trial_ns')
    gpu=field('gpu_ns')
    db=gap('db_begin','db_commit')
    level=peak=0
    for _,delta in sorted((r[k],d) for r in t for k,d in [('worker',1),('end',-1)]):
        level+=delta
        peak=max(peak,level)
    assert level==0 and 0<peak<=min(limit,n)
    return dict(enter_ms=field('poll'),prepare_ms=gap('poll','worker'),db_wait_ms=gap('db_begin','db_enter'),
      db_write_ms=gap('db_enter','db_commit'),db_ms=db,sign_ms=sign,trial_host_ms=trial,
      other_sign_ms=sign-trial,verify_ms=field('verify_ns'),job_ms=job,metal_ms=gpu,
      trial_host_other_ms=trial-gpu if gpu else 0,mean_submissions=sum(z['submissions'] for z in t)/n,
      mean_candidates=sum(z['candidate']+1 for z in t)/n,mean_trial_hashes=sum(z['hashes'] for z in t)/n,
      job_parallelism=job*MS*n/wall,worker_peak=peak,
      sign_pct=100*sign/job,db_pct=100*db/job,verify_pct=100*field('verify_ns')/job,
      hit_pct=100*sum(z['cache_status']==2 for z in t)/n,miss_pct=100*sum(z['cache_status']==1 for z in t)/n)

def series(v,kind,seen):
    d=HERE/'raw'/kind/v
    info=json.loads((d/'run.json').read_text())
    assert info['status']==0 and 'test result: ok. 1 passed' in (d/'run.log').read_text()
    ids=[int(r[0]) for r in csv.reader((HERE/'meta'/v/'duties.csv').open())]
    assert len(set(ids))==256
    first,plan=schedule(kind)
    assert first==info['first_leaf']
    assert [list(map(int,x)) for x in list(csv.reader((d/'plan.csv').open()))[1:]]==plan
    leaves={i:first for i in ids}
    counts=collections.Counter()
    cachecounts=collections.Counter()
    batches=rows(d/'batches.csv')
    trace=rows(d/'traces.csv')
    results=[]
    for step,phase,r,n,epoch,offset,stride,*order in plan:
        assert sorted(order)==[0,1,2,3]
        inputs=[ids[(offset+j*stride)%256] for j in range(n)]
        assert len(set(inputs))==n
        arms={}
        refs=[]
        root=None
        for arm,k in enumerate(order):
            key=LABELS[k]
            b=next(batches)
            assert (b['step'],b['phase'],b['round'],b['n'],b['arm'],b['backend'],b['epoch'])==(step,phase,r,n,arm,key,epoch)
            if step==0 and arm==0:limit=b['workers']
            assert limit==b['workers'] and b['signature_bytes']==SIG[v]
            if root is not None:assert root==b['root']
            root=b['root']
            assert 0<b['first_ns']<=b['wall_ns'] and 1<=b['first_count']<=n
            expected=0 if k<2 else 1 if (step==0 or phase==3) else 2
            t=[]
            for j,i in enumerate(inputs):
                z=next(trace)
                assert (z['step'],z['backend'],z['position'],z['index'],z['leaf'])==(step,key,j,i,leaves[i])
                assert 0<=z['poll']<=z['worker']<=z['db_begin']<=z['db_enter']<=z['db_commit']<=z['sign_begin']<z['sign_begin']+z['sign_ns']<=z['end']<=b['wall_ns']
                assert 0<z['trial_ns']<=z['sign_ns'] and z['verify_ns']>0
                if arm==0:refs.append(z['candidate'])
                else:assert refs[j]==z['candidate']
                assert z['cache_status']==expected
                cachecounts[key+'_'+('off','miss','hit')[expected]]+=1
                if k%2==0:
                    assert z['submissions']==z['gpu_ns']==z['bundled']==z['leaf_count']==0
                    assert z['hashes']==(z['candidate']//64+1)*64
                else:
                    assert z['submissions']==z['candidate']//WINDOW[v]+1
                    assert z['hashes']==(z['candidate']//16384+1)*16384 and z['gpu_ns']>0
                    if expected==2:
                        assert z['bundled']==z['leaf_count']==z['first_gpu_start']==z['first_gpu_end']==0
                    else:
                        assert z['bundled']==1 and z['leaf_count']==1024 and z['first_gpu_end']>z['first_gpu_start']>0
                t.append(z)
            arms[key]=dict(wall=b['wall_ns']/MS,first=b['first_ns']/MS,stats=check_traces(t,b['wall_ns'],limit))
        for i in inputs:
            assert (i,leaves[i]) not in seen
            seen.add((i,leaves[i]));leaves[i]+=1
        counts[KIND[phase]]+=n
        record=dict(version='0.'+v,series=kind,condition=KIND[phase],n=n,step=step,round=r,
                    order=''.join(str(k) for k in order))
        for key,x in arms.items():
            record[key+'_ms']=x['wall']
            record[key+'_first_ms']=x['first']
        record['stages']={k:x['stats'] for k,x in arms.items()}
        if phase:results.append(record)
    assert next(batches,None) is None and next(trace,None) is None
    assert (d/'signed.bin').stat().st_size==sum(counts.values())*SIG[v]
    return results,dict(version=v,series=kind,workers=limit,signatures_per_arm=dict(counts),
        first_leaf=first,last_leaf=max(leaves.values())-1,thermal=[info['thermal_start'],info['thermal_finish']],
        seconds=round(info['finish']-info['start'],2),binary=info['binary_sha256'],cache_checks=dict(cachecounts))

def save(path,data):
    with path.open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(data[0]),lineterminator='\n')
        w.writeheader()
        for line in data:
            w.writerow({k:round(x,9) if isinstance(x,float) else x for k,x in line.items()})

def metrics(data):
    def times(k):return [r[k+'_ms'] for r in data]
    cpu,gpu,cached_cpu,cached_gpu=[median(times(k)) for k in LABELS]
    result=dict(cpu_ms=cpu,cpu_cache_ms=cached_cpu,cpu_cache_x=cpu/cached_cpu,cpu_saved_pct=100*(1-cached_cpu/cpu),
                gpu_ms=gpu,gpu_cache_ms=cached_gpu,gpu_cache_x=gpu/cached_gpu,gpu_saved_pct=100*(1-cached_gpu/gpu),
                speedup_off=cpu/gpu,speedup_on=cached_cpu/cached_gpu,relative_speedup_change_pct=100*((cached_cpu/cached_gpu)/(cpu/gpu)-1),
                gpu_saved_vs_cached_cpu_pct=100*(1-cached_gpu/cached_cpu))
    return result

def summarize(v,cond,n,data):
    k=len(data)
    assert k==(4 if cond=='refill' else 20 if n in SIZES else 2)
    for i in range(4):
        for j in range(i):
            assert sum(r['order'].index(str(i))<r['order'].index(str(j)) for r in data)==k//2
    if k>2:
        assert len(set(r['order'] for r in data))==4
    common=dict(version='0.'+v,condition=cond,n=n,sets=k)
    summary={**common,**metrics(data)}
    stages=[]
    for key in LABELS:
        times=[r[key+'_ms'] for r in data]
        summary[key+'_first_ms']=median(r[key+'_first_ms'] for r in data)
        summary[key+'_p95_ms']=sorted(times)[math.ceil(k*.95)-1] if k>=20 else ''
        summary[key+'_per_sec']=n*1000/median(times)
        a=[r['stages'][key] for r in data]
        stages.append({**common,'arm':key,**{f:mean(s[f] for s in a) for f in a[0]}})
    for name,before,after in [('cpu_cache','cpu','cpu_cache'),('gpu_cache','gpu','gpu_cache'),
                             ('speedup_off','cpu','gpu'),('speedup_on','cpu_cache','gpu_cache')]:
        ratios=[r[before+'_ms']/r[after+'_ms'] for r in data]
        summary[name+'_wins']=sum(x>1 for x in ratios)
        summary[name+'_paired_median']=median(ratios)
        summary[name+'_min']=min(ratios)
        summary[name+'_max']=max(ratios)
        for first in (before,after):
            sub=[r for r in data if r['order'].index(str(LABELS.index(first)))<r['order'].index(str(LABELS.index(after if first==before else before)))]
            summary[name+'_'+first+'_first_x']=median(r[before+'_ms'] for r in sub)/median(r[after+'_ms'] for r in sub)
    return summary,stages

def analyze(versions,kinds,target):
    target.mkdir(exist_ok=True,parents=True)
    paired=[];stats=[];summary=[];audits=[]
    for v in versions:
        seen=set();groups=collections.defaultdict(list)
        for kind in kinds:
            recs,info=series(v,kind,seen)
            audits.append(info)
            for r in recs:
                groups[r['condition'],r['n']].append(r)
                paired.append({**{k:x for k,x in r.items() if k!='stages'},**metrics([r])})
        if len(kinds)==2:
            assert set(groups)=={('hit',n) for n in range(1,257)}|{('refill',n) for n in SIZES}
            assert audits[-1]['binary']==audits[-2]['binary']
        for (c,n),data in sorted(groups.items()):
            s,st=summarize(v,c,n,data)
            stats.extend(st)
            summary.append(s)
    save(target/'summary.csv',[s for s in summary if s['condition']=='hit'])
    if any(s['condition']=='refill' for s in summary):
        save(target/'refill.csv',[s for s in summary if s['condition']=='refill'])
    save(target/'paired.csv',paired);save(target/'stages.csv',stats)
    (target/'audit.json').write_text(json.dumps(audits,indent=2))
    print('Audit passed:',len(summary),'rows,',len(paired),'matched sets,',sum(s['n'] for s in paired),'measured signatures per arm')
if __name__=='__main__':
    assert __debug__
    analyze(sys.argv[1].split(',') if len(sys.argv)>1 else list(SIG),
            sys.argv[2].split(',') if len(sys.argv)>2 else ['main','full'],
            Path(sys.argv[3]) if len(sys.argv)>3 else HERE/'tables')
