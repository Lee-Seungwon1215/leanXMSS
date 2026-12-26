#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
printf 'stage,unix,thermal,low_power\n' >log/thermal.csv
record() { printf '%s,' "$1" >>log/thermal.csv; bin/thermal >>log/thermal.csv; }
bin/metal-device >log/gpu.txt
unset ORB_RAYON ORB_REPLAY_SLOT ORB_GENESIS_ROOT ORB_BENCH_CSV
for v in 25 22 23; do
 test -x bin/bn$v && test -x bin/vc$v && test -x bin/xmss$v || exit 1
done
for v in 25 22 23; do
 date -u
 record "vc$v"
 bash measure.sh "$v"
done
for v in 23 22 25; do
 date -u
 record "slot$v"
 bash scale.sh "$v"
done
date -u
record end
python3 -B net/run_pair.py --versions 22 23 25 --out data/pair --gpu-rx --parse-only >log/pair.log
python3 -B net/audit_scale.py 22=data/slot22/genesis.log 23=data/slot23/genesis.log 25=data/slot25/genesis.log | tee log/audit.log
