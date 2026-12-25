# Direct leanXMSS verification on Apple GPUs

The default `lean_xmss` build uses the CPU. On macOS the Cargo feature `metal-verify` enables `metal-chains`. Each host thread selects its own verification mode. The signing features `metal` and `metal-trial` control separate operations.

From the repository root, run the example with public test inputs.

```sh
./m2-baseline/run-metal.sh 1024
```

The example signs with Metal and checks the signatures with the CPU and each Metal mode. Use test seeds only. The signing example copies seed material into Metal buffers. It checks correctness and does not report timings.

## Metal signing defaults

On macOS, `metal-trial` uses B3 for the default 64 groups of 64 threads. Each submission covers up to 65,536 candidates in serial slices of 16,384. All threads finish the first successful slice. Later slices skip the hashes. For a full subtree the first command buffer also generates the 1,024 WOTS public leaves. A retry submits the search only.

A partial subtree uses a separate leaf pass. Other grids, other budgets and adaptive searches retain the group-local search. Call `metal_trial::configure(None)` for CPU search and `metal_wots::use_cpu(true)` for CPU leaves. When `metal_wots::Sample::bundled` is true, the trial GPU interval already includes the leaf work. See the [M2 comparison](../../results/m2-sign-b3-2026-12-25/).

## Use the batch API

Call `prepare_verify` once on the thread that will call `verify_batch`. Set the capacity to the largest batch and reuse the buffers.

```rust
use lean_xmss::metal_chains::{self as chains, Finish, Variant, Vote};

fn verify_batches(batches: &[Vec<Vote>]) -> Result<Vec<Vec<bool>>, String> {
    let capacity = batches.iter().map(Vec::len).max().unwrap_or(0).max(1);
    chains::prepare_verify(Variant::Sorted, 64, capacity, Finish::Fused, 32)?;
    batches.iter().map(|votes| chains::verify_batch(votes)).collect()
}
```

| Selection | Work on Metal |
| --- | --- |
| `use_cpu()` or no preparation | None |
| `prepare(Variant::Sorted, 64, capacity)` | Recover WOTS chain ends |
| `prepare_verify` with `Finish::Leaf` | Recover chain ends and hash each WOTS public key |
| `Finish::Split` | Recover chain ends, hash each WOTS public key and fold the authentication path in three passes |
| `Finish::Fused` | Recover chain ends, then hash the WOTS public key and fold the path in one pass |
| `FusedValues`, `FusedPaths`, `FusedBoth` | Apply the fused operations with chain-major values, level-major paths or both |

The CPU checks each message encoding and compares each computed root with the public key. The result vector preserves the input order, including rejected messages. The ordinary `verify` function can offload only chain recovery. To run the fused operations on one vote, pass a one-element slice to `verify_batch`. Call `chains::use_cpu()` to return to CPU verification on that thread.

The integrated library uses the 0.22.0 byte layout with 64 chains, a 16-byte digest and a 32-level authentication path. Its release tests use the original acceptance and rejection vectors.

```sh
cargo test --locked --release -p lean_xmss
cargo test --locked --release -p lean_xmss --features metal-verify --lib metal_chains -- --ignored --test-threads=1
```

The standalone `m2-baseline/metal-verify` experiments use their own archived sources and source hashes. The library and example above do not load that experiment directory.
