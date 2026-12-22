//! Independent chain-recovery and direct-verification timings for the M2 fixtures.
use lean_xmss::{
    LeanXmssPublicKey as Public, LeanXmssSignature as Sig, PUB_KEY_SIZE, SIG_SIZE,
    metal_chains::{self as m, Ends, Input, Sample, Variant, Vote},
    verify,
};
use std::{collections::HashSet, fs, hint::black_box, io::Write, path::Path, time::Instant};

#[global_allocator]
static ALLOCATOR: allocator::Jemalloc = allocator::Jemalloc;

const NS: [usize; 10] = [1, 8, 16, 32, 64, 128, 256, 512, 1024, 2048];
const T: [usize; 5] = [32, 64, 128, 256, 512];
const VARIANTS: [Variant; 4] = [Variant::Flat, Variant::Pair, Variant::Compact, Variant::Sorted];
const COUNT: usize = 10;
const FORMAT: &str = "variant,group,n,trial,input,hashes,zero,one,two,three,chain_ns,chain_gpu_ns,chain_threads,chain_submits,verify_ns,verify_gpu_ns,verify_threads,verify_submits,accepted,ends_equal";
type Backend = (Option<Variant>, usize);

fn votes(b: &[u8]) -> Vec<Vote> {
    const LEN: usize = PUB_KEY_SIZE + 32 + SIG_SIZE;
    assert_eq!(b.len() % LEN, 0);
    b.as_chunks::<LEN>()
        .0
        .iter()
        .map(|row| {
            let (p, row) = row.split_first_chunk().unwrap();
            let (msg, s) = row.split_first_chunk().unwrap();
            (Public::from_bytes(p), *msg, Sig::from_bytes(s.try_into().unwrap()))
        })
        .collect()
}
fn hex(data: &[u8]) -> String {
    data.iter().map(|v| format!("{v:02x}")).collect()
}
fn unhex(s: &str) -> Vec<u8> {
    let s = s.replace(' ', "");
    (0..s.len())
        .step_by(2)
        .map(|i| u8::from_str_radix(&s[i..i + 2], 16).unwrap())
        .collect()
}
fn known() -> Vec<Vote> {
    let mut lines = include_str!("../../../crates/lean_xmss/tests/lean_xmss/known_answer.hex").lines();
    let pk = unhex(lines.next().unwrap());
    let sig = unhex(lines.next().unwrap());
    let mut tests = vec![(
        Public::from_bytes(pk.as_slice().try_into().unwrap()),
        std::array::from_fn(|i| (7 * i + 3) as u8),
        Sig::from_bytes(sig.as_slice().try_into().unwrap()),
    )];
    for line in include_str!("../../../crates/lean_xmss/tests/lean_xmss/known_answer_rejects.hex").lines() {
        tests.extend(votes(&unhex(line.split_once(' ').unwrap().1)));
    }
    assert_eq!(tests.len(), 12);
    tests
}
fn valid((p, msg, s): &Vote) -> bool {
    verify(p, msg, s)
}
fn select((mode, t): Backend) -> String {
    match mode {
        Some(v) => {
            m::prepare(v, t, 2048).unwrap();
            format!("{v:?}")
        }
        None => {
            m::use_cpu();
            "CPU".into()
        }
    }
}
fn measured(gpu: bool, n: usize) -> (u64, usize, usize) {
    match (gpu, m::take_sample()) {
        (true, Some(Sample { rows, threads, gpu_ns })) if rows == n && gpu_ns > 0 && threads > 0 => {
            (gpu_ns, threads, 1)
        }
        (false, None) => (0, 0, 0),
        (_, state) => panic!("wrong execution path {state:?}"),
    }
}
fn inputs(votes: &[Vote]) -> Vec<Input<'_>> {
    votes
        .iter()
        .map(|v| {
            let x = Input::from_vote(v).expect("invalid codeword in fixture");
            assert_eq!(x.digits().iter().map(|&d| 3usize - d as usize).sum::<usize>(), 59);
            x
        })
        .collect()
}

