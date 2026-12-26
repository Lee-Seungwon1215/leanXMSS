// ORB_WIRE_RX
// Only the synchronous per-vote gossip verifier on this thread opts into B3's
// existing Fused verification. Block import and the VC self-check stay on CPU.
std::thread_local! {
    static ORB_RX: std::cell::Cell<bool> = const {std::cell::Cell::new(false)};
}

pub fn orb_begin_rx(gpu: bool) {
    use lean_xmss::metal_chains::{prepare_verify, Finish, Variant};
    assert!(!ORB_RX.get());
    if gpu {
        prepare_verify(Variant::Sorted, 64, 1, Finish::Fused, 64).unwrap();
        ORB_RX.set(true);
    }
}

pub fn orb_rx_gpu_ns() -> u64 {
    if !ORB_RX.get() { return 0; }
    let sample = lean_xmss::metal_chains::take_sample().expect("no Metal work in gossip");
    assert_eq!(sample.rows, 1);
    assert!(sample.gpu_ns > 0);
    sample.gpu_ns
}

pub fn orb_end_rx() {
    ORB_RX.set(false);
    lean_xmss::metal_chains::use_cpu();
}
