"""Analyze both natural scheduling and the separate fully participating cohort."""
from pathlib import Path
from statistics import median as med,mean,pstdev
from audit import N,W,T,read,write,guard
from build import save,sha,here
from collections import defaultdict,Counter
import shutil,sys,json,math,random
def group(rows,key):
    d=defaultdict(list)
    for r in rows:d[key(r)].append(r)
    return d
def ints(row,*keys):return tuple(int(row[k]) for k in keys)
def cfg(r):return ints(r,'n','w','t')
def key(r):return (*cfg(r),int(r['trial']))
def p95(v):return sorted(v)[math.ceil(.95*len(v))-1]
def stats(v):
    return dict(p50_ms=med(v),p95_ms=p95(v),mean_ms=mean(v),stddev_ms=pstdev(v),min_ms=min(v),max_ms=max(v))
def tag(r):return 'screen' if r['phase'] in ('fixed','sweep') else r['phase']
def ms(r,k):return int(r[k])/1e6
def bootstrap(x,y,seed):
    # Descriptive resampling over the randomized 100 round blocks.
    rng=random.Random(seed)
    d=[]
    for _ in range(2000):
        ids=rng.choices(range(len(x)),k=len(x))
        d.append(med(x[i] for i in ids)-med(y[i] for i in ids))
    return sorted(d)[49],sorted(d)[1949]
