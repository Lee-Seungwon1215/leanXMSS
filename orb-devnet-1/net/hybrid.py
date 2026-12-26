"""Replicate the network check in a balanced order across three execution choices."""
from run_pair import HOME, execute, parse, write_csv
from types import SimpleNamespace
from statistics import median
import sys, subprocess
args=SimpleNamespace(gpu_rx=False,bin_dir=HOME/'bin',transport='gossipsub',timeout=240)
root=HOME/'data/hybrid'
root.mkdir(exist_ok=True)
raw=[]; summary=[]
for v in ['25','22','23']:
    d=root/v
    d.mkdir(exist_ok=True)
    evidence={}
    group=[]
    for pos,mode in enumerate(['CC','GC','GG','GG','GC','CC']):
        backend='cpu' if mode[0]=='C' else 'gpu'
        args.gpu_rx=mode[1]=='G'
        path=d/f'{pos}-{mode}.log'
        print(path.name,v,flush=True)
        if '--inspect' not in sys.argv:
            with (d/'thermal.csv').open('a') as f:
                subprocess.run([str(HOME/'bin/thermal')],stdout=f,check=True)
            execute(args,v,backend,path)
        batch=parse(path.read_text(),v,backend,'gossipsub',args.gpu_rx)
        assert len(batch)==4
        for row in batch:
            key=row['attester']
            observed=tuple(row[k] for k in ('head','vote_root','slot1','slot2','topic','ssz_bytes','included'))
            assert evidence.setdefault(key,observed)==observed
            assert row['rx_backend']==('gpu' if args.gpu_rx else 'cpu')
            group.append(dict(mode=mode,run=pos,**row))
    assert len(evidence)==4
    raw.extend(group)
    write_csv(d/'votes.csv',group)
    for field in ['vc_ns','verify_ns','sign_to_ack_ns']:
        samples={m:[a[field]/1e6 for a in group if a['mode']==m] for m in ['CC','GC','GG']}
        med={m:median(vals) for m,vals in samples.items()}
        summary.append(dict(version='0.'+v,metric=field,n=8,**med,cpu_over_mixed=med['CC']/med['GC'],both_over_mixed=med['GG']/med['GC']))
    print(summary[-1],flush=True)
write_csv(root/'votes.csv',raw)
write_csv(root/'summary.csv',summary)
