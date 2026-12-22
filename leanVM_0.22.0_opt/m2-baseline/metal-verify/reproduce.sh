#!/bin/bash
# Run in the v0.22.0 checkout, or from a saved results/driver directory.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd -P)"
py=/usr/bin/python3
export PYTHONDONTWRITEBYTECODE=1
cd "$here"
project="$("$py" -B -c 'from build import repo;print(repo)')"
parent="$(dirname "$project")"
if [[ "$#" -gt 0 && "$1" == "--check" ]]; then
    out="$(cd "$2" && pwd -P)"
    "$py" -B -c 'from build import *; p=Path(sys.argv[1]); print(verify(p)["binary_sha256"])' "$out"
    cd "$out"
    /usr/bin/shasum -a 256 -c SHA256SUMS
    exit
fi
if [[ "$#" -gt 0 && "$1" == "--plan" ]]; then
    "$py" -B -c 'from build import *; env_for(Path("/tmp")); print(repo,cmd(["git","rev-parse","HEAD"]));print(prior,sha(prior/"inputs.bin"));print("base conditions",len(list(configs())))'
    exit
fi
if [[ "$#" -ne 0 ]]; then
    echo 'Usage: bash reproduce.sh [--plan | --check /absolute/path/to/saved/run]' >&2
    exit 2
fi
out="$parent/metal-verify-$(date +%Y%m%d-%H%M%S)"
mkdir "$out"
echo "$out"
cd "$project"
git rev-parse HEAD >"$out/original-head.txt"
git status --short >"$out/original-status.txt"
git diff --binary HEAD >"$out/original-changes.patch"
"$py" -B "$here/build.py" "$out" 2>&1 | tee "$out/build.log"
"$py" -B "$here/audit.py" "$out"
"$py" -B "$here/run.py" "$out"
"$py" -B "$here/analyze.py" "$out"
"$py" -B "$here/finish.py" "$out"
bash "$here/reproduce.sh" --check "$out" > /dev/null
echo "Results and SHA-256 check complete in $out"
