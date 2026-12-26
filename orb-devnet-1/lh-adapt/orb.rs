// Isolated Lighthouse experiment. The benchmark issues one signature at a time
// and receives the result on a different thread from the signing worker.
#[derive(Clone, Copy, Debug, Default)]
pub struct OrbSample {
    pub sign_ns: u64,
    pub gpu_ns: u64,
    pub hashes: u64,
    pub submissions: u64,
    pub bundled: bool,
    pub leaf_count: usize,
}

static ORB_LAST_SAMPLE: std::sync::Mutex<Option<OrbSample>> = std::sync::Mutex::new(None);

pub fn orb_take_sample() -> Option<OrbSample> {
    ORB_LAST_SAMPLE.lock().expect("ORB sample lock").take()
}

fn orb_sign(
    key: &LeanXmssExpandedSecretKey,
    message: &[u8; XMSS_MESSAGE_BYTES_LEN],
    leaf_index: LeafIndex,
) -> LeanXmssSignature {
    let gpu = match std::env::var("ORB_BACKEND").as_deref() {
        Ok("cpu") => false,
        Ok("gpu") => true,
        Err(std::env::VarError::NotPresent) => ORB_DEFAULT_GPU,
        _ => panic!("ORB_BACKEND must be cpu or gpu"),
    };
    let audit = std::env::var_os("ORB_BENCH_CSV").is_some();
    if audit {
        let _ = orb_take_sample();
    }
    // The LeanVM controls are thread-local. A Tokio blocking task may use a
    // different worker for every call, so configure both paths here.
    #[cfg(feature = "orb-metal")]
    {
        use lean_xmss::{metal_trial, metal_wots};
        let _ = metal_trial::take_sample();
        let _ = metal_wots::take_sample();
        metal_wots::use_cpu(!gpu);
        metal_trial::configure(gpu.then_some(metal_trial::Config {
            threads: 64,
            groups: 64,
            budget: metal_trial::Budget::Fixed(ORB_BUDGET),
        }))
        .expect("Metal search configuration failed");
    }
    #[cfg(not(feature = "orb-metal"))]
    assert!(!gpu, "ORB_BACKEND=gpu requires the Metal build");

    let start = std::time::Instant::now();
    let signature = lean_xmss::sign(key, message, leaf_index);
    let sign_ns = start.elapsed().as_nanos() as u64;
    if audit {
        let sample = OrbSample {
            sign_ns,
            ..OrbSample::default()
        };
        #[cfg(feature = "orb-metal")]
        let sample = {
            let trial = lean_xmss::metal_trial::take_sample();
            let leaves = lean_xmss::metal_wots::take_sample();
            if gpu {
                let trial = trial.expect("missing Metal trial timing");
                let leaves = leaves.expect("missing Metal WOTS timing");
                assert!(trial.candidate.is_some() && trial.submissions > 0);
                assert_eq!(leaves.calls, 1);
                OrbSample {
                    gpu_ns: trial.gpu_ns,
                    hashes: trial.hashes,
                    submissions: trial.submissions,
                    bundled: leaves.bundled,
                    leaf_count: leaves.count,
                    ..sample
                }
            } else {
                assert!(trial.is_none_or(|t| t.submissions == 0 && t.gpu_ns == 0));
                assert!(leaves.is_none());
                sample
            }
        };
        *ORB_LAST_SAMPLE.lock().expect("ORB sample lock") = Some(sample);
    }
    signature
}
