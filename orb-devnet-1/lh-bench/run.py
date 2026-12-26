#!/usr/bin/env python3
"""Run and compare isolated Lighthouse validator-store CPU/Metal test processes."""
import argparse
from collections import defaultdict
import csv
import json
from math import ceil
import os
from pathlib import Path
import statistics
import subprocess

TEST = 'izar_tests::orb_leanxmss_benchmark'
TIERS = ('vc_ns','db_ns','sign_ns','self_verify_ns','recheck_ns')
SIZES = {1556: ('0.22', 32), 1894: ('0.23',36), 2264: ('0.25',40)}


def check(ok, context):
    if not ok:
        raise ValueError(context)


def load(path, backend):
    with path.open(encoding='utf-8-sig', newline='') as f:
        rows = list(csv.DictReader(f))
    check(rows, f'No samples in {path}')
    seen = set()
    for i, row in enumerate(rows):
        context = f'{path} row {i+1}'
        check(row['backend'] == backend, context + ' backend')
        check(row['phase'] in ('warm','measure'), context + ' phase')
        check(int(row['ordinal']) == i and int(row['leaf']) == i+1, context + ' leaf sequence')
        check(all(int(row[k]) > 0 for k in TIERS),context + ' nonpositive time')
        check(int(row['vc_ns']) >= sum(int(row[k]) for k in TIERS[1:4]), context + ' overlap')
        check(row['signing_root'] not in seen, context + ' repeated root')
        seen.add(row['signing_root'])
        check(len(bytes.fromhex(row['signing_root'])) == 32,context + ' signing root size')
        size = int(row['signature_bytes'])
        version, pk = SIZES[size]
        check(len(bytes.fromhex(row['pubkey'])) == pk,context + ' public key size')
        check(len(bytes.fromhex(row['signature'])) == size,context + ' signature size')
        if backend=='gpu':
            check(row['bundled']=='true' and int(row['generated_leaves'])==1024,context + ' missing B3')
            check(int(row['gpu_ns'])>0 and int(row['submissions'])>0,context + ' Metal timings')
            check(int(row['hashes'])>0 and int(row['hashes'])%16384 == 0,context + ' slicing')
        else:
            check(row['bundled']=='false' and not any(int(row[k]) for k in ('gpu_ns','submissions')),context + ' Metal in CPU')
        if i:
            check(int(row['epoch'])==int(rows[i-1]['epoch'])+1,context + ' epoch sequence')
            check(int(row['slot'])>int(rows[i-1]['slot']),context + ' slot sequence')
            check(row['pubkey']==rows[0]['pubkey'],context + ' key changed')
    return rows


