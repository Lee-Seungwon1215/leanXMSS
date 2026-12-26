#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
v=$1
dir=data/slot$v
python3 -B link/slot.py "$v" | tee "log/slot$v.log"
python3 -B replay/slot.py "bin/xmss$v" "$dir/votes.csv" "$dir/replay"
ORB_RAYON=1 python3 -B replay/slot.py "bin/xmss$v" "$dir/votes.csv" "$dir/parallel"
grep 'ORB_RAYON threads=8' "$dir/parallel/replay.log"
