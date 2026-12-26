#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
case "$1" in 25) key=61;; 23) key=71;; 22) key=81;; *) exit 2;; esac
v=$1
export ORB_BACKEND=cpu
shasum -a 256 "bin/vc$v" "bin/bn$v" "bin/xmss$v" > "log/test$v.sha256"
"bin/xmss$v" --test-threads=1 --skip matches_python_bindings >"log/unit-xmss$v.log" 2>&1
"bin/vc$v" izar_tests --test-threads=1 >"log/unit-vc$v.log" 2>&1
python3 -B lh-bench/run.py "bin/vc$v" "data/v$v" --pairs 4 --count 96 --warm 8 --key "$key" | tee "log/measure$v.log"
python3 -B replay/run.py "bin/xmss$v" "data/v$v" "data/replay$v" --pairs 80 | tee "log/replay$v.log"
python3 -B net/run_pair.py --versions "$v" --out data/pair --gpu-rx | tee "log/pair$v.log"
