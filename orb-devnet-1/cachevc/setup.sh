#!/bin/bash
# Install this folder next to the original multivc directory after orb-devnet-1/setup.sh.
set -euo pipefail
cd "$(dirname "$0")"/..
source env.sh
test "$(git -C lighthouse rev-parse HEAD)" = fbd087d2ebafcb5944a1e1a80e868efd13f21720
mkdir -p cachevc/{bin,log,raw}
python3 -B verify_sources.py
python3 -B cachevc/prepare.py
python3 -B cachevc/backend.py
python3 -B cachevc/edge_test.py --lean-root "$ORB_HOME/.."
for v in 25 22 23; do
 python3 -B cachevc/src/inject.py "lh$v" "cb$v"
 bash cachevc/build.sh "$v"
done
python3 -B cachevc/manifest.py
