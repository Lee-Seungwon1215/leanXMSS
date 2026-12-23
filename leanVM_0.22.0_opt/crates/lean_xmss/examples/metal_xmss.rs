//! Run an end-to-end signing and verification check with deterministic test keys on Apple GPUs.
#[cfg(not(target_os = "macos"))]
fn main() -> Result<(), String> {
    Err("Metal needs macOS and a GPU".into())
}

#[cfg(target_os = "macos")]
fn main() -> Result<(), String> {
    use lean_xmss::{
        LeanXmssExpandedSecretKey, Message, PUB_KEY_SIZE, SIG_SIZE,
        metal_chains::{self as chains, Finish, Variant, Vote},
        metal_trial as trial, metal_wots as wots, sign, verify,
    };
    let n = std::env::args()
        .nth(1)
        .unwrap_or_else(|| "256".into())
        .parse::<usize>()
        .map_err(|_| "expected a batch size")?;
    if !(1..=8192).contains(&n) {
        return Err("the demo accepts 1 to 8192 signatures".into());
    }
    let device = trial::pipeline()?.device;
    println!("device={device}, public_key_bytes={PUB_KEY_SIZE}, signature_bytes={SIG_SIZE}");
    wots::prepare(wots::Variant::Two, 32)?;
    chains::use_cpu();
    let mut votes: Vec<Vote> = Vec::with_capacity(n);
    // Public test inputs. Each seed signs one message at one leaf, with no production key material.
    for i in 0..n {
        let mut seed = [0x53u8; 32];
        seed[..4].copy_from_slice(&(i as u32).to_be_bytes());
        seed[4..8].copy_from_slice(&(SIG_SIZE as u32).to_be_bytes());
        let e = (i as u32).wrapping_mul(0x9e3779b9).wrapping_add(1);
        let leaves = if i == 0 { 0..=1023 } else { e..=e };
        let key = LeanXmssExpandedSecretKey::pruned(&seed, leaves).unwrap();
        let msg: Message = std::array::from_fn(|j| (11 + 7 * j + 13 * (i / 256)) as u8);
        let signature = sign(&key, &msg, e);
        let info = trial::take_sample().ok_or("signing missed the randomizer search")?;
        let leaves = wots::take_sample().ok_or("signing missed WOTS leaf generation")?;
        if info.submissions == 0 || leaves.calls != 1 || leaves.gpu.end <= leaves.gpu.start {
            return Err("missing GPU signing invocation".into());
        }
        let pk = key.public_key();
        if !verify(&pk, &msg, &signature) {
            return Err(format!("CPU rejected GPU signature {i}"));
        }
        votes.push((pk, msg, signature));
    }
    chains::prepare(Variant::Sorted, 64, n)?;
    let (pk, m, s) = &votes[0];
    if !verify(pk, m, s) || chains::take_sample().is_none() {
        return Err("single GPU verification failed".into());
    }
    let mut sizes: Vec<_> = [1, 256, 512, 768, 1024, n].into_iter().filter(|&k| k <= n).collect();
    sizes.sort_unstable();
    sizes.dedup();
    for finish in [
        None,
        Some(Finish::Leaf),
        Some(Finish::Split),
        Some(Finish::Fused),
        Some(Finish::FusedValues),
        Some(Finish::FusedPaths),
        Some(Finish::FusedBoth),
    ] {
        if let Some(path) = finish {
            chains::prepare_verify(Variant::Sorted, 64, n, path, 32)?;
        }
        for &k in &sizes {
            let valid = chains::verify_batch(&votes[..k])?;
            let sample = chains::take_sample().ok_or("missing GPU verification")?;
            if valid.len() != k || valid.contains(&false) || sample.rows != k || sample.gpu_ns == 0 {
                return Err(format!("verification failed for {finish:?}, n={k}"));
            }
        }
        println!("PASS Sorted + {finish:?}, batches={sizes:?}");
    }
    println!("PASS {n} distinct test keys, Metal signatures, CPU and Metal verification");
    Ok(())
}
