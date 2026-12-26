#!/bin/bash
# Rebuild on Apple Silicon from the local leanVM worktrees used by this experiment.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p log bin data tmp tools/bin
source env.sh
python3 -B verify_sources.py
commit=fbd087d2ebafcb5944a1e1a80e868efd13f21720
if ! test -d lighthouse/.git; then
 git init -q lighthouse
 git -C lighthouse remote add origin https://github.com/sigp/lighthouse.git
 git -C lighthouse fetch --depth=1 origin "$commit"
 git -C lighthouse checkout -q --detach FETCH_HEAD
fi
test "$(git -C lighthouse rev-parse HEAD)" = "$commit"
clang -framework Metal -framework Foundation check.m -o bin/metal-device
clang -fobjc-arc -framework Foundation thermal.m -o bin/thermal
if ! command -v cmake >/dev/null; then
 python3 -m pip install --target "$ORB_HOME/tools/python" cmake
 ln -sf "$ORB_HOME/tools/python/cmake/data/bin/cmake" tools/bin/cmake
fi
# Fetch the exact upstream objc2 for the isolated compatibility change.
(cd lighthouse && cargo fetch --locked --target aarch64-apple-darwin)
for v in 25 22 23; do
 bash build.sh "$v"
done
