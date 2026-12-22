from run import *
import math,zlib
from functools import lru_cache
from statistics import mean,pstdev
M=1e6
def stats(v):
    if not v:return dict.fromkeys(['p50_ms','p95_ms','mean_ms','std_ms','min_ms','max_ms'],'')
    return dict(p50_ms=median(v)/M,p95_ms=sorted(v)[math.ceil(.95*len(v))-1]/M,
                mean_ms=mean(v)/M,std_ms=pstdev(v)/M,min_ms=min(v)/M,max_ms=max(v)/M)
def parts(c):
    n,w,v,tc,tl,tm,tf,tune=c
    count={'A':0,'B':1,'C':2,'D':3}.get(v,2)
    return dict(**fields(c),layout=(int(v[1]) if v.startswith('F') else (1 if v!='A' else 0)),
        dispatch=count,submits=int(count>0),waits=int(count>0))
def ratio(a,b):return a/b if a and b else ''
def fixed64(n,w,v,t=64):return (n,w,v,t if v!='A' else 0,t if v in ['C','D'] else 0,t if v=='D' else 0,t if v in V[4:] else 0,'base')
def label(c):return '/'.join(map(str,c[1:]))
def prepare(out):
    m=verify(out)
    measured=json.loads((out/'measured.json').read_text())
    assert measured['sha256']==m['binary_sha256']
    a=defaultdict(list);f=defaultdict(list)
    detailed=defaultdict(list);isolated=defaultdict(list)
    attempts=Counter();hist=defaultdict(Counter)
    eligible=set(map(key,read(out/'eligible.csv')))
    extra=set(map(key,read(out/'tuning-plan.csv')))
    chosen=set(map(key,read(out/'precision-plan.csv')))
    cases={'screen':eligible,'tune':extra,'precision':chosen,'profile':chosen,'isolate':{c for c in chosen if c[2] not in ('A','B')}}
    full=out/'full-participation'
    full.mkdir(exist_ok=True)
    logs={}
    kept=set()
    totals=Counter()
    with (out/'attempts.csv').open() as fp:
        reader=csv.DictReader(fp)
        for folder in [out,full]:
            for name in ['raw','profile','isolate']:
                stream=(folder/(name+'.csv')).open('w',newline='')
                writer=csv.DictWriter(stream,fieldnames=reader.fieldnames)
                writer.writeheader();logs[folder,name]=(stream,writer)
        for order,r in enumerate(reader,1):
            ph=r['phase'];c=key(r);n,w,v=c[:3];k=(ph,c)
            assert c in cases[ph] and order==int(r['id'])
            count={'A':0,'B':1,'C':2,'D':3}.get(v,2)
            gpu=int(count>0);calls=count if ph=='isolate' else gpu
            active,ns,gtime=map(int,[r['active'],r['total_ns'],r['gpu_ns']])
            assert (int(r['dispatch']),int(r['submits']),int(r['waits']))==(count,calls,calls)
            assert ns==int(r['end_ns'])-int(r['start_ns'])>0 and int(r['accepted'])==n
            assert int(r['errors'])==int(r['fallback'])==0 and 1<=active<=w==int(r['created'])
            assert bin(int(r['mask'])).count('1')==active
            if ph!='isolate':assert (gtime>0)==bool(gpu)
            if ph=='profile' and gpu:assert sum(int(r[x+'_ns']) for x in stage_names)==ns
            if ph=='isolate':assert sum(int(r['isolated_'+x+'_ns'])>0 for x in ['chain','leaf','path','fused'])==count
            if r['cohort']=='warmup':assert int(r['round'])==0;continue
            attempts[k]+=1
            which='raw' if ph in ['precision','screen','tune'] else ph
            if r['cohort']=='first':
                assert int(r['round'])==len(a[k])+1
                a[k].append((ns,gtime,active));hist[k][active]+=1
                logs[out,which][1].writerow(r)
                totals[ph]+=1;totals['first_gpu']+=gpu
                if ph=='profile':detailed[c].append(r);kept.add(str(order))
                elif ph=='isolate':isolated[c].append(r)
            if active==w:
                f[k].append((ns,gtime,active));logs[full,which][1].writerow(r)
            totals['warm_excluded']+=1
        assert order==measured['total']
    for stream,_ in logs.values():stream.close()
    support=[]
    for ph,cs in cases.items():
        target=100 if ph=='precision' else 10
        for c in sorted(cs):
            k=ph,c
            assert len(a[k])==target and len(f[k])<=target
            support.append(dict(phase=ph,**fields(c),initial=target,initial_full=hist[k][c[1]],participation_histogram=json.dumps(dict(hist[k]),sort_keys=True),extra=attempts[k]-target,full=len(f[k]),shortfall=target-len(f[k])))
    write(out/'participation.csv',support)
    for folder,data in [(out,a),(full,f)]:
        p={k:median([x[0] for x in ss]) for k,ss in data.items() if ss}
        summary=[]
        for ph,cs in cases.items():
            if ph=='isolate':continue
            for c in sorted(cs):
                n,w,v,tc=c[:4]; k=ph,c
                ref='screen' if ph=='tune' else ph
                q=p.get(k);vals=data[k]
                cpu=p.get((ref,fixed64(n,w,'A')))
                b=p.get((ref,fixed64(n,w,'B')))
                same=p.get((ref,fixed64(n,w,'B',tc or 64)))
                summary.append(dict(phase=ph,**parts(c),trials=len(vals),**stats([x[0] for x in vals]),per_s=ratio(n*1e9,q),
                    vs_CPU_W=ratio(cpu,q),vs_B64_W=ratio(b,q),vs_B_same_tc=ratio(same,q),device_p50_ms=median([x[1] for x in vals])/M if tc and vals else '',
                    min_active=min((x[2] for x in vals),default=''),max_active=max((x[2] for x in vals),default=''),
                    slower_than_cpu=(q>cpu if q and cpu else ''),slower_than_B64=(q>b if q and b else '')))
        write(folder/'table2.csv',summary)
        write(folder/'slower.csv',[r for r in summary if r['variant']!='A' and (r['slower_than_cpu'] or r['slower_than_B64'])])
    for ph in cases:
        if ph!='isolate':
            for row in read(out/(ph+'-checkpoint.csv')):
                assert float(row['median_ns'])==median(x[0] for x in a[ph,key(row)])
    miss={ph:sum(x['shortfall'] for x in support if x['phase']==ph) for ph in cases}
    print('validated',dict(totals),miss,flush=True)
    save(out/'validation.json',dict(conditions={ph:len(cs) for ph,cs in cases.items()},counts=dict(totals),
        shortfall=miss,attempts=order,validation='order, config, round, error, fallback, active mask, GPU time, acceptance, dispatch, wait, submit, total, profile partition, medians, hashes checked',
        sha=m['binary_sha256'],unchanged_files=len(old())))
    workers=defaultdict(list)
    for w in W:
        for row in read(out/f'worker-{w}.csv'):
            if row['id'] in kept:workers[row['id']].append(row)
    return a,f,detailed,isolated,workers

