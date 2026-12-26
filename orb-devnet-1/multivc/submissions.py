"""Group signing measurements with exactly the same number of B3 submissions."""
import csv, sys, collections
from pathlib import Path
from analyze import HERE,save,SIG
def summarize(versions,target):
    rows=[]
    for v in versions:
        base=HERE/'raw'/'main'/v
        n={r['step']:int(r['n']) for r in csv.DictReader((base/'batches.csv').open()) if int(r['phase'])==1}
        buckets=collections.defaultdict(lambda:collections.Counter())
        for z in csv.DictReader((base/'traces.csv').open()):
            if z['step'] not in n or z['backend']!='gpu':continue
            N=n[z['step']]
            for group in [min(int(z['submissions']),4),0]:
                b=buckets[N,group]
                b['jobs']+=1
                for f in ('hashes','sign_ns','trial_ns','gpu_ns','submissions'):
                    b[f]+=int(z[f])
        for (N,g),b in sorted(buckets.items()):
            count=b['jobs']
            rows.append(dict(version='0.'+v,n=N,submissions=('all','1','2','3','4+')[g],signatures=count,
                mean_commands=b['submissions']/count,mean_hashes=b['hashes']/count,
                sign_ms=b['sign_ns']/count/1e6,trial_host_ms=b['trial_ns']/count/1e6,device_ms=b['gpu_ns']/count/1e6,
                host_minus_device_ms=(b['trial_ns']-b['gpu_ns'])/count/1e6))
    save(target/'submissions.csv',rows)
if __name__=='__main__':summarize(list(SIG), HERE/'tables')
