#!/bin/bash
# Install this directory as orb-devnet-1/multivc after running orb-devnet-1/setup.sh.
set -euo pipefail
cd "$(dirname "$0")"/..
source env.sh
test -d multivc/src
test "$(git -C lighthouse rev-parse HEAD)" = fbd087d2ebafcb5944a1e1a80e868efd13f21720
python3 -B verify_sources.py
mkdir -p multivc/{log,bin,raw}
for v in 25 22 23; do
 test -f "lh$v/validator_client/lighthouse_validator_store/src/izar.rs"
 test ! -e "mb$v" || { echo "Already exists: mb$v" >&2; exit 1; }
 git clone -q --shared lighthouse "mb$v"
 git -C "mb$v" apply "$PWD/patches/lighthouse-$v.patch"
 python3 -B link/metal.py "mb$v"
 python3 -B multivc/src/inject.py "lh$v" "mb$v"
 bash multivc/build.sh "$v"
done
