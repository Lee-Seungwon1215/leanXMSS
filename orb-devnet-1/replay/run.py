#!/usr/bin/env python3
"""Replay 384 measured Lighthouse VC signatures on CPU and Metal. No key material is required."""
from pathlib import Path
import argparse
import csv
import hashlib
import json
from math import ceil
import os
from statistics import median
import subprocess

TEST = 'orb_replay::verify_vc_batch'
VERSIONS = {1556: ('0.22', 32), 1894: ('0.23', 36), 2264: ('0.25', 40)}
COPY = ('key_id', 'phase', 'ordinal', 'slot', 'epoch', 'leaf', 'signature_bytes',
        'signing_root', 'pubkey', 'signature')


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def read_csv(path):
    with path.open(newline='', encoding='utf-8-sig') as f:
        return list(csv.DictReader(f))


def corpus(source):
    # Exactly one copy of each matched pair, ordered by epoch then key. This
    # avoids e.g. a contiguous run of 96 rows from just the first synthetic key.
    votes = []
    keys = set()
    seen = set()
    widths = set()
    for i in range(4):
        files = [source / f'{i:02d}-{b}.csv' for b in ('cpu', 'gpu')]
        cpu, gpu = map(read_csv, files)
        check(len(cpu) == len(gpu) == 104, f'expected 8 warm + 96 measured records in {files}')
        keys.add(cpu[0]['pubkey'])
        for pos, (x, y) in enumerate(zip(cpu, gpu)):
            where = f'VC pair {i} row {pos}'
            check(x['backend'] == 'cpu' and y['backend'] == 'gpu', where)
            check(all(x[k] == y[k] for k in COPY), f'CPU/GPU input or result mismatch {where}')
            check(x['phase'] == ('warm' if pos < 8 else 'measure'), where)
            check(int(x['ordinal']) == pos and int(x['leaf']) == pos+1, where)
            check(x['pubkey'] == cpu[0]['pubkey'], where)
            if x['phase'] != 'measure':
                continue
            width = int(x['signature_bytes'])
            widths.add(width)
            item = (x['pubkey'], x['leaf'])
            check(item not in seen, f'duplicate leaf {where}')
            seen.add(item)
            check(len(bytes.fromhex(x['pubkey'])) == VERSIONS[width][1], where)
            check(len(bytes.fromhex(x['signing_root'])) == 32, where)
            check(len(bytes.fromhex(x['signature'])) == width, where)
            votes.append((pos, i, f"0x{x['pubkey']},0x{x['signing_root']},0x{x['signature']},{x['leaf']}\n"))
    check(len(widths) == 1 and len(keys) == 4 and len(seen) == 384, 'invalid replay input set')
    return widths.pop(), ''.join(line for _, _, line in sorted(votes)).encode('ascii')


def summarize(rows, width, pairs, warm):
    summary = []
    check(len(rows) == 2 * (pairs + warm), 'unexpected raw sample count')
    for n in (1, 256):
        sample = [r for r in rows if int(r['batch']) == n]
        check(len(sample) == pairs + warm, f'incomplete n={n}')
        for index, row in enumerate(sample):
            pair = index if index < warm else index-warm
            check(row['phase'] == ('warm' if index < warm else 'measure'), row)
            check(int(row['signature_bytes']) == width and int(row['pair']) == pair, row)
            check(int(row['offset']) == (index*89) % 384, row)
            check(row['order'] == ('BA' if pair % 2 else 'AB'), row)
            check(int(row['gpu_rows']) == n, row)
            check(all(int(row[k]) > 0 for k in ('cpu_ns', 'gpu_wall_ns', 'gpu_ns', 'gpu_threads')), row)
        data = sample[warm:]
        s = dict(version=VERSIONS[width][0], batch=n, pairs=len(data))
        for column, prefix in [('cpu_ns', 'cpu'), ('gpu_wall_ns', 'gpu'), ('gpu_ns', 'device')]:
            times = sorted(int(r[column]) for r in data)
            s[prefix + '_p50_ms'] = median(times) / 1e6
            s[prefix + '_p95_ms'] = times[ceil(len(times)*0.95)-1] / 1e6
        for p in ('p50', 'p95'):
            c, g = s[f'cpu_{p}_ms'], s[f'gpu_{p}_ms']
            s['cpu_over_gpu_' + p] = c/g
            s[p + '_cut_pct'] = 100 * (1-g/c)
        s['paired_gpu_wins'] = sum(int(r['gpu_wall_ns']) < int(r['cpu_ns']) for r in data)
        summary.append(s)
        print(f"{s['version']} batch={n} pairs={pairs} CPU p50/p95 {s['cpu_p50_ms']:.6f}/{s['cpu_p95_ms']:.6f} ms, "
              f"GPU p50/p95 {s['gpu_p50_ms']:.6f}/{s['gpu_p95_ms']:.6f} ms, speedup {s['cpu_over_gpu_p50']:.4f}x")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('binary', type=Path, help='Lighthouse xmss crate unit-test binary')
    parser.add_argument('vc', type=Path, help='VC results with 4 CPU/GPU pairs, 8 warm + 96 measured per pair')
    parser.add_argument('output', type=Path)
    parser.add_argument('--pairs', type=int, default=80)
    parser.add_argument('--warm', type=int, default=8)
    parser.add_argument('--inspect', action='store_true', help='check and summarize existing samples')
    args = parser.parse_args()
    check(args.pairs >= 80 and args.pairs % 2 == 0, 'use an even number of pairs >= 80')
    check(args.warm >= 0 and args.warm % 2 == 0, 'use an even number of warm-ups')
    width, payload = corpus(args.vc)
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    fixture, raw, log = out/'votes.csv', out/'raw.csv', out/'replay.log'
    if args.inspect:
        check(fixture.read_bytes() == payload, 'replay fixture differs from VC signatures')
    else:
        check(not any((out / n).exists() for n in ('raw.csv', 'votes.csv', 'replay.log', 'summary.csv', 'run.json')),
              'use a new output directory')
        fixture.write_bytes(payload)
        command = [str(args.binary.resolve()), TEST, '--ignored', '--exact', '--nocapture', '--test-threads=1']
        settings = dict(ORB_REPLAY_INPUT=str(fixture), ORB_REPLAY_OUTPUT=str(raw),
                        ORB_REPLAY_PAIRS=str(args.pairs), ORB_REPLAY_WARM=str(args.warm))
        meta = dict(command=command, environment=settings, source=str(args.vc.resolve()),
                    corpus_sha256=hashlib.sha256(payload).hexdigest(), version=VERSIONS[width][0],
                    backend='Sorted,64,256,Fused,64', isolated_threads=True, schedule='ABBA')
        (out/'run.json').write_text(json.dumps(meta, indent=2)+'\n')
        with log.open('w') as stream:
            subprocess.run(command, env={**os.environ, **settings}, stdout=stream, stderr=subprocess.STDOUT, check=True)
    output = log.read_text()
    for flag in ('false', 'true'):
        check(f'ORB_PREFLIGHT gpu={flag} valid=384 altered_rejected=2' in output, f'missing preflight {flag}')
    check('1 passed' in output and '0 failed' in output, 'test count')
    result = summarize(read_csv(raw), width, args.pairs, args.warm)
    with (out/'summary.csv').open('w', newline='') as stream:
        writer = csv.DictWriter(stream, list(result[0]))
        writer.writeheader()
        writer.writerows(result)


if __name__ == '__main__':
    main()
