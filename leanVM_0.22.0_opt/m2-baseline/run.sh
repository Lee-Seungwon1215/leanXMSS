#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
actual=$(git rev-parse HEAD)
if [ "$actual" != "9d84a9bf3f07f812c6ad7b7126787defa8db61f4" ] || [ "$(basename "$PWD")" != "leanVM_0.22.0" ]; then
    echo "Unexpected checkout: $PWD at $actual (expected leanVM_0.22.0 9d84a9bf3f07f812c6ad7b7126787defa8db61f4)" >&2
    exit 1
fi
if [ -z "${DEVELOPER_DIR:-}" ] && [ -r ../../.m2-tools/xcode-installer/developer-dir.txt ]; then
    IFS= read -r DEVELOPER_DIR < ../../.m2-tools/xcode-installer/developer-dir.txt
    export DEVELOPER_DIR
fi
if [ -x ../../.m2-tools/cargo/bin/cargo ]; then
    tools_dir=$(cd ../../.m2-tools && pwd)
    export CARGO_HOME="$tools_dir/cargo" RUSTUP_HOME="$tools_dir/rustup" PATH="$tools_dir/cargo/bin:$PATH"
fi
export CARGO_TARGET_DIR="$PWD/target/m2-native" RUSTC_WRAPPER="$PWD/scripts/tier-rustc"
export RUSTFLAGS="-C target-cpu=native" CARGO_PROFILE_RELEASE_DEBUG=1 CARGO_PROFILE_RELEASE_SPLIT_DEBUGINFO=packed
exec python3 m2-baseline/run.py "$@"