fn preflight(backends: &[Backend], all: &[Vote], ref_ends: &[Ends], out: &Path) {
    let kat = known();
    let expect: Vec<_> = (0..kat.len()).map(|i| i == 0).collect();
    let mut mixed = vec![
        all[0].clone(),
        kat[1].clone(),
        all[3].clone(),
        kat[11].clone(),
        kat[0].clone(),
        kat[3].clone(),
        all[2].clone(),
    ];
    mixed[2].1[31] ^= 1;
    let expected_mixed: Vec<_> = mixed.iter().map(valid).collect();
    assert_eq!(expected_mixed, [true, false, false, false, true, false, true]);
    let split = inputs(all);
    let mut log = fs::File::create(out.join("correctness.csv")).unwrap();
    writeln!(
        log,
        "variant,group,test_rows,chain_ends_compared,accepted_known,rejected_known,mixed_results,all_valid,setup_ns"
    )
    .unwrap();
    for &cfg in backends {
        let t = Instant::now();
        let name = select(cfg);
        let setup = t.elapsed().as_nanos();
        let gpu = cfg.0.is_some();
        assert_eq!(kat.iter().map(valid).collect::<Vec<_>>(), expect);
        assert_eq!(m::verify_batch(&kat).unwrap(), expect);
        assert_eq!(m::verify_batch(&mixed).unwrap(), expected_mixed);
        assert!(m::verify_batch(&[]).unwrap().is_empty());
        assert!(m::verify_batch(&kat[10..]).unwrap().iter().all(|v| !v));
        assert!(m::take_sample().is_none());
        for (row, x) in split[..11].iter().enumerate() {
            assert_eq!(x.ends(), ref_ends[row]);
            measured(gpu, 1);
            assert!(valid(&all[row]));
            measured(gpu, 1);
        }
        for r in [0..11, 11..14, 11..28, 11..140, 11..all.len()] {
            let n = r.len();
            let mut ends = vec![[[0; 16]; 64]; n];
            m::recover(&split[r.clone()], &mut ends).unwrap();
            measured(gpu, n);
            assert_eq!(ends, ref_ends[r.clone()]);
            assert!(m::verify_batch(&all[r]).unwrap().iter().all(|v| *v));
            measured(gpu, n);
        }
        writeln!(
            log,
            "{name},{},{},{},1,11,7,true,{setup}",
            cfg.1,
            all.len(),
            all.len() * 64
        )
        .unwrap();
    }
    println!(
        "checked {} configurations against {} signatures and known-answer controls",
        backends.len(),
        all.len()
    );
}

struct Work<'a> {
    votes: &'a [Vote],
    inputs: Vec<Input<'a>>,
    reference: &'a [Ends],
    ends: Vec<Ends>,
    counts: [usize; 4],
}
impl<'a> Work<'a> {
    fn new(data: &'a [Vote], reference: &'a [Ends]) -> Self {
        let inputs = inputs(data);
        let mut counts = [0; 4];
        for x in &inputs {
            for &d in x.digits() {
                counts[(3 - d) as usize] += 1;
            }
        }
        Self {
            votes: data,
            inputs,
            reference,
            ends: vec![[[0; 16]; 64]; data.len()],
            counts,
        }
    }
    fn trial(&mut self, cfg: Backend, name: &str, id: usize) -> String {
        let n = self.votes.len();
        let gpu = cfg.0.is_some();
        let t = Instant::now();
        let verdict = if n == 1 {
            Ok(black_box(valid(black_box(&self.votes[0]))))
        } else {
            m::verify_batch(black_box(self.votes)).map(|res| black_box(res).into_iter().all(|v| v))
        };
        let verify_ns = t.elapsed().as_nanos();
        assert!(verdict.unwrap());
        let (vg, vt, vs) = measured(gpu, n);
        let t = Instant::now();
        if n == 1 {
            self.ends[0] = black_box(black_box(&self.inputs[0]).ends());
        } else {
            m::recover(black_box(&self.inputs), black_box(&mut self.ends)).unwrap();
        }
        let chain_ns = t.elapsed().as_nanos();
        let (cg, ct, cs) = measured(gpu, n);
        assert_eq!(self.ends, self.reference);
        assert!(cg as u128 <= chain_ns && vg as u128 <= verify_ns);
        let [a, b, c, d] = self.counts;
        let threads = match cfg.0 {
            None => 0,
            Some(Variant::Flat) => 64 * n,
            Some(Variant::Pair) => 32 * n,
            _ => 64 * n - a,
        };
        assert_eq!((ct, vt), (threads, threads));
        let key = if n == 1 {
            format!("single-{id}")
        } else {
            format!("prefix-{n}")
        };
        format!(
            "{name},{},{n},{id},{key},{},{a},{b},{c},{d},{chain_ns},{cg},{ct},{cs},{verify_ns},{vg},{vt},{vs},{n},true",
            cfg.1,
            n * 59
        )
    }
}

