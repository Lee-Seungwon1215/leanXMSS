#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"/..
source env.sh
export CARGO_TARGET_DIR="$ORB_HOME/cachevc/target"
v="$1"
cd cb$v
touch crypto/eth2_keystore/src/pq.rs
cargo test --release --offline --locked -p lighthouse_validator_store --lib --features spec-minimal --no-run 2>&1 | tee ../cachevc/log/build$v.log
cd ..
path="$(grep 'Executable unittests' "cachevc/log/build$v.log" | grep '/lighthouse_validator_store-' | sed -E 's/.*\((.*)\)$/\1/')"
cp "$path" "cachevc/bin/vc$v"
