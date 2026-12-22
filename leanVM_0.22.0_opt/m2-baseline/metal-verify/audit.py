from build import *
import time
tunes={'base':('orig','base'),'fixed':('base','base'),'part':('part','base'),'full':('full','base'),'r4':('r4','base'),'r24':('r24','base'),
       'p4':('orig','part'),'p32':('orig','full'),'mask':('orig','mask'),'fixedmask':('base','mask'),'fullmask':('full','mask')}
def variants(v):
    if v in ('A','B'):return ['base']
    if v=='C':return list(tunes)[:6]
    if v=='D':return list(tunes)[:9]
    if v=='E':return list(tunes)
    return ['base','fixed','full']
def names(c):
    n,w,v,a,b,d,e,t=c
    l,m=tunes[t]
    layout=int(v[1]) if v.startswith('F') else 1
    return ('chain_column' if layout%2==0 else 'verify_indexed',f'leaf_only_{l}',f'path_only_{m}',f'fused_{layout}_{l}_{m}')
def reason(c,lim):
    return ', '.join(f'{k} max {lim[k]} < {t}' for k,t in zip(names(c),c[3:7]) if t and lim[k]<t)
def fixed(c):return all(x in [0,64] for x in c[3:7])
def request(c):return ' '.join(map(str,(c[0],*c[2:])))
def audit(out):
    m=verify(out)
    assert not (out/'started').exists()
    begin=time.monotonic()
    shutil.copy2(here/'audit.py',out/'driver/audit.py')
    env,full=env_for(out)
    with (out/'hardware.log').open('w') as log:
        for c in [['sw_vers'],['uname','-m'],['sysctl','machdep.cpu.brand_string','hw.memsize','hw.ncpu','hw.perflevel0.logicalcpu','hw.perflevel1.logicalcpu'],['system_profiler','SPDisplaysDataType']]:
            sp.run(c,stdout=log,check=True)
    if not (out/'probe').exists():
        sp.run(['xcrun','--sdk','macosx','swiftc',str(here/'probe.swift'),'-o',str(out/'probe')],env=full,check=True)
    with (out/'hardware.log').open('a') as f:sp.run([str(out/'probe')],check=True,stdout=f)
    def launch(w,mode):
        p=sp.run([m['binary'],str(out),str(w),mode],text=True,stdout=sp.PIPE,stderr=sp.STDOUT)
        with (out/'audit.log').open('a') as f:f.write(p.stdout)
        print(p.stdout[:1300],round(time.monotonic()-begin,1),'s',flush=True)
        p.check_returncode()
    launch(1,'list')
    lim={r['name']:int(r['limit']) for r in read(out/'pipelines-list-1.csv')}
    eligible=[c for c in configs() if not reason(c,lim)]
    write(out/'eligible.csv',map(fields,eligible))
    blocked=[dict(**fields(c),reason=reason(c,lim)) for c in configs() if reason(c,lim)]
    if blocked:write(out/'unsupported.csv',blocked)
    else:(out/'unsupported.csv').write_text(','.join(keys)+',reason\n')
    print('Base conditions',len(eligible),'excluded',len(blocked),flush=True)
    results=[]
    for w in W:
        # Multiple T values are tested at actual batch N. Extra boundary and malformed
        # fixtures, including the systematic loop variants, run at fixed T64.
        extra=[(0,*c[1:-1],t) for c in eligible if c[0]==128 and c[1]==w and fixed(c) for t in variants(c[2])]
        plan=extra+[c for c in eligible if c[1]==w]
        (out/f'check-{w}.txt').write_text('\n'.join(map(request,plan))+'\n')
        launch(w,'audit')
        sub=read(out/f'audit-{w}.csv')
        assert len(sub)==len(extra)*12+len(plan)-len(extra)
        results+=sub
    assert all(not int(r[k]) for r in results for k in ('intermediate_errors','verdict_errors','gpu_errors','fallback'))
    write(out/'correctness.csv',results)
    summary=[]
    for v in V:
        rows=[r for r in results if r['variant']==v]
        summary.append(dict(variant=v,batches=len(rows),**{k:sum(int(r[k]) for r in rows) for k in list(rows[0])[8:]}))
    write(out/'table8.csv',summary)
    save(out/'audit.json',dict(binary_sha256=m['binary_sha256'],actual_inputs=sha(out/'inputs.bin'),edge_inputs=sha(out/'edge-votes.bin'),
        base_cases=len(eligible),unsupported=len(blocked),tests=len(results),limits=lim,device='Apple M2',
        per_worker_suites=['official 1 valid and 11 invalid KAT','pruned single-leaf 18 different indices including deterministic pseudorandom xorshift32 seed 0x6a09e667','all invalid official plus mid-path corruption and key swap','132 and 134 invalid sum','mixed valid/invalid alternating','empty','nondivisible tail batches 1 3 7 17 129 513'],
        comparisons='Actual chain outputs including inactive slots. C/D actual leaves, D/E/F actual roots. C/D/E/F validation-only debug entry collects leaf plus 32 ancestors. Invalid codewords are excluded from intermediate comparisons. Each individual and whole batch verdict compared. Per-stage claim visit checks. Debug dispatches excluded from timings.',
        duration_s=time.monotonic()-begin))
    verify(out)
if __name__=='__main__':audit(Path(sys.argv[1]).resolve())
