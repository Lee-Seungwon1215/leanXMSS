//! One operation and worker configuration per process. The runner journals validated samples.

mod fixtures;
#[cfg(feature = "m2-stages")]
mod stages;


use std::{hint::black_box, io::{self, Write}, path::PathBuf, time::Instant};
use clap::{Parser, ValueEnum};
use experimental_dispatch::ExperimentalProver as P;
use fixtures::{ReceiverInput, Vote};
use isa::Prover;

#[global_allocator]
static ALLOCATOR: allocator::Jemalloc = allocator::Jemalloc;

#[derive(Clone, Copy, Debug, ValueEnum, PartialEq)]
enum Op { Sign, VerifyOne, Direct, Prove, ProofVerify, Aggregator, Prepare }

#[derive(Parser)]
struct Args {
    #[arg(long, value_enum)] op: Op,
    #[arg(long)] n: usize,
    #[arg(long)] workers: usize,
    #[arg(long)] repeat: usize,
    #[arg(long, default_value_t = 1)] first: usize,
    #[arg(long)] cache: PathBuf,
    #[arg(long)] stages: bool,
    #[arg(long)] sample: bool,
    #[arg(long, default_value_t = 1000)] collect_ms: u64,
    #[arg(long, default_value_t = 4000)] send_ms: u64,
}

#[cfg(feature = "m2-signposts")]
unsafe extern "C" { fn m2_mark_begin(); fn m2_mark_end(); }

#[inline(never)]
fn measure<T>(a: &Args, trial: usize, f: impl FnOnce() -> T) -> (T, u128) {
    #[cfg(feature = "m2-stages")]
    if a.stages && trial > 0 { stages::begin(); }
    #[cfg(feature = "m2-signposts")]
    if a.sample && trial > 0 {
        // SAFETY: the linked C marker takes no arguments and uses a process-local signpost log.
        unsafe { m2_mark_begin() };
    }
    let start = Instant::now();
    let value = black_box(f());
    let end = Instant::now();
    #[cfg(feature = "m2-signposts")]
    if a.sample && trial > 0 {
        // SAFETY: the same main thread just began this interval.
        unsafe { m2_mark_end() };
    }
    #[cfg(feature = "m2-stages")]
    if a.stages && trial > 0 { stages::finish(trial, start, end); }
    let _ = (a, trial);
    (value, (end - start).as_nanos())
}

fn direct(votes: &[Vote]) -> bool {
    #[cfg(feature = "m2-stages")]
    let _span = tracing::info_span!("Dispatch and join direct verification").entered();
    let results = P::map_collect(votes.len(), |i| {
        let (pk, msg, sig) = &votes[i];
        lean_xmss::verify(pk, msg, sig)
    });
    results.into_iter().all(|valid| valid)
}

fn emit(i: usize, elapsed: u128, proof: usize, stats: &isa::Stats) {
    if i > 0 {
        println!("RAW\t{i}\t{elapsed}\t{proof}\t{}\t{}\t{}\t{}",
            stats.cycles, stats.memory_used, stats.total_committed, bench_harness::peak_rss_bytes());
        io::stdout().flush().expect("flush trial");
    }
}

