"""Independent cross-checks, participation sensitivity and paired controls.
Always operate on an already completed data set, without dispatching any new work.
"""
from analyze import *

def control(out):
    r=verify(out)
    assert sha(out/'expected.txt')==sha(prior/'expected.txt')
    assert (out/'original-head.txt').read_text().strip()==head
    assert not (out/'errors.log').read_text().strip()
    assert not (out/'failure.json').exists()
    assert (out/'src/crates/lean_xmss/src/metal_chains/hybrid/post.rs').read_bytes()==(here/'post.rs').read_bytes()
    from shader import generate
    src=out/'src/crates/lean_xmss/src'
    assert (src/'metal_chains/hybrid/verify.metal').read_text()==generate(src)
    assert (out/'src/m2-baseline/metal-hybrid/src/main.rs').read_text().endswith((here/'main.rs').read_text())
    for i in range(1,9):
        rows=read(out/f'table{i}.csv')
        assert rows and all(None not in z and None not in z.values() for z in rows)
    results=read(out/'table8.csv')
    totals={k:sum(int(z[k]) for z in results) for k in list(results[0])[1:]}
    assert totals['valid']+totals['invalid']==totals['n']
    assert totals['batches']==len(read(out/'correctness.csv'))
    assert not sum(totals[k] for k in ['intermediate_errors','verdict_errors','gpu_errors','fallback'])
    plan=set(map(key,read(out/'precision-plan.csv')))
    screen={key(z):float(z['median_ns']) for z in read(out/'screen-checkpoint.csv')}
    limits={z['name']:int(z['limit']) for z in read(out/'pipelines-list-1.csv')}
    assert len(screen)+len(read(out/'unsupported.csv'))==len(list(configs()))
    assert {c for c in screen if c[2] in ('A','B') or fixed(c)}<=plan
    for n,w,v in itertools.product(N,W,V):
        best=sorted((c for c in screen if c[:3]==(n,w,v)),key=lambda c:(screen[c],c))
        assert set(best[:2])<=plan
    for c in plan.union(map(key,read(out/'tuning-plan.csv'))):
        assert not reason(c,limits)
    d=defaultdict(list)
    with (out/'raw.csv').open() as f:
        for z in csv.DictReader(f):
            if z['phase']=='precision':
                assert z['cohort']=='first' and int(z['round'])==len(d[key(z)])+1
                d[key(z)].append(int(z['total_ns']))
    assert set(d)==plan
    stats100={key(z):z for z in read(out/'table2.csv') if z['phase']=='precision'}
    for c,ns in d.items():
        t=sorted(ns)
        assert len(t)==100
        assert float(stats100[c]['p50_ms'])==(t[49]+t[50])/2e6 and float(stats100[c]['p95_ms'])==t[94]/1e6
    full={key(z):z for z in read(out/'full-participation/table2.csv') if z['phase']=='precision'}
    for c in d:
        assert 0<=int(full[c]['trials'])<=100
    support=[]
    for ph in ['screen','tune','precision','profile','isolate']:
        for w in [0,*W]:
            selected=[z for z in read(out/'participation.csv') if z['phase']==ph and (w==0 or int(z['w'])==w)]
            support.append(dict(phase=ph,w=w or 'all',conditions=len(selected),
                **{k:sum(int(z[k]) for z in selected) for k in ['initial','initial_full','extra','full','shortfall']},
                missing_conditions=sum(int(z['shortfall'])>0 for z in selected)))
    write(out/'worker-coverage.csv',support)
    trials=[];cols=[]
    def paired(n,w,x,y,comment,indices):
        left=[d[x][j] for j in indices];right=[d[y][j] for j in indices]
        u,v=median(left)/M,median(right)/M
        rng=random.Random(zlib.crc32(str((n,w,x,y,comment)).encode()))
        def delta(seq):
            return median([left[i] for i in seq])-median([right[i] for i in seq])
        k=len(indices)
        samples=sorted(delta(rng.choices(range(k),k=k)) for _ in range(2000))
        trials.append(dict(n=n,w=w,mode=comment,count=k,before=label(x),after=label(y),before_ms=u,after_ms=v,
            saved_ms=u-v,saved_pct=100*(1-v/u),speedup=u/v,ci_low=samples[49]/M,ci_high=samples[1949]/M))
    for n in N:
        def winner(vset,metric,w=0):
            return min((c for c in plan if c[0]==n and (not w or c[1]==w) and c[2] in vset and metric(c)!=math.inf),key=lambda c:(metric(c),c))
        sets=[['A'],['B'],V[2:]]
        for mode,measure in [('first_100',lambda c:median(d[c])/M),
                         ('full_100',lambda c:float(full[c]['p50_ms']) if int(full[c]['trials'])==100 else math.inf),
                         ('first50_selected',lambda c:median(d[c][:50])/M)]:
            if any(not any(c[0]==n and c[2] in z and measure(c)!=math.inf for c in plan) for z in sets):continue
            x,b,y=[winner(z,measure) for z in sets]
            cols.append(dict(n=n,mode=mode,cpu=label(x),B=label(b),new=label(y),cpu_ms=measure(x),B_ms=measure(b),new_ms=measure(y)))
            if mode=='first50_selected':
                for ref in [x,b]:paired(n,'any',ref,y,'select_1_50_compare_51_100',range(50,100))
        for w in W:
            for v in ['A','B']:
                paired(n,w,fixed64(n,w,v),fixed64(n,w,'E'),'T64_base',range(100))
    write(out/'controls.csv',trials)
    write(out/'sensitivity.csv',cols)
    return totals