def analyze(out,strict):
    rows=read(out/'all-trials.csv')
    def keep(r):return int(r['trial'])>0 and (not strict or r['active']==r['w'])
    quality=[]
    for (stage,n,w,t),sub in sorted(group(rows,lambda r:(tag(r),*cfg(r))).items()):
        measured=[r for r in sub if int(r['trial'])]
        assert len(measured)==len(sub)-1
        quality.append(dict(phase=stage,n=n,w=w,t=t,attempted=len(measured),retained=sum(map(keep,measured)),
                active_workers_histogram=json.dumps(Counter(r['active'] for r in measured),sort_keys=True)))
    write(out/'participation.csv',quality)
    for r in rows:
        n,w,t=cfg(r)
        assert ints(r,'chains','hashes','accepted')==(64*n,59*n,n)
        assert ints(r,'created','spawned','control_worker')==(w,w-1,0)
        assert int(r['active'])==bin(int(r['mask'])).count('1')<=w
        assert ints(r,'dispatch','submit','wait')==(int(t>0),)*3
        assert (int(r['gpu_ns'])>0)==(t>0) and (int(r['active_jobs'])>0)==(t>0)
        assert all(r[k]=='false' for k in ['fallback','failure','nested'])
        assert int(r['verify_ns'])==int(r['t7_ns'])-int(r['t0_ns'])>0
    accepted=[r for r in rows if keep(r)]
    assert [r for r in accepted if tag(r)!='detail']==read(out/'raw.csv')
    groups=group(accepted,lambda r:(tag(r),*cfg(r)))
    sel=json.loads((out/'selection.json').read_text())
    full=[(n,w,t) for n in N for w in W for t in [0,*T]]
    for stage in ('screen','detail','precision'):
        cases=full if stage!='precision' else list(map(tuple,sel['precision']))
        assert set(c for a,*b in groups for c in [tuple(b)] if a==stage)==set(cases)
        for c in cases:assert len(groups[(stage,*c)])==(100 if stage=='precision' else 10)
    times={k:[ms(r,'verify_ns') for r in data] for k,data in groups.items()}
    p={k:med(v) for k,v in times.items()}
    winners=[(n,w,min(T,key=lambda t:p['screen',n,w,t])) for n in N for w in W]
    assert winners==list(map(tuple,sel['winners']))
    assert set(map(tuple,sel['precision']))==set(winners+[(n,w,t) for n in N for w in W for t in (0,64)])
    result=[]
    for (a,n,w,t),data in sorted(groups.items()):
        k=a,n,w,t
        cpu=p[a,n,w,0]
        d=p[a,n,1,64]
        ref=p.get((a,n,1,t)) if t else None
        entry=dict(phase=a,n=n,w=w,t=t,trials=len(data),**stats(times[k]),signatures_per_s=n*1000/p[k],
            speedup_same_w_cpu=cpu/p[k],speedup_cpu1=p[a,n,1,0]/p[k],speedup_D64=d/p[k],speedup_D_same_T=ref/p[k] if ref else '',
            delta_vs_cpu_ms=cpu-p[k],reduction_pct=100*(1-p[k]/cpu),slower_than_cpu=p[k]>cpu,
            median_device_ms=med(ms(r,'gpu_ns') for r in data) if t else '',workers_active_min=min(int(r['active']) for r in data),
            workers_active_max=max(int(r['active']) for r in data),dispatches=int(t>0),submits=int(t>0),waits=int(t>0),failures=0,fallback=0,
            delta_boot_lo_ms='',delta_boot_hi_ms='')
        if t and a=='precision':
            entry['delta_boot_lo_ms'],entry['delta_boot_hi_ms']=bootstrap(times[a,n,w,0],times[k],n*10000+w*1000+t)
        result.append(entry)
    write(out/'summary.csv',result)
    write(out/'slower.csv',[r for r in result if r['t'] and r['slower_than_cpu'] and r['phase']!='detail'])
    details={key(r):r for r in accepted if tag(r)=='detail'}
    spans=[r for r in read(out/'stage-raw.csv') if key(r) in details]
    workers=[r for r in read(out/'worker-raw.csv') if key(r) in details]
    assert len(spans)==750 and len(set(map(key,spans)))==750
    labels=['pre','pack','classify','submit','wait','read','leaf','path','assemble']
    for r in spans:
        v=details[key(r)]
        a,b,c,d,e,f,g,h=times8=ints(r,*['t%d_ns'%i for i in range(8)])
        assert list(times8)==sorted(times8)
        assert sum(int(r[k]) for k in labels)==h-a==int(v['verify_ns'])==int(r['verify'])
        assert ints(r,'pre','submit','wait','read','assemble','gpu')==(b-a,d-c,e-d,f-e,h-g,int(v['gpu_ns']))
        assert int(r['pack'])+int(r['classify'])==c-b and int(r['leaf'])+int(r['path'])==g-f
    write(out/'stage-valid.csv',spans)
    write(out/'worker-valid.csv',workers)
    stage_summary=[]
    for (n,w,t),rs in sorted(group(spans,cfg).items()):
        for k in labels+['gpu','verify']+(['sort_merge'] if w>1 else []):
            stage_summary.append(dict(n=n,w=w,t=t,stage=k,trials=len(rs),**stats([ms(r,k) for r in rs]),
                share_p50_pct=med(100*int(r[k])/int(r['verify']) for r in rs),
                overlap='inside submit/wait interval, device clock' if k=='gpu' else 'inside classify' if k=='sort_merge' else 'total' if k=='verify' else 'wall partition'))
    write(out/'stage-summary.csv',stage_summary)
    # Start-to-first and last-to-return are outside the union of the worker spans.
    # They exclude contention between claims and include small setup/collection costs.
    bytrial={key(r):r for r in spans}
    slots=[]
    for (n,w,t,i,s),sub in sorted(group(workers,lambda r:(*key(r),r['stage'])).items()):
        assert len(sub)==w
        run=details[n,w,t,i]
        r=bytrial.get((n,w,t,i),run)
        if s=='cpu_verify':left,right='t0_ns','t7_ns'
        elif s=='pre':left,right='t0_ns','t1_ns'
        elif s=='pack_sort':left,right='t1_ns','t2_ns'
        elif s=='leaf_path':left,right='t5_ns','t6_ns'
        elif s=='pack':left,right='t1_ns','pack_end_ns'
        elif s=='classify':left,right='pack_end_ns','classify_workers_end_ns'
        elif s=='leaf':left,right='t5_ns','leaf_end_ns'
        elif s=='path':left,right='leaf_end_ns','t6_ns'
        else:raise ValueError(s)
        a,b=ints(r,left,right)
        loads=[int(x['tasks']) for x in sub]
        assert sum(loads)==(math.ceil(n/16) if s=='classify' else n)
        busy=[int(x['busy_ns']) for x in sub]
        active=[x for x in sub if int(x['tasks'])]
        last=[int(x['last_ns']) for x in active]
        lo=min(int(x['first_ns']) for x in active)
        assert a<=lo<=max(last)<=b and b-a>=max(busy)
        slots.append(dict(n=n,w=w,t=t,trial=i,stage=s,active=len(active),tasks=sum(loads),
            task_unit='16 votes' if s=='classify' else 'vote',min_tasks=min(loads),max_tasks=max(loads),
            wall_ms=(b-a)/1e6,worker_sum_ms=sum(busy)/1e6,max_busy_ms=max(busy)/1e6,finish_skew_ms=(max(last)-min(last))/1e6,
            head_ms=(lo-a)/1e6,tail_ms=(b-max(last))/1e6,edges_ms=(lo-a+b-max(last))/1e6,
            **{k+'_sum_ms':sum(int(x[k]) for x in sub)/1e6 for k in ('cpu_pre','cpu_chain','cpu_leaf','cpu_path')}))
    write(out/'worker-spans.csv',slots)
    summary=[]
    for (n,w,t,s),rs in sorted(group(slots,lambda r:(r['n'],r['w'],r['t'],r['stage'])).items()):
        assert len(rs)==10
        summary.append(dict(n=n,w=w,t=t,stage=s,unit=rs[0]['task_unit'],trials=len(rs),
            **{k:med(r[k] for r in rs) for k in rs[0] if k.endswith('_ms') or k in ['active','min_tasks','max_tasks']}))
    write(out/'worker-summary.csv',summary)
    ctrl=[]
    for (n,w,g),rs in sorted(group([r for r in read(out/'scheduling-control.csv') if int(r['trial'])],lambda r:ints(r,'n','w','gpu')).items()):
        assert len(rs)==100
        ctrl.append(dict(n=n,w=w,gpu=g,dispatches=rs[0]['dispatches'],**stats([ms(r,'no_hash_ns') for r in rs])))
    write(out/'control-summary.csv',ctrl)
    edges=[]
    for (n,w,t),rs in sorted(group(slots,lambda r:(r['n'],r['w'],r['t'])).items()):
        batches=list(group(rs,lambda r:r['trial']).values())
        edges.append(dict(n=n,w=w,t=t,edges_ms=med(sum(r['edges_ms'] for r in step) for step in batches),
            summed_workers_ms=med(sum(r['worker_sum_ms'] for r in step) for step in batches),
            worst_stage_skew_ms=med(max(r['finish_skew_ms'] for r in step) for step in batches)))
    write(out/'scheduling-summary.csv',edges)
    audit=dict(retained=len(accepted),precision=len(sel['precision'])*100,latency=len(read(out/'raw.csv')),details=len(details),
        partial_retained=sum(r['active']!=r['w'] for r in accepted),partial_excluded=sum(not keep(r) and int(r['trial'])>0 for r in rows),
        gpu_success_trials=sum(int(r['submit']) for r in accepted),cpu_trials=sum(r['submit']=='0' for r in accepted),
        dispatch_wait_ok=True,clock_ok=True,accepted_all=True,worker_totals_ok=True,failures=0,fallback=0,
        unit='ms except raw ns. Per-end-to-end medians, nearest-rank p95, population stddev. Trial-level shares. Bootstrap difference is same-round median(CPU)-median(GPU), 2000 block draws, descriptive only.',
        slower_than_cpu={a:sum(r['phase']==a and r['slower_than_cpu'] for r in result) for a in ['screen','precision']})
    save(out/'validation.json',audit)
    print(out,audit,flush=True)
def main(out):
    guard(out)
    analyze(out,False)
    analyze(out/'full-participation',True)
    guard(out)
    shutil.copy2(here/'analyze.py',out/'driver/analyze.py')
    shutil.copy2(here/'run.py',out/'driver/run.py')
    save(out/'preservation.json',dict(input_sha=sha(out/'inputs.bin'),old_sources_and_measurements='verified',files=len(json.loads((out/'original-sha256.json').read_text())),binary_sha=sha(out/'build/release/m2-hybrid')))
if __name__=='__main__':main(Path(sys.argv[1]).resolve())