fn main() {
    let a = Args::parse();
    assert!(a.n > 0 && a.workers > 0 && (1..=a.repeat).contains(&a.first));
    assert!(!a.stages || cfg!(feature="m2-stages"));
    assert!(!a.sample || cfg!(feature="m2-signposts"));
    assert!(!(a.sample && a.stages));
    if matches!(a.op, Op::Sign | Op::VerifyOne | Op::ProofVerify) { assert_eq!(a.workers, 1); }
    if a.op == Op::Aggregator {
        lean_pq::setup(a.workers).expect("set binding worker count");
    } else {
        P::set_num_threads(a.workers);
        P::init();
    }
    std::fs::create_dir_all(&a.cache).expect("input cache");
    eprintln!("experimental tier={:?} pool_workers={}", experimental_dispatch::tier(), a.workers);
    #[cfg(feature = "m2-stages")]
    if a.stages { stages::init(a.op); }
    let trials = std::iter::once(0).chain(a.first..=a.repeat);
    let empty = isa::Stats::default();
    if a.op == Op::Sign {
        assert_eq!(a.n, 1);
        let start = Instant::now();
        let keys: Vec<_> = (0..=a.repeat / fixtures::LEAVES)
            .map(|i| fixtures::signing_key(&a.cache, i)).collect();
        eprintln!("setup signing keys={} elapsed_ns={}",keys.len(),start.elapsed().as_nanos());
        for i in trials {
            let sk = &keys[i / fixtures::LEAVES];
            let (msg, leaf) = fixtures::single_input(i);
            let (signature, elapsed) = measure(&a, i, || lean_xmss::sign(sk, &msg, leaf));
            let pk = sk.public_key();
            assert!(lean_xmss::verify(&pk, &msg, &signature));
            let mut wrong = msg;
            wrong[31] ^= 1;
            assert!(!lean_xmss::verify(&pk, &wrong, &signature));
            let b = signature.to_bytes();
            assert_eq!(b.len(), fixtures::EXPECTED_SIG);
            if i == 0 { println!("CHECK\tsignature_bytes={} valid=true changed_message=false", b.len()); }
            println!("SIGNATURE\t{i}\t{}",fixtures::hex(&keccak256::hash(&b)));
            emit(i, elapsed, 0, &empty);
        }
        return;
    }
    let votes = fixtures::votes(&a.cache, a.n);
    if a.op == Op::Prepare { return; }
    let binding_votes: Vec<_> = if a.op == Op::Aggregator {
        votes.iter().map(|(pk, msg, sig)| (
            lean_pq::xmss::PublicKey::from_bytes(&pk.to_bytes()).expect("binding key"),
            *msg,
            lean_pq::xmss::Signature::from_bytes(&sig.to_bytes()).expect("binding signature")
        )).collect()
    } else { Vec::new() };
    let digest = fixtures::vote_digest(&votes);
    println!("INPUT\t{digest}");
    let receiver = ReceiverInput::new(&a.cache, &digest, &votes);
    let needs_guest = matches!(a.op, Op::Prove | Op::ProofVerify | Op::Aggregator);
    if needs_guest { black_box(aggregation::unified_guest()); }
    let proof = (a.op == Op::ProofVerify).then(|| receiver.get(&votes));
    let proof_size = proof.as_ref().map_or(0, |p| {
        let bytes = p.to_bytes();
        println!("PROOF\t{}\t{}",fixtures::hex(&keccak256::hash(&bytes)),fixtures::hex(&keccak256::hash(&receiver.claims.to_bytes())));
        bytes.len()
    });
    let (pk, msg, sig) = &votes[0];
    let mut changed = *msg;
    changed[31] ^= 1;
    assert!(!lean_xmss::verify(pk, &changed, sig));
    for i in trials {
        match a.op {
            Op::Sign => unreachable!(),
            Op::VerifyOne => {
                assert_eq!(a.n, 1);
                let (ok, time) = measure(&a, i, || lean_xmss::verify(pk, msg, sig));
                assert!(ok);
                emit(i,time,0,&empty);
            }
            Op::Direct => {
                let (ok,time) = measure(&a, i, || direct(&votes));
                assert!(ok);
                emit(i,time,0,&empty);
            }
            Op::Prove => {
                let input = votes.clone();
                let ((claims, proof, stats), time) = measure(&a, i, || fixtures::prove(input));
                receiver.publish(&claims, &proof);
                emit(i, time, proof.to_bytes().len(), &stats);
            }
            Op::Aggregator => {
                let (aggregate, time) = measure(&a, i, || {
                    lean_pq::aggregate(&[], &binding_votes, &[]).expect("binding aggregate")
                });
                let bytes = aggregate.to_bytes();
                let proof = aggregation::AggregateProof::from_bytes(&bytes).expect("decode public result");
                fixtures::check_proof(&receiver.claims, &proof);
                emit(i, time, bytes.len(), &empty);
            }
            Op::ProofVerify => {
                let proof = proof.as_ref().unwrap();
                let (ok,time) = measure(&a, i, || proof.verify(&receiver.claims));
                assert!(ok);
                emit(i,time,proof_size,&empty);
            }
            Op::Prepare => unreachable!(),
        }
    }
}
