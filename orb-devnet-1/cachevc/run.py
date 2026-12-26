"""Run local-only disposable Lighthouse test keys, never production keys."""
import csv,json,os,random,subprocess as sp,sys,time,hashlib
from pathlib import Path
HERE=Path(__file__).resolve().parent
SIZES=[1,2,3,4,5,6,7,8,9,10,12,14,16,24,32,64,128,256]
# Balanced Williams orders. Rows 0/2 and 1/3 reverse all pairwise comparisons.
ORDERS=[(0,1,3,2),(1,2,0,3),(2,3,1,0),(3,0,2,1)]
LABELS=['cpu','gpu','cpu_cache','gpu_cache']
def schedule(kind):
    rng=random.Random(261226)
    rows=[]
    first,epoch={'smoke':(940,19000),'main':(110,12000),'full':(640,14000)}[kind]
    counts=[0]*256
    def add(phase,r,n,order):
        start,stride=rng.randrange(256),2*rng.randrange(128)+1
        step=len(rows)
        rows.append([step,phase,r,n,epoch+step,start,stride,*ORDERS[order]])
        for x in range(n): counts[(start+x*stride)%256]+=1
    # Every key is signed once to construct both caches, then once for warm-up.
    add(0,0,256,0)
    add(0,1,256,2)
    if kind=='smoke':
        add(1,0,1,0);add(1,0,8,2);add(3,0,16,1);add(1,0,256,3)
    if kind=='main':
        for r in range(20):
            plan=[(1,r,i,n) for i,n in enumerate(SIZES)]
            # Refill runs are distributed across time and use all four orders.
            if r%5==2:plan.extend((3,r//5,i,n) for i,n in enumerate(SIZES))
            rng.shuffle(plan)
            for phase,k,i,n in plan:add(phase,k,n,(i+k)%4)
    if kind=='full':
        other=[x for x in range(1,257) if x not in SIZES]
        for r in range(2):
            order=list(enumerate(other));rng.shuffle(order)
            for i,n in order:add(2,r,n,(i+2*r)%4)
    assert first+max(counts)<={'smoke':980,'main':320,'full':940}[kind]
    return first,rows
def run(kind,version):
    first,rows=schedule(kind)
    out=HERE/'raw'/kind/version
    out.mkdir(parents=True,exist_ok=False)
    with (out/'plan.csv').open('w') as f:
        w=csv.writer(f,lineterminator='\n')
        w.writerow('step phase round n epoch offset stride arm0 arm1 arm2 arm3'.split())
        w.writerows(rows)
    meta=HERE/'meta'/version
    g=json.loads((meta/'genesis.json').read_text())
    binary=HERE/'bin'/('vc'+version)
    env={k:v for k,v in os.environ.items() if not k.startswith(('ORB_','MULTI_','LEAN_','XMSS_'))}
    env.update(ORB_BACKEND='cpu',ORB_BLOCK_ROOT=g['root'],ORB_GENESIS_ROOT=g['genesis'],
        ORB_SLOT_DUTIES=str(meta/'duties.csv'),MULTI_PLAN=str(out/'plan.csv'),MULTI_DIR=str(out),MULTI_LEAF=str(first))
    cmd=[str(binary),'izar_tests::orb_multi_sign','--exact','--nocapture','--ignored','--test-threads=1']
    def thermal():
        p=HERE.parent/'bin'/'thermal'
        return sp.check_output([str(p)],text=True).strip() if p.exists() else ''
    start=time.time()
    print('Starting',kind,version,time.asctime(),flush=True)
    info=dict(binary_sha256=hashlib.sha256(binary.read_bytes()).hexdigest(),start=start,first_leaf=first,thermal_start=thermal())
    with (out/'run.log').open('w') as log:
        result=sp.run(cmd,env=env,stdout=log,stderr=sp.STDOUT)
    info.update(finish=time.time(),thermal_finish=thermal(),status=result.returncode)
    (out/'run.json').write_text(json.dumps(info,indent=2))
    print((out/'run.log').read_text()[-900:],round(time.time()-start,2),'s',flush=True)
    result.check_returncode()
if __name__=='__main__':
    for version in sys.argv[2:]:
        assert version in ('22','23','25')
        run(sys.argv[1],version)
