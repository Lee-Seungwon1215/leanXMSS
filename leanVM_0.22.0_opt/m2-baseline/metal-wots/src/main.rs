use lean_xmss::{LeanXmssExpandedSecretKey as Key, SIG_SIZE};
use std::{fmt::Write as _, fs, hint::black_box, path::Path};

#[global_allocator]
static ALLOCATOR: allocator::Jemalloc = allocator::Jemalloc;

fn seed() -> [u8; 32] {
    let mut seed = [10; 32];
    seed[..8].copy_from_slice(&0u64.to_le_bytes());
    seed[31] = 11;
    seed
}

fn message(id: usize) -> [u8; 32] {
    let mut msg: [u8; 32] = std::array::from_fn(|i| (5 * i + 1) as u8);
    msg[..8].copy_from_slice(&(id as u64).to_le_bytes());
    msg
}

fn key() -> Key {
    Key::pruned(black_box(&seed()), 0..=1023).unwrap()
}

fn hex(bytes: &[u8]) -> String {
    let mut s = String::with_capacity(bytes.len() * 2);
    for byte in bytes {
        write!(s, "{byte:02x}").unwrap();
    }
    s
}

#[cfg(not(feature = "metal"))]
fn main() {
    let args: Vec<_> = std::env::args().collect();
    assert!(args.len() == 3 && args[1] == "oracle");
    let path = Path::new(&args[2]);
    let mut signatures = Vec::new();
    let sk = key();
    for id in 0..=10 {
        let msg = message(id);
        let sig = lean_xmss::sign(&sk, &msg, id as u32);
        assert!(lean_xmss::verify(&sk.public_key(), &msg, &sig));
        let bytes = sig.to_bytes();
        assert_eq!(bytes.len(), 1556);
        signatures.extend_from_slice(&bytes);
        println!(
            "ORACLE\t{id}\t{}\t{}",
            hex(&sk.public_key().to_bytes()),
            hex(&keccak256::hash(&bytes))
        );
    }
    assert_eq!(signatures.len(), 11 * SIG_SIZE);
    fs::write(path, signatures).unwrap();
}

#[cfg(feature = "metal")]
fn main() -> Result<(), String> {
    use lean_xmss::{
        internals::{public_param, scheme_seed},
        metal_wots::{self, Variant},
    };
    use std::time::Instant;
    let args: Vec<_> = std::env::args().collect();
    if args.len() != 5 || !matches!(args[1].as_str(), "check" | "bench" | "paced") {
        return Err("usage: m2-wots-measure check|bench|paced cpu-signatures.bin 1|2|4 32|64|128".into());
    }
    let check = args[1] == "check";
    let expected = fs::read(Path::new(&args[2])).map_err(|e| e.to_string())?;
    assert_eq!(expected.len(), 11 * SIG_SIZE);
    let variant = match args[3].as_str() {
        "1" => Variant::Fused,
        "2" => Variant::Two,
        "4" => Variant::Four,
        value => return Err(format!("unknown variant {value}")),
    };
    let group = args[4].parse::<usize>().map_err(|e| e.to_string())?;
    let start = Instant::now();
    let setup = metal_wots::prepare(variant, group)?;
    println!(
        "SETUP\t{}\t{}\t{}\t{}\t{}",
        setup.device,
        args[3],
        group,
        start.elapsed().as_nanos(),
        setup.buffer_setup.as_nanos()
    );
    for p in setup.pipelines {
        println!(
            "PIPELINE\t{}\t{}\t{}\t{}",
            p.name,
            p.width,
            p.max_threads,
            p.setup.as_nanos()
        );
    }
    if check {
        let seed = scheme_seed(&seed());
        let pp = public_param(&seed, &(0..=1023));
        for (first, n) in [(0, 1), (19, 5), (u32::MAX - 4, 5), (0, 1024)] {
            metal_wots::check_leaves(&pp, &seed, first, n)?;
            println!("LEAVES\t{first}\t{n}\ttrue");
        }
    }
    let paced = args[1] == "paced";
    if paced {
        println!("READY");
        std::io::Write::flush(&mut std::io::stdout()).map_err(|e| e.to_string())?;
    }
    for id in 0..=10 {
        if paced {
            let mut token = String::new();
            std::io::stdin().read_line(&mut token).map_err(|e| e.to_string())?;
            if token.trim().parse::<usize>() != Ok(id) {
                return Err(format!("expected trial {id}"));
            }
        }
        let msg = message(id);
        let leaf = (id % 1024) as u32;
        let prep = Instant::now();
        let sk = key();
        let pk = sk.public_key();
        let key_ns = prep.elapsed().as_nanos();
        assert!(
            metal_wots::take_sample().is_none(),
            "key generation executed the GPU path"
        );
        let start = Instant::now();
        let sig = black_box(lean_xmss::sign(black_box(&sk), black_box(&msg), black_box(leaf)));
        let sign_ns = start.elapsed().as_nanos();
        let sample = metal_wots::take_sample().ok_or("sign did not execute the Metal path")?;
        assert_eq!(sample.calls, 1);
        assert_eq!((sample.first, sample.count), (0, 1024));
        let (a, b) = (sample.gpu.start, sample.gpu.end);
        assert!(
            a.is_finite() && b.is_finite() && a > 0.0 && b > a,
            "invalid GPU timestamps {a} {b}"
        );
        let bytes = sig.to_bytes();
        assert_eq!(
            &bytes[..],
            &expected[id * SIG_SIZE..(id + 1) * SIG_SIZE],
            "signature mismatch at leaf {leaf}"
        );
        assert!(lean_xmss::verify(&pk, &msg, &sig));
        let mut changed = msg;
        changed[31] ^= 1;
        assert!(!lean_xmss::verify(&pk, &changed, &sig));
        assert!(sample.host.as_nanos() <= sign_ns);
        println!(
            "SIGN\t{id}\t{leaf}\t{key_ns}\t{a:.12}\t{b:.12}\t{}\t{sign_ns}\t{}\t{}\t{}\t{}\t{}\ttrue",
            sample.host.as_nanos(),
            sample.first,
            sample.count,
            bytes.len(),
            hex(&pk.to_bytes()),
            hex(&keccak256::hash(&bytes))
        );
        if paced {
            std::io::Write::flush(&mut std::io::stdout()).map_err(|e| e.to_string())?;
        }
    }
    Ok(())
}
