"""Use three persistent fixed pools and run exactly one request at a time."""
from pathlib import Path
from audit import N,W,T,read,write,guard
from build import sha,here,save
from statistics import median as med
import csv,subprocess as sp,sys,json,random,time,shutil,datetime
def run(root,active=False):
    m=guard(root)
    out=root
    if active:
        out=root/"full-participation"
        out.mkdir(exist_ok=False)
        for name in ['inputs.bin','expected.txt','audit.json']:
            shutil.copy2(root/name,out/name)
        (out/'driver').mkdir()
    audit=json.loads((out/'audit.json').read_text())
    assert audit['binary']==m['binary_sha256']
    ts=[t for t in T if t<=audit['limit']]
    assert 64 in ts
    assert not (out/'started').exists(),'Use a fresh output to preserve previous measurements'
    (out/'started').write_text(datetime.datetime.now().isoformat()+'\n')
    shutil.copy2(here/'run.py',out/'driver/run.py')
    seed=22121265 if active else 22121264
    rng=random.Random(seed)
    save(out/'protocol.json',dict(seed=seed,requested_workers_active=active,retry='retain all, retry only if participating mask has less than W workers, never a latency threshold' if active else 'none',machine=m['platform'],source_sha=m['head'],input_sha=m['inputs_sha256'],
        N=N,W=W,T=ts,baseline='same binary: experimental_parallel::map_collect + verify; includes final all',
        D='original verify_batch + Sorted, original serial loop',EF='guided disjoint ranges. Sorted blocks of 16 rows, ordered merge on caller. Caller is worker 0. No nested pool or other GPU controller.',
        schedule='one outstanding request total, randomized order within each repetition and wave. One persistent process per fixed W. Input, scratch, context and threads resident. Pipes outside t0..t7.',
        latency='one warmup per condition in each phase. 10 fresh sweep, 100 fresh precision. Fast path counts logical worker participation by claim. Only t0/t7. Metal counters and GPU interval read from command buffer.',
        profiles='10 separate trials and 1 warmup for all 90. Monotonic per-process ns. Serial D: classify and leaf sums from interleaved loops. Pack/path include residual loop overhead. Multi: phase barriers. CPU-only stages overlap, per-worker sums only. GPU device duration overlaps submit/wait. Read includes command status/timestamp and private snapshot.',
        control='100 separate no-hash trials plus warmup: 1 CPU dispatch or 5 hybrid (0 for original serial D); guided claims and black_box, lower-complexity proxy, not additive.',
        precision='CPU + T64 + argmin of each N,W sweep p50 (ties by smaller T); no reuse of screening trials',statistics='median, nearest-rank p95, population stddev; throughput=N/p50; CPU same W and D T64 reference'))
    log=(out/'progress.log').open('a',buffering=1)
    err=(out/'errors.log').open('a',buffering=1)
    order=(out/'order.csv').open('w',buffering=1)
    print('seq,phase,n,w,t,trial,elapsed_s,ns',file=order)
    start=time.perf_counter()
    def note(*values):
        msg=' '.join(map(str,values))
        msg=f"{datetime.datetime.now().isoformat(timespec='seconds')} {time.perf_counter()-start:.2f}s {msg}"
        print(msg,flush=True)
        print(msg,file=log)
    procs={}
    seq=0
    streams={}
    attempts=[]
    indices={}
    def send(phase,c,k):
        nonlocal seq
        n,w,t=c
        p=procs[w]
        req=f'{phase} {n} {t} {k}'
        print(req,file=p.stdin,flush=True)
        ack=p.stdout.readline().strip()
        if not ack.startswith('OK '):
            note('FAILED',w,req,ack)
            save(out/'failure.json',dict(phase=phase,n=n,w=w,t=t,trial=k,error=ack,stderr='errors.log'))
            raise RuntimeError('no CPU fallback allowed')
        ns=int(ack.split()[1])
        seq+=1
        print(f'{seq},{phase},{n},{w},{t},{k},{time.perf_counter()-start:.6f},{ns}',file=order)
        if active and phase!="control":
            r=next(streams[w])
            assert (int(r['n']),int(r['w']),int(r['t']),int(r['trial']),int(r['verify_ns']))==(n,w,t,k,ns)
            if k>0 and int(r['active'])!=w:
                attempts.append(r)
                return None
        return ns
    def measure(stage,cs,count):
        note(stage,len(cs),'conditions x',count,'+ warmups')
        records={k:[] for k in cs}
        schedule=sorted(cs)
        for i in range(count+1):
            rng.shuffle(schedule)
            pending=schedule.copy()
            while pending:
                retry=[]
                for c in pending:
                    key=(stage,c)
                    k=indices.get(key,0)
                    indices[key]=k+1
                    assert k<10*count+100,("insufficient participation",key)
                    ns=send(stage,c,k)
                    if i and ns is None: retry.append(c)
                    elif i:records[c].append(ns)
                rng.shuffle(retry)
                pending=retry
            if i==1 or i%20==0 or i==count:note(stage,'round',i,'of',count)
        return {k:med(v)/1e6 for k,v in records.items()}
    try:
        for w in W:
            p=sp.Popen([m['binary'],str(out),str(w),'measure'],stdin=sp.PIPE,stdout=sp.PIPE,stderr=err,text=True,bufsize=1)
            procs[w]=p
            assert p.stdout.readline().strip()==f"READY {w} {audit['limit']}"
            if active:streams[w]=csv.DictReader((out/f'trials-{w}.csv').open())
        fixed=[(n,w,t) for n in N for w in W for t in [0,64]]
        other=[(n,w,t) for n in N for w in W for t in ts if t!=64]
        first=measure('fixed',fixed,10)
        for n in N:note('T64 N',n,'CPU 1/4/8 then hybrid 1/4/8 ms',[round(first[n,w,t],4) for t in (0,64) for w in W])
        first.update(measure('sweep',other,10))
        winners=[(n,w,min(ts,key=lambda t:first[n,w,t])) for n in N for w in W]
        precise=sorted(set(fixed+winners))
        save(out/'selection.json',dict(winners=winners,precision=precise,screen_trials=len(first)*10,precision_trials=len(precise)*100))
        final=measure('precision',precise,100)
        for n in N:note('precision N',n,'CPU 1/4/8 then T64 hybrid 1/4/8 ms',[round(final[n,w,t],4) for t in (0,64) for w in W])
        measure('detail',fixed+other,10)
        measure('control',fixed,100)
    finally:
        for p in procs.values():
            if p.poll() is None:
                try:print('stop',file=p.stdin,flush=True)
                except BrokenPipeError:pass
        statuses=[p.wait() for p in procs.values()]
        log.flush()
        order.close()
        err.close()
    assert statuses==[0,0,0]
    for stem,dest in [('trials','all-trials'),('workers','worker-raw'),('spans','stage-raw'),('control','scheduling-control')]:
        rows=[r for w in W for r in read(out/f'{stem}-{w}.csv')]
        write(out/f'{dest}.csv',rows)
        if stem=='trials':
            write(out/'raw.csv',[r for r in rows if int(r['trial']) and r['phase']!='detail' and (not active or r['active']==r['w'])])
            if attempts:write(out/'partial-participation.csv',attempts)
            write(out/'warmup.csv',[r for r in rows if not int(r['trial'])])
    guard(root)
    note('COMPLETE','partial retries',len(attempts),len(first)*10,'screen,',len(precise)*100,'precision,',len(first)*10,'profile trials. Old checksums OK.')
    log.close()
if __name__=='__main__':run(Path(sys.argv[1]).resolve(),'--active' in sys.argv)
