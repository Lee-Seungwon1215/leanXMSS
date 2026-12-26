#!/usr/bin/env python3
"""Verify a single committee fixture of 256 distinct keys on the same signing root.

Input must contain exactly 256 headerless CSV rows with fields
pubkey,signing_root,signature,17. Use lowercase hex without 0x.
The 256-wide trials rotate the same votes, not 80 independent slots.
"""
import argparse
import csv
import hashlib
import json
from math import ceil
import os
from pathlib import Path
from statistics import median
import subprocess

from run import TEST, VERSIONS, check, read_csv


def slot_corpus(source):
    keys = set()
    roots = set()
    widths = set()
    lines = []
    raw = source.read_bytes()
    for i, line in enumerate(raw.decode('ascii').splitlines(), start=1):
        location = f'{source} line {i}'
        cols = line.split(',')
        check(len(cols) == 4, f'{location} expected pk,root,signature,leaf')
        pk, root, signature, leaf = cols
        check(leaf == '17', f'{location} leaf must be 17')
        sig = bytes.fromhex(signature)
        width = len(sig)
        check(width in VERSIONS, f'{location} unexpected signature width {width}')
        for field, size in ((pk, VERSIONS[width][1]), (root, 32), (signature, width)):
            check(len(field) == 2 * size and bytes.fromhex(field).hex() == field,
                  f'{location} expected {size} lower-case hex bytes')
        endian = 'big' if width == 2264 else 'little'
        check(int.from_bytes(sig[:4], endian) == 17, f'{location} signature index mismatch')
        check(pk not in keys, f'{location} duplicate voter')
        keys.add(pk)
        roots.add(root)
        widths.add(width)
        lines.append(f'0x{pk},0x{root},0x{signature},17\n')
    check(len(keys) == 256, f'expected 256 distinct public keys, found {len(keys)}')
    check(len(roots) == 1 and len(widths) == 1, 'expected a single signing root and version')
    return widths.pop(), roots.pop(), hashlib.sha256(raw).hexdigest(), ''.join(lines).encode('ascii')


def summarize(rows, width, pairs, warm):
    check(len(rows) == 2 * (warm + pairs), 'unexpected raw sample count')
    result = []
    for n in (1, 256):
        samples = [r for r in rows if int(r['batch']) == n]
        check(len(samples) == warm + pairs, f'incomplete batch={n}')
        for i, r in enumerate(samples):
            p = i if i < warm else i - warm
            check(r['phase'] == ('warm' if i < warm else 'measure'), r)
            check(int(r['signature_bytes']) == width and int(r['pair']) == p, r)
            check(int(r['offset']) == (89*i) % 256, r)
            check(r['order'] == ('BA' if p % 2 else 'AB') and int(r['gpu_rows']) == n, r)
            check(all(int(r[k]) > 0 for k in ('cpu_ns', 'gpu_wall_ns', 'gpu_ns', 'gpu_threads')), r)
        data = samples[warm:]
        s = dict(version=VERSIONS[width][0], batch=n, pairs=len(data))
        for column, prefix in [('cpu_ns', 'cpu'), ('gpu_wall_ns', 'gpu'), ('gpu_ns', 'device')]:
            ordered = sorted(int(r[column]) for r in data)
            s[prefix + '_p50_ms'] = median(ordered)/1e6
            s[prefix + '_p95_ms'] = ordered[ceil(.95*len(ordered))-1]/1e6
        for label in ('p50', 'p95'):
            c = s[f'cpu_{label}_ms']
            g = s[f'gpu_{label}_ms']
            s['cpu_over_gpu_' + label] = c/g
            s[label + '_cut_pct'] = 100*(1-g/c)
        s['paired_gpu_wins'] = sum(int(r['gpu_wall_ns']) < int(r['cpu_ns']) for r in data)
        result.append(s)
        print(f"{s['version']} batch={n} pairs={pairs} CPU p50/p95 {s['cpu_p50_ms']:.6f}/{s['cpu_p95_ms']:.6f} ms, "
              f"GPU p50/p95 {s['gpu_p50_ms']:.6f}/{s['gpu_p95_ms']:.6f} ms, speedup {s['cpu_over_gpu_p50']:.4f}x")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('binary', type=Path, help='Lighthouse xmss crate unit-test binary')
    parser.add_argument('votes', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--pairs', type=int, default=80)
    parser.add_argument('--warm', type=int, default=8)
    parser.add_argument('--inspect', action='store_true', help='check and summarize existing samples')
    a = parser.parse_args()
    check(a.pairs >= 80 and a.pairs % 2 == 0, 'use an even number of pairs >= 80')
    check(a.warm >= 0 and a.warm % 2 == 0, 'use an even number of warm-ups')
    width, root, source_digest, payload = slot_corpus(a.votes)
    out = a.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    fixture, raw, log, metadata, table = (out / name for name in
        ('votes.csv', 'raw.csv', 'replay.log', 'run.json', 'summary.csv'))
    if a.inspect:
        check(fixture.read_bytes() == payload, 'replay corpus mismatch')
        meta = json.loads(metadata.read_text())
        check(meta['source_sha256'] == source_digest, 'original vote file changed')
        check(meta['environment']['ORB_REPLAY_SLOT'] == '1', 'wrong replay mode')
    else:
        check(not any(f.exists() for f in (fixture, raw, log, metadata, table)), 'use a new output directory')
        fixture.write_bytes(payload)
        command = [str(a.binary.resolve()), TEST, '--ignored', '--exact', '--nocapture', '--test-threads=1']
        settings = dict(ORB_REPLAY_INPUT=str(fixture), ORB_REPLAY_OUTPUT=str(raw), ORB_REPLAY_SLOT='1',
                        ORB_REPLAY_PAIRS=str(a.pairs), ORB_REPLAY_WARM=str(a.warm))
        meta = dict(command=command, environment=settings, source=str(a.votes.resolve()),
                    source_sha256=source_digest, corpus_sha256=hashlib.sha256(payload).hexdigest(),
                    version=VERSIONS[width][0], signing_root=root, keys=256, leaf=17,
                    backend='Sorted,64,256,Fused,64', isolated_threads=True, schedule='ABBA')
        metadata.write_text(json.dumps(meta, indent=2)+'\n')
        with log.open('w') as stream:
            subprocess.run(command, env={**os.environ, **settings}, stdout=stream, stderr=subprocess.STDOUT, check=True)
    output = log.read_text()
    for flag in ('false', 'true'):
        check(f'ORB_PREFLIGHT gpu={flag} valid=256 altered_rejected=2' in output, f'missing preflight {flag}')
    check('1 passed' in output and '0 failed' in output, 'test count')
    result = summarize(read_csv(raw), width, a.pairs, a.warm)
    with table.open('w', newline='') as f:
        writer = csv.DictWriter(f, list(result[0]))
        writer.writeheader()
        writer.writerows(result)


if __name__ == '__main__':
    main()