fn main() {
    let root = std::env::args().nth(1).unwrap();
    let out = Path::new(&root);
    let bytes = fs::read(out.join("inputs.bin")).unwrap();
    let all = votes(&bytes);
    assert_eq!(all.len(), 2059);
    assert_eq!(all[11..].iter().map(|v| v.0).collect::<HashSet<_>>().len(), 2048);
    assert!(all[11..].iter().all(|v| v.1 == all[11].1 && v.2.leaf_index() == 0));
    assert!(all.iter().all(valid));
    let expect = fs::read_to_string(out.join("expected.txt")).unwrap();
    let mut lines = expect.lines();
    for v in &all[..11] {
        assert_eq!(hex(&keccak256::hash(&v.2.to_bytes())), lines.next().unwrap());
    }
    // Prior CPU experiments recorded a digest for each prefix starting at 128.
    for n in NS.into_iter().filter(|n| *n >= 128) {
        assert_eq!(
            hex(&keccak256::hash(&bytes[11 * 1620..(11 + n) * 1620])),
            lines.next().unwrap()
        );
    }
    assert!(lines.next().is_none());
    let refs: Vec<_> = inputs(&all).iter().map(|v| v.ends()).collect();
    let mut configs: Vec<Backend> = vec![(None, 0)];
    let mut file = fs::File::create(out.join("pipelines.csv")).unwrap();
    writeln!(
        file,
        "variant,kernel,device,simd_width,max_threads,group,pipeline_ns,status"
    )
    .unwrap();
    for v in VARIANTS {
        let t = Instant::now();
        let info = m::pipeline(v).unwrap();
        let elapsed = t.elapsed().as_nanos();
        assert_eq!(info.device, "Apple M2");
        for group in T {
            let status = if group <= info.limit {
                configs.push((Some(v), group));
                "supported"
            } else {
                "exceeds pipeline limit"
            };
            writeln!(
                file,
                "{v:?},{},{},{},{},{group},{elapsed},{status}",
                info.kernel, info.device, info.width, info.limit
            )
            .unwrap();
        }
    }
    preflight(&configs, &all, &refs, out);
    let dir = out.join("checkpoints");
    fs::create_dir_all(&dir).unwrap();
    let mut complete = 0;
    let mut warm = fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(out.join("warmup.csv"))
        .unwrap();
    if warm.metadata().unwrap().len() == 0 {
        writeln!(warm, "{FORMAT}").unwrap();
    }
    let start = Instant::now();
    for (k, n) in NS.into_iter().enumerate() {
        let mut work = if n == 1 {
            (0..=COUNT)
                .map(|i| Work::new(&all[i..i + 1], &refs[i..i + 1]))
                .collect::<Vec<_>>()
        } else {
            vec![Work::new(&all[11..11 + n], &refs[11..11 + n])]
        };
        let mut order = configs.clone();
        order.rotate_left((7 + 5 * k) % configs.len());
        if k % 2 == 0 {
            order.reverse();
        }
        for cfg in order {
            let label = cfg.0.map_or("CPU".to_string(), |v| format!("{v:?}"));
            let path = dir.join(format!("n{n}-{label}-{}.csv", cfg.1));
            if !path.exists() {
                assert_eq!(select(cfg), label);
                writeln!(warm, "{}", work[0].trial(cfg, &label, 0)).unwrap();
                let mut text = format!("{FORMAT}\n");
                for id in 1..=COUNT {
                    let w = &mut work[if n == 1 { id } else { 0 }];
                    text.push_str(&w.trial(cfg, &label, id));
                    text.push('\n');
                }
                fs::write(path.with_extension("tmp"), text).unwrap();
                fs::rename(path.with_extension("tmp"), path).unwrap();
            }
            complete += 1;
            println!(
                "{complete}/{} n={n} {label} {} {:.3}s",
                NS.len() * configs.len(),
                cfg.1,
                start.elapsed().as_secs_f64()
            );
        }
    }
}
