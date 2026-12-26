#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
source env.sh
bin/xmss25 tests::matches_python_bindings --exact --test-threads=1 > log/bindings25.log
for v in 22 23 25; do
 python3 -B lh-adapt/reference.py "$v" "data/v$v" --all | tee "log/reference$v.json"
 python3 -B lh-adapt/checkslot.py "$v" | tee "log/refslot$v.json"
done
