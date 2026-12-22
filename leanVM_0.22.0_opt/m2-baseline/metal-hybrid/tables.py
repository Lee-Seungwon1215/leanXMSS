from pathlib import Path
from audit import N,W,T,read,write
from analyze import cfg,stats
from build import save,here
import sys,csv,shutil,json
def tables(out,show):
    target=out/'tables'
    target.mkdir(exist_ok=True)
    def dump(num,header,a):
        path=target/f'{num}.csv'
        with path.open('w',newline='') as f:
            c=csv.writer(f)
            c.writerow(header.split())
            c.writerows(a)
        if show and (not str(num).startswith('4-') or num=='4-2048'):
            print(num,header)
            for row in a:print(' '.join(map(str,row)))
    r=read(out/'summary.csv')
    rs={cfg(x):x for x in r if x['phase']=='precision'}
    p={k:float(x['p50_ms']) for k,x in rs.items()}
    sweep={cfg(x):float(x['p50_ms']) for x in r if x['phase']=='screen'}
    best={n:min((k for k in p if k[0]==n and k[2]),key=p.get) for n in N}
    best_cpu={n:min((k for k in p if k[0]==n and k[2]==0),key=p.get) for n in N}
    stages={(cfg(x),x['stage']):(float(x['p50_ms']),float(x['share_p50_pct'])) for x in read(out/'stage-summary.csv')}
    labels=['pre','pack','classify','submit','wait','gpu','read','leaf','path','assemble','verify']
    dump(1,'N A B C D E F',[[n,*[f'{p[n,w,t]:.3f}' for t in [0,64] for w in W]] for n in N])
    b=[]
    for n in N:
        for w in W:
            c,g=p[n,w,0],p[n,w,64]
            b.append([n,w,f'{c:.3f}',f'{g:.3f}',f'{c-g:+.3f}',f'{100*(1-g/c):+.2f}',f'{c/g:.3f}'])
    dump(2,'N W CPU T64 delta_ms pct speedup',b)
    b=[]
    for n in N:
        for w in W:
            fastest=min(T,key=lambda t:sweep[n,w,t])
            confirmed=min((k[2] for k in p if k[:2]==(n,w) and k[2]),key=lambda t:p[n,w,t])
            b.append([n,w,*[f'{sweep[n,w,t]:.3f}' for t in T],fastest,confirmed])
    dump(3,'N W T32 T64 T128 T256 T512 screen_min_T precision_min_T',b)
    for n in N:
        b=[]
        for name in labels:
            row=[stages[(n,w,64),name][0] for w in W]
            b.append([name,*[f'{x:.4f}' for x in row],f'{100*(1-row[2]/row[0]):+.2f}'])
        dump(f'4-{n}','stage D E F pct_1_to_8',b)
    for n in N[2:]:
        k=best[n]
        b=[]
        for name in labels:
            x,y=stages[k,name]
            b.append([name,f'{x:.4f}',f'{y:.2f}'])
        dump(f'5-{n}-W{k[1]}-T{k[2]}','stage ms share',b)
    b=[]
    for n in N:
        _,wc,_=best_cpu[n]
        _,w,t=best[n]
        c,g=p[best_cpu[n]],p[best[n]]
        b.append([n,wc,f'{c:.3f}',w,t,f'{g:.3f}',f'{c/g:.3f}',round(1000*n/c),round(1000*n/g)])
    dump(6,'N Wcpu CPU Wgpu T GPU speedup cpu_per_s gpu_per_s',b)
    b=[]
    for n in N:
        for t in (0,64):
            a,c,d=[p[n,w,t] for w in W]
            b.append([n,'CPU' if t==0 else 'T64',f'{a:.3f}',f'{c:.3f}',f'{d:.3f}',f'{a/c:.3f}',f'{a/d:.3f}'])
    dump(7,'N type W1 W4 W8 W1_div_W4 W1_div_W8',b)
    if show:
        for name in ['control-summary','scheduling-summary','worker-summary']:
            print(name)
            for x in read(out/f'{name}.csv'):
                if x['n']=='2048' and x.get('t','64') in ('0','64') and x.get('stage','path') in ('path','cpu_verify'):print(' '.join(x.values()))
        for n in N:
            print('GPU 100x and p95 CPU8 vs GPU8',n,*[round(float(rs[n,w,64]['median_device_ms']),5) for w in W],*[round(float(rs[n,8,t]['p95_ms']),5) for t in (0,64)])
if __name__=='__main__':
    root=Path(sys.argv[1]).resolve()
    tables(root,False)
    tables(root/'full-participation',True)
    shutil.copy2(here/'tables.py',root/'driver/tables.py')
