"""Configure one deterministic Izar genesis, sign duties and compare each output."""
import csv, os, json, re, subprocess as sp, sys, argparse, statistics, hashlib
from pathlib import Path
from math import ceil
project=Path(__file__).resolve().parent.parent
params={'22':(32,1556),'23':(36,1894),'25':(40,2264)}
a=argparse.ArgumentParser()
a.add_argument('version',choices=params)
a.add_argument('--out',type=Path)
a.add_argument('--inspect',action='store_true')
a.add_argument('--init-only',action='store_true')
args=a.parse_args()
v=args.version
out=(args.out or project/('data/slot'+v)).resolve()
out.mkdir(parents=True,exist_ok=True)
bn,vc=[project/'bin'/(p+v) for p in ['bn','vc']]
pk,sig=params[v]
def run(binary,test,log,**env):
    if not args.inspect:
        with log.open('x') as f:
            sp.run([str(binary),test,'--ignored','--nocapture','--test-threads=1'],check=True,timeout=300,env={**os.environ,**env},stdout=f,stderr=sp.STDOUT)
    text=log.read_text()
    if 'test result: ok. 1 passed' not in text: raise ValueError(log)
    return text
def fields(s):return dict(i.split('=',1) for i in s.split()[1:])
log=out/'genesis.log'
if not args.inspect and log.exists():
    check=out/'bn.sha256'
    assert check.read_text().strip()==hashlib.sha256(bn.read_bytes()).hexdigest()
    raw=log.read_text()
    assert 'test result: ok. 1 passed' in raw
else:
    if not args.inspect:(out/'bn.sha256').write_text(hashlib.sha256(bn.read_bytes()).hexdigest())
    raw=run(bn,'orb_scale',log,ORB_BACKEND='cpu')
header,=[x for x in raw.splitlines() if x.startswith('ORB_SCALE ')]
print(header,flush=True)
config=fields(header)
assert [int(config[k]) for k in ('validators','core','orbit','slot','duties','actual_keys')]==[16000,7168,1024,1,256,256]
duties=[fields(s) for s in raw.splitlines() if s.startswith('ORB_DUTY ')]
assert len(duties)==len(set(d['index'] for d in duties))==len(set(d['pk'] for d in duties))==256
assert int(config['assigned_core'])==sum(d['core']=='true' for d in duties)
assert all(0<=int(d['index'])<16000 and len(bytes.fromhex(d['pk'][2:]))==pk for d in duties)
assign=out/'duties.csv'
assign.write_text(''.join(f"{d['index']},{d['committee']},{d['pk']},{d['core']}\n" for d in duties))
(out/'genesis.json').write_text(json.dumps(config,indent=2)+'\n')
if args.init_only:sys.exit()
dataset=None
samples={'cpu':[],'gpu':[]}
for i,b in enumerate(['cpu','gpu','gpu','cpu']):
    path=out/f'{i:02d}-{b}.csv'
    print(path,flush=True)
    log=run(vc,'izar_tests::orb_slot_sign',path.with_suffix('.log'),ORB_BACKEND=b,ORB_BENCH_CSV=str(path),ORB_SLOT_DUTIES=str(assign),ORB_BLOCK_ROOT=config['root'],ORB_GENESIS_ROOT=config['genesis'])
    assert f'ORB_SLOT backend={b} votes=256' in log
    with path.open() as f: rows=list(csv.DictReader(f))
    assert len(rows)==256
    for x,d in zip(rows,duties):
        assert x['index']==d['index'] and '0x'+x['pk']==d['pk'] and x['committee']==d['committee']
        assert len(bytes.fromhex(x['signature']))==sig and x['leaf']=='17'
        assert int(x['vc_ns'])>=int(x['sign_ns'])+int(x['db_ns'])+int(x['self_verify_ns'])
        assert (int(x['gpu_ns'])>0)==(int(x['submissions'])>0)==(b=='gpu')
    signed=''.join(f"{x['pk']},{x['root']},{x['signature']},{x['leaf']}\n" for x in rows)
    if dataset is None:dataset=signed
    assert signed==dataset
    samples[b].extend(rows)
(out/'votes.csv').write_text(dataset)
stats=[]
for metric in ['vc_ns','sign_ns','db_ns','self_verify_ns']:
    q={}
    for b in samples:
        vals=sorted(int(r[metric])/1e6 for r in samples[b])
        q[b+'_p50_ms']=statistics.median(vals)
        q[b+'_p95_ms']=vals[ceil(.95*len(vals))-1]
        q[b+'_max_ms']=vals[-1]
    row=dict(version=v,metric=metric,n=512,**q,ratio=q['cpu_p50_ms']/q['gpu_p50_ms'])
    print(row)
    stats.append(row)
with (out/'summary.csv').open('w') as f:
    w=csv.DictWriter(f,fieldnames=stats[0].keys()); w.writeheader(); w.writerows(stats)