def profile(out,raw,det,iso,workers):
    table4=[];table5=[];table7=[];wb=[];ker=[];io=[];byid=[]
    for c,rows in sorted(det.items()):
        n,w,v,tc,tl,tm,tf,tune=c
        q=parts(c)
        # Recovered endpoints are stored in-place. Budget counts allocations bound to a path.
        gpu=v!='A';auth=v in V[3:];split=v=='D';sw=v in V[2:]
        jobs=int(rows[0]['jobs'])
        buffers=88+1024+256+512*int(auth)+16*(int(sw)+int(split))
        mem=dict(**q,active_chain_slots=jobs,signature_input_bytes=n*1620,
           header_writes=88*n*gpu,chain_values_writes=1024*n*gpu,indices_writes=4*jobs,
           authentication_writes=512*n*auth,final_shared_read_copy=n*(1024 if v=='B' else 16 if sw else 0),
           intermediate_leaf_logical_bytes=16*n*split,capacity_bound_bytes=2048*buffers*gpu,
           distinct_post_data_bytes=16*n*(int(sw)+int(split)),
           shared_live_bytes=(n*(buffers-256)+4*jobs)*gpu,extra_transpose_buffers=0,
           shared_process_capacity=2048*(88+1024+256+512+16+16),debug_only_reserved=2048*528+4,
           buffer_reuse=True,host_writes_to_shared_bytes=(n*(88+1024+512*auth)+4*jobs)*gpu,
           temp_job_ids_payload_bytes=4*jobs,chain_slot_bytes=1024*n*gpu,auth_column_bytes=512*n*(v in ('F3','F4')),end_column_bytes=1024*n*(v in ('F2','F4')))
        io.append(mem)
        def mid(k):return median(int(r[k]) for r in rows)/M
        def combo(ks):return median(sum(int(r[k+'_ns']) for k in ks) for r in rows)/M
        comm=mid('read_ns')
        total=mid('total_ns')
        div=mid('gpu_ns')
        summary=dict(**q,trials=len(rows),profile_wall_ms=total,latency_p50_ms=median(x[0] for x in raw['precision',c])/M,
            device_ms=div if gpu else '',leaf_buffer_bytes=n*16*split,leaf_buffer_allocated_if_active=2048*16*split)
        table5.append(summary)
        if v in V[4:]:
            table4.append(dict(**summary,prep_incl_message_ms=combo(stage_names[:4]),pack_sort_auth_ms=combo(stage_names[1:4]),end_pack_ms=mid('pack_ns'),
                auth_pack_ms=mid('auth_pack_ns'),result_snapshot_ms=comm,transpose_ms=0,layout_fused_into_pack=True))
        ks=['total']+(['pre','pack','classify']+(['auth_pack'] if auth else [])+['encode','wait','read']+(['cpu_leaf'] if v=='B' else [])+
             (['cpu_path'] if v in ('B','C') else [])+['final','gpu'] if gpu else ['cpu_only'])
        for stage in ks:
            col=stage+'_ns'
            table7.append(dict(**q,stage=stage,trials=len(rows),**stats([int(r[col]) for r in rows]),
               median_share_pct=median(100*int(r[col])/int(r['total_ns']) for r in rows),
               basis='overlap_gpu_device' if stage=='gpu' else 'whole' if stage in ['total','cpu_only'] else 'wall_partition'))
        if v=='B':
            ker.append(dict(**q,stage='chain',basis='single actual buffer',**stats([int(r['gpu_ns']) for r in rows])))
        elif sw:
            for name in ['chain']+(['leaf'] if v in ['C','D'] else [])+(['path'] if split else [])+(['fused'] if tf else []):
                col='isolated_'+name+'_ns'
                vals=[int(r[col]) for r in iso[c]]
                assert min(vals)>0 and len(vals)==10
                ker.append(dict(**q,stage=name,basis='separate isolated submission',**stats(vals)))
        sums=defaultdict(list)
        for r in rows:
            batch=defaultdict(list)
            for z in workers[r['id']]:batch[z['stage']].append(z)
            for stage,wr in batch.items():
                times=[int(z['last_ns']) for z in wr if z['last_ns']]
                busy=sum(int(z['busy_ns']) for z in wr)
                count=sum(int(z['tasks']) for z in wr)
                assert count==(math.ceil(n/16) if stage=='classify' else n)
                skew=(max(times)-min(times)) if times else 0
                byid.append(dict(**q,id=r['id'],stage=stage,workers=len(wr),tasks=count,worker_sum_ns=busy,skew_ns=skew))
                sums[stage].append((busy,skew,len(wr)))
                if stage=='cpu_verify':
                    for op in ('pre','chain','leaf','path'):
                        sums['cpu_'+op].append((sum(int(z[op+'_sum_ns']) for z in wr),0,len(wr)))
        for k,times in sums.items():
            if len(times)!=10:raise ValueError((c,k,len(times)))
            wb.append(dict(**q,stage=k,trials=10,sum_busy_ms=median(x[0] for x in times)/M,skew_ms=median(x[1] for x in times)/M,active=median(x[2] for x in times)))
    for name,rows in [('table4',table4),('table5',table5),('table7',table7),('kernel-isolated',ker),('worker-summary',wb),('worker-stage',byid),('bytes',io)]:write(out/(name+'.csv'),rows)

