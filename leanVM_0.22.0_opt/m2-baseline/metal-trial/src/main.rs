use lean_xmss::{LeanXmssExpandedSecretKey as Key, SIG_SIZE, internals::*, metal_trial as trial, metal_wots};
use std::{fmt::Write as _, fs, hint::black_box, path::Path, time::Instant};
use trial::{Budget, Config};

#[global_allocator]
static ALLOCATOR: allocator::Jemalloc = allocator::Jemalloc;

fn seed() -> [u8; 32] {
    let mut seed = [10; 32];
    seed[..8].copy_from_slice(&0u64.to_le_bytes());
    seed[31] = 11;
    seed
}
fn message(id: usize) -> [u8; 32] {
    let mut msg = std::array::from_fn(|i| (5 * i + 1) as u8);
    msg[..8].copy_from_slice(&(id as u64).to_le_bytes());
    msg
}
fn key() -> Key { Key::pruned(black_box(&seed()), 0..=1023).unwrap() }
fn hex(bytes: &[u8]) -> String {
    let mut s = String::with_capacity(bytes.len() * 2);
    for byte in bytes { write!(s, "{byte:02x}").unwrap(); }
    s
}
fn config(t: usize, g: usize, b: &str, target_ns: u64) -> Option<Config> {
    (t != 0).then(|| Config { threads: t, groups: g, budget: if b == "adaptive" { Budget::Adaptive { target_ns } }
        else { Budget::Fixed(b.parse().unwrap()) } })
}
fn oracle(out: &Path, old: &Path) {
    trial::configure(None).unwrap();
    metal_wots::use_cpu(true);
    let archived = fs::read(old).unwrap();
    assert_eq!(archived.len(), 11 * SIG_SIZE);
    let key = key();
    let pk = key.public_key();
    let pp = pk_public_param(&pk);
    let scheme = scheme_seed(&seed());
    let mut representative_max = 0;
    for id in 0..=1023 {
        let msg = message(id);
        let sig = lean_xmss::sign(&key, &msg, id as u32);
        let sample = trial::take_sample().unwrap();
        let c = sample.candidate.unwrap();
        let mut prefix = hasher(pp, &tweak(7, 0, id as u32));
        let base = u128::from_le_bytes(prefix.update(scheme.as_bytes()).update(&msg).finalize()[..16].try_into().unwrap());
        assert_eq!(u128::from_le_bytes(*sig_randomizer(&sig)).wrapping_sub(base), u128::from(c));
        assert!(lean_xmss::verify(&pk, &msg, &sig));
        let bytes = sig.to_bytes();
        assert_eq!(bytes.len(), 1556);
        if id <= 10 {
            assert_eq!(&bytes[..], &archived[id * SIG_SIZE..(id + 1) * SIG_SIZE]);
            if id > 0 { representative_max = representative_max.max(c); }
        }
        let role = match id { 0 => "warmup", 1..=10 => "primary", 11..=16 => "pilot",
                              _ if c >= 131072 => "extra", _ => "screened" };
        if role != "screened" { fs::write(out.join(format!("input-{id}.sig")), bytes).unwrap(); }
        println!("ORACLE\t{id}\t{role}\t{c}\t{base:032x}\t{}\t{}\t{}\t{}",hex(&msg),hex(&pk.to_bytes()),hex(&keccak256::hash(&bytes)),hex(&seed()));
        if id >= 16 && (representative_max >= 131072 || role == "extra") { return; }
    }
    panic!("no separate late input found");
}
fn edges() -> Result<(), String> {
    let info = trial::pipeline()?;
    println!("PIPELINE\t{}\t{}\t{}", info.device, info.width, info.max_threads);
    let mut input = [0; 80];
    for (i, v) in input[..64].iter_mut().enumerate() { *v = (i * 3 + 1) as u8; }
    let template = keccak256::final_state(&input);
    let base = u128::MAX - 17;
    let (mut values, mut out) = ([0; 64], [0; 64]);
    let mut hits = Vec::new();
    // Independently enumerate with CPU Keccak. The first accepted lanes lie after wraparound.
    for n in (0..2_000_000u64).step_by(64) {
        for (j, v) in values.iter_mut().enumerate() { *v = base.wrapping_add(u128::from(n + j as u64)); }
        keccak256::digest_halves_from(&template, 8, &values, &mut out);
        for (j, d) in out.iter().enumerate() { if codeword(&d.to_le_bytes()).is_some() { hits.push(n + j as u64); } }
        if hits.len() >= 2 && hits.iter().any(|h| h / 32 % 128 != hits[0] / 32 % 128) { break; }
    }
    assert!(hits.len() >= 2 && hits[0] >= 64);
    let c = hits[0];
    let stop = *hits.last().unwrap() + 1;
    trial::configure(config(32, 128, "65536", 0))?;
    let both = trial::search_range(&input, base, 0..stop)?;
    assert_eq!(both.candidate, Some(c));
    assert!(both.hit_groups >= 2 && both.submissions == 1);
    let mut count = 0;
    for g in 0..128 {
        let mut first = g * 32;
        while first < stop {
            let last = (first + 32).min(stop);
            count += last - first;
            if hits.iter().any(|h| (first..last).contains(h)) { break; }
            first += 4096;
        }
    }
    assert_eq!(both.hashes, count);
    println!("EDGE\tmultiple-groups-and-128bit-wrap\t{hits:?}\t{both:?}");
    trial::configure(config(32, 1, "1", 0))?;
    let shifted_base = base.wrapping_add((c - 32) as u128);
    let next = trial::search_range(&input, shifted_base, 0..64)?;
    assert_eq!((next.candidate, next.submissions, next.hashes), (Some(32), 2, 64));
    println!("EDGE\tnext-window-first\t{next:?}");
    let limit = 1u64 << 32;
    let shifted_base = base.wrapping_add(u128::from(c)).wrapping_sub(u128::from(limit - 1));
    for t in [32, 64, 128, 256].into_iter().filter(|&t| t <= info.max_threads) {
        trial::configure(config(t, 8, "8", 0))?;
        let last = trial::search_range(&input, shifted_base, limit-37..limit)?;
        let miss = trial::search_range(&input, shifted_base, limit-37..limit-1)?;
        assert_eq!((last.candidate, last.hashes), (Some(limit-1), 37));
        assert_eq!((miss.candidate, miss.hashes), (None, 36));
        println!("EDGE\tlast-and-empty-tail\t{t}\t{last:?}\t{miss:?}");
    }
    Ok(())
}
fn bench(args: &[String]) -> Result<(), String> {
    let out = Path::new(&args[0]);
    let v: usize = args[1].parse().unwrap();
    let wg = args[2].parse().unwrap();
    let t = args[3].parse().unwrap();
    let g = args[4].parse().unwrap();
    let b = args[5].as_str();
    let target = args[6].parse().unwrap();
    let ids: Vec<usize> = args[7].split(',').map(|s|s.parse().unwrap()).collect();
    let started = Instant::now();
    metal_wots::use_cpu(v == 0);
    if v != 0 {
        let variant = match v {1=>metal_wots::Variant::Fused,2=>metal_wots::Variant::Two,4=>metal_wots::Variant::Four,_=>unreachable!()};
        let setup = metal_wots::prepare(variant, wg)?;
        for p in setup.pipelines { println!("WPIPE\t{}\t{}\t{}\t{}",p.name,p.width,p.max_threads,p.setup.as_nanos()); }
    }
    trial::configure(config(t, g, b, target))?;
    println!("SETUP\t{}", started.elapsed().as_nanos());
    for id in ids {
        let expected = fs::read(out.join(format!("input-{id}.sig"))).map_err(|e|e.to_string())?;
        let expected_c: u64 = fs::read_to_string(out.join(format!("input-{id}.c"))).map_err(|e|e.to_string())?.trim().parse().unwrap();
        let msg = message(id);
        let leaf = id as u32;
        let prep = Instant::now();
        let sk = key();
        let pk = sk.public_key();
        let key_ns = prep.elapsed().as_nanos();
        assert!(metal_wots::take_sample().is_none() && trial::take_sample().is_none());
        let start = Instant::now();
        let signature = black_box(lean_xmss::sign(black_box(&sk), black_box(&msg), black_box(leaf)));
        let sign_ns = start.elapsed().as_nanos();
        let s = trial::take_sample().ok_or("missing least_trial sample")?;
        let c = s.candidate.ok_or("no minimum")?;
        assert_eq!(c, expected_c);
        let w = metal_wots::take_sample();
        assert_eq!(w.is_some(), v != 0);
        let (w_ns, w_gpu_ns) = w.map_or((0,0),|w| {
            assert!(w.calls == 1 && w.count == 1024 && w.first == 0 && w.gpu.end > w.gpu.start);
            (w.host.as_nanos(), ((w.gpu.end-w.gpu.start)*1e9).round() as u64)
        });
        let bytes = signature.to_bytes();
        assert!(bytes.len() == 1556 && bytes.as_slice() == expected);
        assert!(lean_xmss::verify(&pk, &msg, &signature));
        assert!(s.host.as_nanos() + w_ns <= sign_ns && s.hashes > c && (t == 0) == (s.submissions == 0));
        println!("ROW\t{id}\t{key_ns}\t{expected_c}\t{c}\t{}\t{}\t{}\t{}\t{}\t{}\t{sign_ns}\t{w_ns}\t{w_gpu_ns}\t{}",s.hashes,s.rounds,s.group_rounds,s.submissions,s.gpu_ns,s.host.as_nanos(),hex(&keccak256::hash(&bytes)));
    }
    Ok(())
}
fn main() -> Result<(), String> {
    let args: Vec<_> = std::env::args().skip(1).collect();
    match args[0].as_str() {
        "oracle" => { oracle(Path::new(&args[1]),Path::new(&args[2])); Ok(()) }
        "edges" => edges(),
        "bench" => bench(&args[1..]),
        _ => Err("expected oracle, edges or bench".into())
    }
}
