#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
source env.sh
case "$1" in 25|23|22) v=$1;; *) exit 2;; esac
w=lh$v
patch="$ORB_HOME/patches/lighthouse-$v.patch"
if ! test -d "$w"; then
 git clone -q --shared lighthouse "$w"
 git -C "$w" apply --check "$patch"
 git -C "$w" apply "$patch"
else
 git -C "$w" apply --reverse --check "$patch"
fi
python3 -B link/metal.py "$w"
cd "$w"
# Cargo may reuse an older key-width dependency from the shared target.
touch crypto/eth2_keystore/src/pq.rs
cargo test --locked --release -p beacon_chain -p lighthouse_validator_store -p xmss --features spec-minimal,orb-gossip --lib --no-run 2>&1 | tee "../log/cargo$v.log"
cd ..
for name in beacon_chain:bn lighthouse_validator_store:vc xmss:xmss; do
  path="$(grep 'Executable unittests' "log/cargo$v.log" | grep "/${name%:*}-" | sed -E 's/.*\((.*)\)$/\1/')"
  test -f "$path"
  cp "$path" "bin/${name#*:}$v"
done
