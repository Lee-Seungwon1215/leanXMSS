from audit import *
from collections import defaultdict,Counter
import random,datetime,statistics
median=statistics.median
stage_names="pre pack classify auth_pack encode wait read cpu_leaf cpu_path final".split()
metadata="id start_ns end_ns total_ns active mask created dispatch submits waits jobs gpu_ns accepted errors fallback commit_ns waited_ns".split()
labels="cpu_verify pre pack classify leaf path auth_pack compare".split()
response=metadata+[x+'_ns' for x in stage_names]+['isolated_'+x+'_ns' for x in ['chain','leaf','path','fused']]+['busy_'+x for x in labels]+['active_'+x for x in labels]+['cpu_only_ns']
def key(r):return tuple(int(r[k]) if k not in ['variant','tuning'] else r[k] for k in keys)
def start(out):
    m=verify(out)
    receipt=json.loads((out/'audit.json').read_text())
    assert receipt['binary_sha256']==m['binary_sha256'] and receipt['actual_inputs']==input_sha
    limit=receipt['limits']
    assert not (out/'started').exists(),'Use a fresh run folder.'
    root=out
    (out/'started').write_text(datetime.datetime.now().isoformat())
    shutil.copy2(here/'run.py',out/'driver/run.py')
    stamp=time.monotonic()
    log=(out/'progress.log').open('w',buffering=1)
    def note(*msg):
        x=datetime.datetime.now().isoformat(timespec='seconds')+f' {time.monotonic()-stamp:.2f}s '+' '.join(map(str,msg))
        print(x,file=log);print(x,flush=True)
    seed=2212121754
    rng=random.Random(seed)
    base_cases=list(map(key,read(out/'eligible.csv')))
    controls=[c for c in base_cases if fixed(c)]
    save(out/'protocol.json',dict(seed=seed,active_requests=1,requested_workers=W,order='one resident server for each W. Random shuffle across configurations in every round. Start and finish blocked on the same process. No other outstanding work.',
        workers='experimental_parallel, caller 0 included, no extra work or nested dispatch. Participation is union over real claims. Original serial B W1 is caller only.',
        phases='screen 10, tuning 10, precision 100 fresh, profile 10 fresh, isolate 10 fresh. One additional warm-up per case in each phase.',
        participation='First requested rounds retained regardless of mask and used for primary/paired results. Separate full subset, at most one extra round per original round to replenish missing observations. No filtering by duration.',
        selection='All A/B and T64 controls plus first and second base for C-F by screen p50. Loop tuning at T64 for each N,W and at best supported base. Include best alternative per family, plus each separate optimization at T64 N2048 W8. Deduplicate. Analytical best comparisons use measured precision candidates only.',
        timing='monotonic ns for host. Metal command buffer start/end, no additive device time. Per-dispatch interval from separate isolated runs with own command buffers, never used in batch times. B original path. CPU A stage times are worker totals only. Profiling includes worker clocks, detailed vs latency separated.',
        layout='1 rows, 2 ends[chain][row], 3 path[level][row], 4 both. Direct pack, no standalone conversion pass. 16 B digest, no CPU round trip of chain results in C-F. D leaf buffer shared, GPU reads only, E/F do not bind it. C leaf CPU snapshot, D-F root CPU snapshot.',
        tuning='base: adapted finish_leaf, path branch loop. fixed: 13/6x17/13 words, part: unroll middle by 2, full: by 6. r4/r24: fixed plus Keccak round unroll hints. p4/p32: original leaf plus path unroll by 4/32. mask: original leaf and bitmask. fullmask/fixedmask: additional candidates. Same input and hash counts. Compiler results not assumed.'))
    reps=0
    err=(out/'errors.log').open('a',buffering=1)
    f=(out/'attempts.csv').open('x',newline='',buffering=1)
    writer=csv.writer(f); writer.writerow(['phase','round','cohort',*keys,*response])
    servers={}
    def send(c,phase,j,cohort):
        nonlocal reps
        reps+=1
        n,w,v=c[:3];p=servers[w]
        print(f'{reps} {phase} {request(c)}',file=p.stdin,flush=True)
        data=p.stdout.readline().strip().split(',')
        if len(data)!=len(response):
            save(out/'failure.json',dict(id=reps,phase=phase,config=fields(c),round=j,response=data,expected=len(response)))
            raise RuntimeError((phase,c,data,len(response)))
        a=list(map(int,data))
        assert a[0]==reps and a[3]==a[2]-a[1]>0 and 1<=a[4]<=w==a[6] and a[12]==n and a[13]==a[14]==0
        writer.writerow([phase,j,cohort,*c,*a])
        return a[3],a[4]
    def wave(phase,cs,count,topup=True):
        ordered=sorted(set(cs));valid=Counter(); vals=defaultdict(list)
        t=time.monotonic()
        note('START',phase,len(ordered),'cases',count,'rounds')
        for j in range(count+1):
            rng.shuffle(ordered)
            for c in ordered:
                ns,active=send(c,phase,j,'first' if j else 'warmup')
                if j:
                    vals[c].append(ns)
                    if active==c[1]:valid[c]+=1
            if j in [0,1,2,5,count] or j%10==0:
                elapsed=time.monotonic()-t
                note(phase,'round',j,'of',count,'ETA main rounds',round(elapsed/(j+1)*(count-j),1),'s')
        first_done=time.monotonic()
        extra=0
        if topup:
            for k in range(1,count+1):
                pending=[c for c in ordered if valid[c]<count]
                if not pending:break
                rng.shuffle(pending)
                for c in pending:
                    ns,active=send(c,phase,count+k,'supplement')
                    extra+=1
                    if active==c[1]:valid[c]+=1
        note('FINISH',phase,'first',len(ordered)*count,'supplement',extra,'unfilled',sum(max(count-valid[c],0) for c in ordered),'total elapsed',round(time.monotonic()-t,2))
        write(out/(phase+'-checkpoint.csv'),(dict(**fields(c),median_ns=median(vals[c]),first_count=len(vals[c]),full_count=valid[c]) for c in sorted(vals)))
        return {k:median(v) for k,v in vals.items()}
    try:
        for w in W:
            p=sp.Popen([m['binary'],str(out),str(w),'measure'],stdin=sp.PIPE,stdout=sp.PIPE,stderr=err,text=True,bufsize=1)
            servers[w]=p
            assert p.stdout.readline().strip()==f'READY {w}'
        first=wave('screen',base_cases,10)
        # Sweep winners are selected using natural first trials only.
        ranks=defaultdict(list)
        for c in sorted(first,key=lambda c:(first[c],c)):ranks[c[:3]].append(c)
        extras=set();skipped=[]
        for tag,cs in ranks.items():
            if tag[2] in ('A','B'):continue
            ref=next(c for c in cs if fixed(c))
            for c in {ref,cs[0]}:
                for tune in variants(c[2])[1:]:
                    test=(*c[:-1],tune);why=reason(test,limit)
                    if why:skipped.append(dict(**fields(test),reason=why))
                    else:extras.add(test)
        if skipped:write(out/'tuning-unsupported.csv',skipped)
        write(out/'tuning-plan.csv',map(fields,sorted(extras)))
        tune=wave('tune',extras,10)
        chosen=set(controls)
        chosen.update(c for c in first if c[2] in ('A','B'))
        for tag,cs in ranks.items():
            chosen.update(cs[:2])
            alt=sorted([c for c in tune if c[:3]==tag],key=lambda c:(tune[c],c))
            if alt:
                chosen.add(alt[0])
                # Keep the untuned anchor for the selected candidate.
                chosen.add((*alt[0][:-1],'base'))
        chosen.update(c for c in extras if fixed(c) and c[:2]==(2048,8))
        write(out/'precision-plan.csv',map(fields,sorted(chosen)))
        result=wave('precision',chosen,100)
        for n in N:
            winners=[min((c for c in result if c[0]==n and c[2] in vs),key=result.get) for vs in [('A',),('B',),V[2:]]]
            note('precision N',n,*[(w[1:],round(result[w]/1e6,4)) for w in winners])
        wave('profile',chosen,10)
        wave('isolate',[c for c in chosen if c[2] not in ('A','B')],10,False)
        note('TOTAL requests',reps)
    finally:
        for p in servers.values():
            if p.poll() is None:
                try:print('exit',file=p.stdin,flush=True)
                except BrokenPipeError:pass
        codes=[p.wait() for p in servers.values()]
        f.close();err.close()
    assert codes==[0]*3
    verify(out)
    save(out/'measured.json',dict(total=reps,screen=len(first),tune=len(tune),precision=len(chosen),seconds=time.monotonic()-stamp,sha256=m['binary_sha256']))
    note('DONE')
if __name__=='__main__':start(Path(sys.argv[1]).resolve())