def finish(out):
    totals=control(out)
    save(out/'results-info.json',dict(
        correctness=totals,table1="Direct code inspection of CUSPX and CU-XMSS and paper abstracts. Streaming SPHINCS+ and GPU Accelerated Keccak full text. CBPSPX abstract only. F layouts developed here.",
        table2="Select phase=precision for uninstrumented 100, screen and tune have 10 each, profile is diagnostic. Worker counts are requests. Raw active is actual union of productive workers. Device duration is command-buffer GPU interval.",
        table3="Same_T64 base keeps threadgroups, layout and loop unchanged except the indicated feature. best_measured minimizes precision p50 separately per N,W,variant. The subtraction is before minus after. Positive values save batch latency.",
        table4="Profile prep is pre+pack+classification+auth. No extra transpose. Read includes status, timestamp and result snapshot. Cross-check uninstrumented latency_p50_ms. Data layouts 1 row, 2 ends column, 3 paths column, 4 both.",
        table5="dispatch equals kernel count in one batch. submits, waits and active buffer bytes verified on the normal production path. Logical leaf intermediate is only active for D. One fixed pool allocates the maximum across all, including debug capacity.",
        table6="Best among retested cases over W. full_cpu, full_B and full_new evaluate the same chosen settings in the secondary data. See sensitivity.csv for freely reselecting each winner. N/p50 is serial batch throughput.",
        table7="Profile 10. p50 and within-trial share medians computed independently. CPU wait overlaps the GPU command interval. The final column in B and C is residual assembly, root check is part of cpu_path. A uses separate worker-summary.csv for sums. W1 B timing within interleaved loops.",
        table8="Counts repeated individual tests, not unique signatures. No comparisons of invalid encodings after early reject. Extra debug shader computes all 32 intermediates, C uses CPU path in release. A has no GPU intermediate checks.",
        labels="Worker / variant / T_chain / T_leaf / T_merkle / T_fused / tuning. Zero denotes unused. See protocol.json for e.g. full (leaf middle 6 blocks) vs r24 (permutation 24 rounds).",
        stats="Median. p95 nearest rank. Population SD. Paired percentile bootstrap of difference of two medians. 2000 joint round resamples. Sorted ranks 50 and 1950. Seeds in analyze.py and finish.py. Unadjusted exploratory comparisons. Controls include 50-50 round split sensitivity. No independence across machines or days assumed.",
        latency_samples="raw.csv and profile.csv exclude warmup and additional trials. attempts.csv preserves every call. Participation criterion is at least one real work item over the whole request per worker. Worker-coverage includes bounded top-ups. Isolate has no top-ups and no end-to-end interpretation.",
        bytes="Logical bytes calculated from allocation sizes and actual chain job counts for valid batches, not hardware traffic. Unified shared buffers, explicit CPU snapshot of result. No host-device bus byte claim. signature_input_bytes includes public key, vote and 1556-byte signature. One preallocated context per resident process.",
        cold_start="setup-*.csv thread pool + initial chain pipeline + scratch. pipelines-*.csv additional kernel lookups including library compilation on first miss. Driver caches and system Metal compiler cache may be warm. See probe*.log for preliminary standalone Metal compilation.",
        checks="SHA256SUMS covers archived data, tables, source, driver and exact release binary. Cargo scratch files excluded. No edits to previous tests or results.",
    ))
    if here.resolve()!=(out/'driver').resolve():
        shutil.copytree(here,out/'driver',dirs_exist_ok=True,ignore=shutil.ignore_patterns('__pycache__'))
    ps=[p for p in sorted(out.rglob('*')) if p.is_file() and (p.relative_to(out).parts[0]!='build' or p==out/'build/release/m2-verify')
        and p.name not in ['SHA256SUMS','.DS_Store'] and '__pycache__' not in p.parts]
    (out/'SHA256SUMS').write_text(''.join(f'{sha(p)}  {p.relative_to(out)}\n' for p in ps))
    print('validated',totals,'files',len(ps))

if __name__=='__main__':finish(Path(sys.argv[1]).resolve())
