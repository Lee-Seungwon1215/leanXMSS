//! Deterministic test votes and canonical receiver inputs for this checkout.

use std::{collections::BTreeSet, fs, io::ErrorKind, path::{Path, PathBuf}, time::Instant};
use aggregation::{AggregateClaims, AggregateProof, OutputClaims};
use experimental_dispatch::ExperimentalProver as P;
use isa::{Prover, Stats};
use lean_xmss::{LeanXmssExpandedSecretKey as Key, LeanXmssPublicKey as Public, LeanXmssSignature as Sig,
    Message, PUB_KEY_SIZE, SIG_SIZE};

pub type Vote = (Public, Message, Sig);
pub type Proof = (AggregateClaims, AggregateProof, Stats);
pub const FIRST: u32 = 0;
pub const LEAVES: usize = 1024;
pub const EXPECTED_SIG: usize = 1556;
const _: () = assert!(SIG_SIZE == EXPECTED_SIG);

pub fn seed(domain: u8, id: u64) -> [u8; 32] {
    let mut seed = [10; 32];
    seed[..8].copy_from_slice(&id.to_le_bytes());
    seed[31] = domain;
    seed
}

pub fn message() -> Message { std::array::from_fn(|i| (5 * i + 1) as u8) }

pub fn single_input(trial: usize) -> (Message, u32) {
    let mut m = message();
    m[..8].copy_from_slice(&(trial as u64).to_le_bytes());
    (m, FIRST + (trial % LEAVES) as u32)
}

fn generate_key(seed: &[u8; 32]) -> (Key, u128, u128) {
    let start = Instant::now();

    let key = Key::pruned(seed, FIRST..=FIRST + LEAVES as u32 - 1).expect("valid pruned range");
    (key, start.elapsed().as_nanos(), 0)
}

fn setup_record(cache: &Path, name: &str, keygen: u128, prepare: u128, sign: u128) {
    let row = format!("keygen_ns,prepare_ns,fixture_sign_ns\n{keygen},{prepare},{sign}\n");
    write_cache(&cache.join(format!("{name}.setup.csv")), row.as_bytes());
}

pub fn signing_key(cache: &Path, id: usize) -> Key {
    let seed = seed(11, id as u64);
    let name = format!("single-{id}");
    let path = cache.join(format!("{name}.bin"));
    if let Some(bytes) = read(&path) {
        let (pk, tree) = bytes.split_first_chunk::<PUB_KEY_SIZE>().expect("cached public key");
        return Key::from_cache_bytes(&seed, &Public::from_bytes(pk), tree).expect("cached signing key");
    }
    let (key, keygen, prepare) = generate_key(&seed);
    setup_record(cache, &name, keygen, prepare, 0);
    write_cache(&path, &[&key.public_key().to_bytes()[..], &key.cache_to_bytes()].concat());
    key
}

pub fn write_cache(path: &Path, bytes: &[u8]) {
    let temp = path.with_extension(format!("{}.tmp", std::process::id()));
    fs::write(&temp, bytes).expect("write cache");
    fs::rename(temp, path).expect("publish complete cache");
}

fn read(path: &Path) -> Option<Vec<u8>> {
    match fs::read(path) {
        Ok(b) => Some(b),
        Err(e) if e.kind() == ErrorKind::NotFound => None,
        Err(e) => panic!("read {}: {e}", path.display()),
    }
}

fn vote(cache: &Path, i: usize) -> Vote {
    let seed = seed(10, i as u64);
    let msg = message();
    let path = cache.join(format!("vote-{i}.bin"));
    if let Some(bytes) = read(&path) {
        let (p, rest) = bytes.split_first_chunk::<PUB_KEY_SIZE>().expect("cached key");
        let s: &[u8; SIG_SIZE] = rest.try_into().expect("cached signature length");
        let (pk, sig) = (Public::from_bytes(p), Sig::from_bytes(s));
        assert_eq!(sig.leaf_index(), FIRST);
        assert!(lean_xmss::verify(&pk, &msg, &sig));
        return (pk, msg, sig);
    }
    let (sk, keygen, prepare) = generate_key(&seed);
    let start = Instant::now();
    let sig = lean_xmss::sign(&sk, &msg, FIRST);
    let sign_ns = start.elapsed().as_nanos();
    let pk = sk.public_key();
    assert!(lean_xmss::verify(&pk, &msg, &sig));
    setup_record(cache, &format!("vote-{i}"), keygen, prepare, sign_ns);
    write_cache(&path, &[&pk.to_bytes()[..], &sig.to_bytes()].concat());
    (pk, msg, sig)
}

pub fn votes(cache: &Path, n: usize) -> Vec<Vote> {
    fs::create_dir_all(cache).expect("create input cache");
    let start = Instant::now();
    let data = P::map_collect(n, |i| vote(cache, i));
    assert_eq!(data.iter().map(|v| v.0).collect::<BTreeSet<_>>().len(), n);
    eprintln!("setup vote records n={n} elapsed_ns={}", start.elapsed().as_nanos());
    data
}

pub fn hex(bytes: &[u8]) -> String { bytes.iter().map(|b| format!("{b:02x}")).collect() }

pub fn vote_digest(votes: &[Vote]) -> String {
    let mut h = keccak256::Hasher::new();
    for (p, m, s) in votes { h.update(&p.to_bytes()).update(m).update(&s.to_bytes()); }
    hex(&h.finalize())
}

pub fn prove(input: Vec<Vote>) -> Proof {
    aggregation::aggregate::<P>(&[], input, vec![], None, OutputClaims::All, 2).expect("valid votes aggregate")
}

pub fn claims(votes: &[Vote]) -> AggregateClaims {
    let mut claims = AggregateClaims::default();
    claims.lean_xmss = votes.iter().map(|v| (v.0,v.1)).collect();
    claims.lean_xmss.sort_unstable();
    claims
}

pub fn check_proof(c: &AggregateClaims, p: &AggregateProof) {
    assert!(p.verify(c), "original receiver rejected the proof");
    let mut changed = c.clone();
    changed.lean_xmss[0].1[0] ^= 1;
    assert!(!p.verify(&changed), "receiver accepted a different vote message");
}

pub struct ReceiverInput {
    path: PathBuf,
    pub claims: AggregateClaims,
}
impl ReceiverInput {
    pub fn new(cache: &Path, digest: &str, votes: &[Vote]) -> Self {
        Self { path: cache.join(format!("proof-r2-{digest}.bin")), claims: claims(votes) }
    }

    pub fn publish(&self, claims: &AggregateClaims, proof: &AggregateProof) {
        assert_eq!(claims, &self.claims);
        check_proof(claims, proof);
        if !self.path.exists() { write_cache(&self.path, &proof.to_bytes()); }
    }

    pub fn get(&self, votes: &[Vote]) -> AggregateProof {
        if !self.path.exists() {
            let (claims, proof, _) = prove(votes.to_vec());
            self.publish(&claims, &proof);
        }
        let proof = AggregateProof::from_bytes(&fs::read(&self.path).expect("read proof")).expect("decode proof");
        check_proof(&self.claims, &proof);
        proof
    }
}