def comparisons(out,a,f):
    data={c:[x[0] for x in vals] for (ph,c),vals in a.items() if ph=='precision'}
    P={c:median(t) for c,t in data.items()}
    B={c:median(x[0] for x in vals) for (ph,c),vals in f.items() if ph=='precision' and vals}
    @lru_cache(None)
    def boot(x,y):
        u,v=data[x],data[y]
        assert len(u)==len(v)==100
        rng=random.Random(zlib.crc32(str((x,y)).encode()))
        result=[]
        for _ in range(2000):
            order=rng.choices(range(100),k=100)
            result.append(median([u[i] for i in order])-median([v[i] for i in order]))
        result.sort()
        return result[49]/M,result[1949]/M
    def best(n,w,vs,p=P):
        return min((c for c in p if c[0]==n and (w==0 or c[1]==w) and c[2] in vs),key=lambda c:(p[c],c))
    def diff(x,y,how):
        u,v=P[x],P[y];lo,hi=boot(x,y)
        return dict(n=x[0],comparison=how,before=label(x),after=label(y),before_ms=u/M,after_ms=v/M,
            delta_ms=(u-v)/M,saved_pct=100*(1-v/u),speedup=u/v,ci_low=lo,ci_high=hi,
            before_full_ms=B[x]/M if x in B else '',after_full_ms=B[y]/M if y in B else '',
            before_full_n=len(f['precision',x]),after_full_n=len(f['precision',y]))
    links=[('A','B'),('B','C'),('C','D'),('D','E'),('E','F2'),('E','F3'),('E','F4')]
    table3=[];table6=[];nw=[];winners=[];tune=[]
    for n in N:
        for w in W:
            for v in V:
                x=best(n,w,[v])
                winners.append(dict(**fields(x),**stats(data[x]),speedup_cpu=P[fixed64(n,w,'A')]/P[x],per_s=1e9*n/P[x]))
            for before,after in links:
                for mode in ('same_T64','best_measured'):
                    select=lambda v:fixed64(n,w,v) if mode=='same_T64' else best(n,w,[v])
                    table3.append(dict(w=w,step=before+'_'+after,**diff(select(before),select(after),mode)))
            x=best(n,w,V[2:]);cpu=fixed64(n,w,'A');b=best(n,w,['B'])
            nw.append(dict(w=w,**diff(cpu,x,'same_workers_best_new'),B=label(b),B_ms=P[b]/M,B_speedup=P[b]/P[x],
               gpu_p95=stats(data[x])['p95_ms'],cpu_p95=stats(data[cpu])['p95_ms']))
        cpu=best(n,0,['A']);b=best(n,0,['B']);g=best(n,0,V[2:])
        comp=diff(cpu,g,'overall');other=diff(b,g,'B_vs_new')
        table6.append(dict(n=n,**{f'cpu{w}_ms':P[fixed64(n,w,'A')]/M for w in W},
            best_CPU=label(cpu),B=label(b),B_ms=P[b]/M,new=label(g),new_ms=P[g]/M,
            cpu_saved_pct=comp['saved_pct'],B_saved_pct=other['saved_pct'],cpu_speedup=comp['speedup'],B_speedup=other['speedup'],
            cpu_delta_ci_lo=comp['ci_low'],cpu_delta_ci_hi=comp['ci_high'],B_delta_ci_lo=other['ci_low'],B_delta_ci_hi=other['ci_high'],
            throughput=n*1e9/P[g],full_cpu=B[cpu]/M if cpu in B else '',full_B=B[b]/M if b in B else '',full_new=B[g]/M if g in B else ''))
    for c in sorted(P):
        if c[-1]=='base':continue
        anchor=(*c[:-1],'base')
        if anchor in P:tune.append(diff(anchor,c,'vs_original_loop'))
        if c[-1] in ('part','full','r4','r24','fixedmask','fullmask'):
            ref=(*c[:-1],'full' if c[-1]=='fullmask' else 'fixed')
            if ref in P:tune.append(diff(ref,c,'single_change'))
    for name,values in [('table3',table3),('table6',table6),('by-workers',nw),('tuning-contrasts',tune),('winners',winners)]:write(out/(name+'.csv'),values)


if __name__=='__main__':
    out=Path(sys.argv[1]).resolve()
    a,f,d,i,w=prepare(out)
    profile(out,a,d,i,w)
    print('Profiles ready',flush=True)
    comparisons(out,a,f)
    if here.resolve()!=(out/'driver').resolve():
        shutil.copytree(here,out/'driver',dirs_exist_ok=True,ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copy2(here/'refs.csv',out/'table1.csv')
    print('Tables ready',flush=True)
