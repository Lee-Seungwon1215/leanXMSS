"""Add only measurement hooks and a new ignored test to a disposable Lighthouse clone."""
from pathlib import Path
import sys
base=Path(__file__).resolve().parent
original=Path(sys.argv[1])
target=Path(sys.argv[2])
assert original.resolve()!=target.resolve()
def replace(s,a,b):
    if s.count(a)!=1: raise ValueError((s.count(a),a))
    return s.replace(a,b)
def write(path,s):
    p=target/path
    if p.read_text()!=s: p.write_text(s)
path='crypto/xmss/src/lib.rs'
s=(original/path).read_text()
s=replace(s,'pub struct OrbSample {','''pub struct OrbSample {
    pub started: Option<std::time::Instant>, pub cache: u8,
    pub trial_ns: u64, pub config_ns: u64, pub candidate:u64,
    pub first_start_ns:u64, pub first_end_ns:u64,''')
s=replace(s,'static ORB_LAST_SAMPLE:', '''// Dedicated measurement test: only change backend between fully drained batches.
static MULTI_MODE: std::sync::atomic::AtomicU8=std::sync::atomic::AtomicU8::new(0);
pub fn multi_select(kind:u8, refill:bool) {
    assert!(kind<4);
    MULTI_MODE.store(if refill && kind>=2 {kind+3} else {kind+1},std::sync::atomic::Ordering::SeqCst);
}
std::thread_local! {
    static MULTI_SAMPLE: std::cell::Cell<Option<OrbSample>>=const { std::cell::Cell::new(None) };
}
pub fn multi_take()->OrbSample { MULTI_SAMPLE.take().expect("sample missing on signing thread") }
static ORB_LAST_SAMPLE:''')
s=replace(s, '    let gpu = match std::env::var("ORB_BACKEND").as_deref() {','''    let mode=MULTI_MODE.load(std::sync::atomic::Ordering::SeqCst);
    let gpu = if mode!=0 {mode%2==0} else {match std::env::var("ORB_BACKEND").as_deref() {''')
s=replace(s,'''    };
    let audit = std::env::var_os("ORB_BENCH_CSV").is_some();''','''    }};
    let audit = mode==0 && std::env::var_os("ORB_BENCH_CSV").is_some();''')
s=replace(s,'    // The LeanVM controls','    let config=std::time::Instant::now(); lean_xmss::cache_select(mode.saturating_sub(2));\n    // The LeanVM controls')
s=replace(s,'''    if audit {
        let sample = OrbSample {''','''    if mode!=0 {
        let trial=lean_xmss::metal_trial::take_sample().expect("missing trial");
        let leaves=lean_xmss::metal_wots::take_sample();
        let mut sample=OrbSample {
            cache:lean_xmss::cache_status(), started:Some(start), sign_ns, trial_ns:trial.host.as_nanos() as u64,
            config_ns:start.duration_since(config).as_nanos() as u64, candidate:trial.candidate.unwrap(),
            gpu_ns:trial.gpu_ns, submissions:trial.submissions, hashes:trial.hashes, ..OrbSample::default()
        };
        if gpu && sample.cache==2 {
            assert!(leaves.is_none() && trial.gpu_ns>0 && trial.submissions>0);
        } else if gpu {
            let t=leaves.expect("missing WOTS");
            assert!(t.bundled && t.calls==1 && t.count==1024);
            assert!(trial.gpu_ns>0 && trial.submissions>0);
            sample.first_start_ns=(t.gpu.start*1e9) as u64;
            sample.first_end_ns=(t.gpu.end*1e9) as u64;
            sample.bundled=t.bundled; sample.leaf_count=t.count;
        } else {
            assert!(leaves.is_none() && trial.submissions==0 && trial.gpu_ns==0);
        }
        assert!(MULTI_SAMPLE.replace(Some(sample)).is_none());
    } else if audit {
        let sample = OrbSample {''')
write(path,s)
path='validator_client/signing_method/src/pq.rs'
s=(original/path).read_text()
s=replace(s,'        ORB_VERIFY_NS.store(','''        MULTI_VERIFY.set(orb_verify_timer.elapsed().as_nanos() as u64);
        ORB_VERIFY_NS.store(''')
s=replace(s,'    pub fn orb_self_verify_ns()','''    pub fn multi_verify() -> u64 {MULTI_VERIFY.take()}
    pub fn orb_self_verify_ns()''')
s+='\nstd::thread_local! {static MULTI_VERIFY:std::cell::Cell<u64>=const { std::cell::Cell::new(0) };}\n'
write(path,s)
path='validator_client/lighthouse_validator_store/src/izar.rs'
s=(original/path).read_text()
s=replace(s,'        let duty = Arc::new(match duty_slot {','''        let multi_polled=Instant::now();
        let duty = Arc::new(match duty_slot {''')
s=replace(s,'            // Preparation has checked the key', '''            let multi_worker=Instant::now();
            // Preparation has checked the key''')
s=replace(s,'            let leaf_index = slashing_protection','''            let mut multi_enter=None;
            let leaf_index = slashing_protection''')
s=replace(s,'''                    // The exclusive SQLite transaction''','''                    multi_enter=Some(Instant::now());
                    // The exclusive SQLite transaction''')
s=replace(s,'            // A reservation that committed before expiry', '''            let multi_commit=Instant::now();
            // A reservation that committed before expiry''')
s=replace(s,'''            signer
                .sign(signing_root, leaf_index)
                .map_err(Error::SpecificError)''','''            let answer=signer.sign(signing_root, leaf_index).map_err(Error::SpecificError);
            #[cfg(test)]
            if MULTI_ACTIVE.load(Ordering::Relaxed) && answer.is_ok() {
                let end=Instant::now();
                let sample=xmss::multi_take();
                let verify=PqSigner::multi_verify();
                MULTI_TRACES.lock().push(MultiTrace{
                    id:validator_pubkey, poll:multi_polled, worker:multi_worker,
                    db:orb_db_timer, entered:multi_enter.unwrap(), committed:multi_commit,
                    end, sample, verify, tid:std::thread::current().id()
                });
            }
            answer''')
s+='''
#[cfg(test)]
pub(super) struct MultiTrace {
    pub id:PublicKeyBytes, pub poll:Instant, pub worker:Instant, pub db:Instant,
    pub entered:Instant, pub committed:Instant, pub end:Instant, pub sample:xmss::OrbSample,
    pub verify:u64, pub tid:std::thread::ThreadId
}
#[cfg(test)]
static MULTI_ACTIVE:AtomicBool=AtomicBool::new(false);
#[cfg(test)]
static MULTI_TRACES:Mutex<Vec<MultiTrace>>=Mutex::new(Vec::new());
#[cfg(test)]
pub(super) fn multi_begin() {
    *MULTI_TRACES.lock()=Vec::with_capacity(256);
    MULTI_ACTIVE.store(true, Ordering::Relaxed);
}
#[cfg(test)]
pub(super) fn multi_drain()->Vec<MultiTrace> {
    MULTI_ACTIVE.store(false, Ordering::Relaxed);
    std::mem::take(&mut *MULTI_TRACES.lock())
}
#[cfg(test)]
impl Keys { pub(super) fn multi_workers(&self)->usize {self.workers} }
'''
write(path,s)
path='validator_client/lighthouse_validator_store/src/izar_tests.rs'
s=(original/path).read_text()+'\n'+(base/'multi.rs').read_text()
write(path,s)
