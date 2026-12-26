"""Run local-only disposable Lighthouse test keys, never production keys."""
import csv,json,os,random,subprocess as sp,sys,time,hashlib
from pathlib import Path
HERE=Path(__file__).resolve().parent
SIZES=[1,2,3,4,5,6,7,8,9,10,12,14,16,24,32,64,128,256]
def schedule(kind):
    rng=random.Random(261226)
    rows=[]
    first,epoch,rounds,group={'smoke':(980,9000,1,[1,8,16,256]),'main':(32,100,20,SIZES),'full':(320,2000,2,[x for x in range(1,257) if x not in SIZES])}[kind]
    counts=[0]*256
    def add(phase,r,n,order):
        start,stride=rng.randrange(256),2*rng.randrange(128)+1
        step=len(rows)
        rows.append([step,phase,r,n,epoch+step,start,stride,order])
        for x in range(n): counts[(start+x*stride)%256]+=1
    for k in range(2): add(0,k,16,k)
    for r in range(rounds):
        order=list(enumerate(group))
        rng.shuffle(order)
        for i,n in order: add(1 if kind!='full' else 2,r,n,(i+r)%2)
    assert first+max(counts)<={'smoke':1024,'main':320,'full':970}[kind]
    return first,rows
def run(kind,version):
    first,rows=schedule(kind)
    out=HERE/'raw'/kind/version
    out.mkdir(parents=True,exist_ok=False)
    with (out/'plan.csv').open('w') as f:
        w=csv.writer(f,lineterminator='\n')
        w.writerow('step phase round n epoch offset stride first'.split())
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
