#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"/..
source env.sh
export CARGO_TARGET_DIR="$ORB_HOME/multivc/target"
v="$1"
cd mb$v
touch crypto/eth2_keystore/src/pq.rs
cargo test --release --offline --locked -p lighthouse_validator_store --lib --features spec-minimal --no-run 2>&1 | tee ../multivc/log/build$v.log
cd ..
path="$(grep 'Executable unittests' "multivc/log/build$v.log" | grep '/lighthouse_validator_store-' | sed -E 's/.*\((.*)\)$/\1/')"
cp "$path" "multivc/bin/vc$v"
