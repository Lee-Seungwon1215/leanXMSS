import subprocess as sp,json,sys,csv,shutil,time
from pathlib import Path
from build import repo,head,sha,save,snapshot,here
N=[128,256,512,1024,2048]
W=[1,4,8]
T=[32,64,128,256,512]
def read(f):
    with f.open(encoding='utf-8-sig') as fp:return list(csv.DictReader(fp))
def write(f,rows):
    with f.open('w',newline='') as fp:
        out=csv.DictWriter(fp,fieldnames=list(rows[0]))
        out.writeheader()
        out.writerows(rows)
def guard(out):
    m=json.loads((out/'manifest.json').read_text())
    assert m['head']==sp.check_output(['git','rev-parse','HEAD'],cwd=repo,text=True).strip()==head
    assert sha(out/'inputs.bin')==m['inputs_sha256']
    assert sha(m['binary'])==m['binary_sha256']
    assert all(sha(out/'src'/k)==v for k,v in m['source_sha256'].items())
    assert snapshot()[0]==json.loads((out/'original-sha256.json').read_text())
    return m
def audit(out):
    m=guard(out)
    assert not (out/'started').exists()
    shutil.copy2(here/'audit.py',out/'driver/audit.py')
    with (out/'hardware.txt').open('w') as f:
        for cmd in [['sw_vers'],['uname','-m'],['sysctl','machdep.cpu.brand_string','hw.memsize','hw.ncpu','hw.perflevel0.logicalcpu','hw.perflevel1.logicalcpu'],['system_profiler','SPDisplaysDataType']]:
            sp.run(cmd,stdout=f,check=True)
    rows=[]
    with (out/'audit.log').open('a') as f:
        for w in W:
            r=sp.run([m['binary'],str(out),str(w),'audit'],stdout=sp.PIPE,stderr=sp.STDOUT,text=True)
            print(r.stdout,file=f,flush=True)
            print(r.stdout,flush=True)
            r.check_returncode()
            rows.extend(read(out/f'audit-{w}.csv'))
    dev=[read(out/f'device-audit-{w}.csv')[0] for w in W]
    assert len({(d['width'],d['limit'],d['device']) for d in dev})==1
    limit=int(dev[0]['limit'])
    assert len(rows)==15*(1+sum(t<=limit for t in T)) and all(r['ok']=='true' for r in rows)
    write(out/'correctness.csv',rows)
    save(out/'audit.json',dict(binary=m['binary_sha256'],devices=dev,conditions=len(rows),
        exclusions={t:f'kernel limit {limit}' for t in T if t>limit},
        checked='CPU reference compared outside timing, each position. W=1 original compact recover, W>1 post-wait copy and exact sorted job list. All workers: official KAT + 11 known rejects, 12 mixed rejects/N, empty, all invalid, tails 1/3/7/17/129/513. Atomic visit audit of CPU and parallel GPU task claims.',
        rejects=[line.split()[0] for line in (out/'src/crates/lean_xmss/tests/lean_xmss/known_answer_rejects.hex').read_text().splitlines()],
        valid_end_digests_compared=sum(int(r['ends_compared']) for r in rows),limit=limit))
    print('PASS',len(rows),'conditions',dev,flush=True)
if __name__=='__main__':audit(Path(sys.argv[1]).resolve())
