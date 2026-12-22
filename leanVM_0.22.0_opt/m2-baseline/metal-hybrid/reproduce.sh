#!/bin/bash
# Invocable from leanVM_0.22.0/m2-baseline/metal-hybrid or from the result's driver directory.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
if [[ -f "$here/../manifest.json" ]]; then
    project="$(/usr/bin/python3 -B -c 'import json,sys;print(json.load(open(sys.argv[1]))["project"])' "$here/../manifest.json")"
else
    project="$(cd "$here/../.." && pwd)"
fi
cd "$project"
export LEAN_HYBRID_REPO="$project"
if [[ "$#" == 1 && "$1" == "--check" ]]; then
    cd "$here"
    /usr/bin/python3 -B -c 'from audit import guard,Path; import json; p=Path.cwd().parent; print(guard(p)["binary_sha256"]); print(json.loads((p/"full-participation/validation.json").read_text()))'
    exit 0
fi
out="$project/../metal-hybrid-$(date +%Y%m%d-%H%M%S)"
mkdir "$out"
echo "$out"
/usr/bin/python3 -B "$here/build.py" "$out" 2>&1 | tee "$out/build.log"
/usr/bin/python3 -B "$here/audit.py" "$out"
/usr/bin/python3 -B "$here/run.py" "$out"
/usr/bin/python3 -B "$here/run.py" "$out" --active
/usr/bin/python3 -B "$here/analyze.py" "$out"
/usr/bin/python3 -B "$here/memory_probe.py" "$out"
/usr/bin/python3 -B "$here/tables.py" "$out"
echo "$out/full-participation"