def write(path, rows):
    with path.open('w', newline='', encoding='utf-8') as f:
        w=csv.DictWriter(f, list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def quantiles(ns):
    a=sorted(ns)
    return statistics.median(a)/1e6, a[ceil(len(a)*.95)-1]/1e6


def analyze(out, pairs):
    pooled = defaultdict(list)
    diffs = []
    results = []

    def summarize(pair, version, data):
        for bucket in TIERS:
            c50,c95=quantiles(data['cpu',bucket])
            g50,g95=quantiles(data['gpu',bucket])
            results.append(dict(pair=pair, version=version, phase=bucket[:-3], n=len(data['cpu',bucket]),
                                cpu_p50_ms=c50, gpu_p50_ms=g50, cpu_p95_ms=c95, gpu_p95_ms=g95,
                                cpu_over_gpu_p50=c50/g50, cpu_over_gpu_p95=c95/g95,
                                p50_cut_pct=100*(1-g50/c50), p95_cut_pct=100*(1-g95/c95)))
    unique=set()
    versions=set()
    for pair,(cpu,gpu) in enumerate(pairs):
        a,b=load(cpu,'cpu'),load(gpu,'gpu')
        check(len(a)==len(b), f'unmatched count {cpu} vs {gpu}')
        now=defaultdict(list)
        for x,y in zip(a,b):
            for k in ('phase','ordinal','key_id','epoch','slot','leaf','signing_root','signature_bytes','pubkey','signature'):
                check(x[k]==y[k], f"Pair {pair}, row {x['ordinal']} differs in {k}")
            version=SIZES[int(x['signature_bytes'])][0]
            versions.add(version)
            check(len(versions)==1,'Keep versions in separate directories')
            if x['phase']!='measure':
                continue
            item = (x['pubkey'], x['leaf'])
            check(item not in unique,f"Reused measured input across pairs, pair {pair}, leaf {x['leaf']}")
            unique.add(item)
            d=dict(version=version,pair=pair,key_id=x['key_id'],ordinal=x['ordinal'],epoch=x['epoch'],slot=x['slot'],leaf=x['leaf'])
            for backend,row in [('cpu',x), ('gpu',y)]:
                for k in TIERS:
                    t=int(row[k])
                    pooled[backend,k].append(t)
                    now[backend,k].append(t)
                    d[backend+'_'+k]=t
            d.update(gpu_ns=y['gpu_ns'],submissions=y['submissions'],hashes=y['hashes'])
            diffs.append(d)
        check(bool(now), f'No measured calls at pair {pair}')
        summarize(pair,version,now)
    check(bool(versions), 'At least one pair required')
    summarize('all',version,pooled)
    write(out/'matched.csv',diffs)
    write(out/'summary.csv',results)
    for item in results[-len(TIERS):]:
        print(f"{item['version']} {item['phase']} n={item['n']} CPU p50/p95 {item['cpu_p50_ms']:.5f}/{item['cpu_p95_ms']:.5f} ms, GPU run {item['gpu_p50_ms']:.5f}/{item['gpu_p95_ms']:.5f} ms, ratio of p50 {item['cpu_over_gpu_p50']:.3f}")
    print('All paired public keys, roots, assigned leaf numbers and signatures match.')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('testbinary',type=Path)
    parser.add_argument('out',type=Path)
    parser.add_argument('--gpu-binary',type=Path,help='optional separate executable for the GPU run')
    parser.add_argument('--pairs',type=int,default=4)
    parser.add_argument('--count',type=int,default=96)
    parser.add_argument('--warm',type=int,default=8)
    parser.add_argument('--gap-ms',type=int,default=0)
    parser.add_argument('--key',type=int,default=61,help='starting synthetic test key ID, incremented per pair')
    parser.add_argument('--first',choices=('cpu','gpu'),default='cpu')
    parser.add_argument('--inspect',action='store_true',help='only recheck previous CSV files')
    args=parser.parse_args()
    check(0<=args.key<256 and 1<=args.pairs<=256-args.key,'invalid synthetic key range')
    check(0<args.count<=1023 and 0<=args.warm<=1023-args.count,'invalid sample count')
    check(args.gap_ms>=0,'negative gap')
    out=args.out.resolve()
    out.mkdir(exist_ok=True,parents=True)
    pairs=[]
    bins=dict(cpu=args.testbinary.resolve(),gpu=(args.gpu_binary or args.testbinary).resolve())
    schedule=[]
    for i in range(args.pairs):
        files={b:out/f'{i:02d}-{b}.csv' for b in bins}
        pairs.append((files['cpu'],files['gpu']))
        if args.inspect:
            continue
        order=['cpu','gpu']
        if (args.first=='gpu') ^ (i%2==1):
            order.reverse()
        for b in order:
            path=files[b]
            check(not path.exists(), f'Use an empty output directory, found {path}')
            env=dict(ORB_BACKEND=b, ORB_BENCH_CSV=str(path), ORB_BENCH_KEY=str(i+args.key),
                     ORB_BENCH_GAP_MS=str(args.gap_ms), ORB_BENCH_WARM=str(args.warm),
                     ORB_BENCH_COUNT=str(args.count))
            cmd=[str(bins[b]),TEST,'--ignored','--exact','--test-threads=1','--nocapture']
            schedule.append(dict(pair=i,command=cmd,environment=env))
    if schedule:
        (out/'schedule.json').write_text(json.dumps(schedule,indent=2)+'\n')
    for entry in schedule:
        env=entry['environment']
        path=Path(env['ORB_BENCH_CSV'])
        print('Starting',path.name,flush=True)
        with path.with_suffix('.log').open('w', encoding='utf-8') as stream:
            subprocess.run(entry['command'],env={**os.environ,**env},stdout=stream,stderr=subprocess.STDOUT,check=True)
        rows=load(path,env['ORB_BACKEND'])
        check(len(rows)==args.count+args.warm,path)
        check(sum(r['phase']=='measure' for r in rows)==args.count,path)
    analyze(out,pairs)


if __name__=='__main__':
    main()
