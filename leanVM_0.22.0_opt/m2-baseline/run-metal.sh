#!/bin/sh
# Works from any directory. The tools in the user's Ethereum workspace are an optional fallback.
set -eu
cd "$(dirname "$0")/.."
if ! command -v cargo >/dev/null 2>&1 && [ -x "$HOME/Ethereum/.m2-tools/cargo/bin/cargo" ]; then
    export CARGO_HOME="$HOME/Ethereum/.m2-tools/cargo"
    export RUSTUP_HOME="$HOME/Ethereum/.m2-tools/rustup"
    export PATH="$CARGO_HOME/bin:$PATH"
fi
if ! command -v cargo >/dev/null 2>&1; then
    echo 'Cargo is required.' >&2
    exit 1
fi
exec cargo run --locked --release -p lean_xmss --features metal-trial,metal-timings,metal-verify --example metal_xmss -- "$@"
