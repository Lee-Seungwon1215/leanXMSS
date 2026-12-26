
// ORB_BENCH_BEGIN
/// One selected validator, one attestation per simulated epoch, real persistent
/// slashing protection. Only test keys are used. A fresh DB is used per process.
#[tokio::test]
#[ignore = "standalone CPU / Metal comparison with a private slashing database"]
async fn orb_leanxmss_benchmark() {
    use std::fmt::Write as _;
    use std::time::Instant;

    fn parameter(name: &str, default: usize) -> usize {
        std::env::var(name)
            .map(|s| s.parse().expect("integer benchmark setting"))
            .unwrap_or(default)
    }

    fn hex_bytes(bytes: &[u8]) -> String {
        let mut s = String::with_capacity(bytes.len() * 2);
        for b in bytes {
            write!(&mut s, "{b:02x}").unwrap();
        }
        s
    }

    let filename = std::env::var("ORB_BENCH_CSV").expect("absolute output path");
    let backend = std::env::var("ORB_BACKEND").expect("cpu or gpu");
    assert!(matches!(backend.as_str(), "cpu" | "gpu"));
    let count = parameter("ORB_BENCH_COUNT", 96);
    let warm = parameter("ORB_BENCH_WARM", 8);
    let key_id = u8::try_from(parameter("ORB_BENCH_KEY", 61)).unwrap();
    let gap = parameter("ORB_BENCH_GAP_MS", 0);
    assert!(count > 0 && count <= 1023 && warm <= 1023 - count);
    let (validator, signer) = (registered_validator(key_id), new_signer(key_id));
    let harness = izar_harness(vec![(validator, signer.clone())]).await;
    let pubkey = signer.xmss_public_key();
    let mut out = String::from(
        "backend,key_id,phase,ordinal,slot,epoch,leaf,signature_bytes,vc_ns,db_ns,sign_ns,self_verify_ns,recheck_ns,gpu_ns,hashes,submissions,bundled,generated_leaves,signing_root,pubkey,signature\n",
    );
    let mut times = Vec::with_capacity(count);
    for i in 0..warm + count {
        let slot = CURRENT_SLOT + (i as u64) * E::slots_per_epoch();
        harness.store.slot_clock.set_slot(slot);
        let data = attestation_data(slot, 1 + (i % 250) as u8);
        let epoch = data.target.epoch;
        let root = data.signing_root(harness.domain(Domain::BeaconAttester, epoch));
        let inputs = vec![attestation_to_sign(validator, data.clone())];
        if gap > 0 {
            tokio::time::sleep(Duration::from_millis(gap as u64)).await;
        }

        // Keep setup, post-verification, formatting and file I/O out of the timer.
        let start = Instant::now();
        let signed = harness.sign_attestations(inputs).await;
        let vc_ns = start.elapsed().as_nanos() as u64;
        assert_eq!(signed.len(), 1, "missing vote for slot {slot}");
        let vote = &signed[0];
        let sample = xmss::orb_take_sample().expect("real lean_xmss::sign call");
        let db_ns = super::izar::orb_db_ns();
        let self_verify_ns = PqSigner::orb_self_verify_ns();
        assert!(db_ns > 0 && sample.sign_ns > 0 && self_verify_ns > 0);
        assert!(vc_ns >= db_ns + sample.sign_ns + self_verify_ns);
        if backend == "gpu" {
            assert!(sample.bundled && sample.submissions > 0 && sample.gpu_ns > 0);
            assert_eq!(sample.leaf_count, 1024);
            assert!(sample.hashes > 0 && sample.hashes % 16_384 == 0);
        } else {
            assert!(!sample.bundled);
            assert_eq!((sample.submissions, sample.gpu_ns), (0, 0));
        }
        assert_eq!(vote.data, data);
        assert_eq!(vote.signature.leaf_index(), FIRST_LEAF + i as u32);
        let check = Instant::now();
        assert!(xmss_verify(&pubkey, root, &vote.signature));
        let recheck_ns = check.elapsed().as_nanos();
        let phase = if i < warm { "warm" } else { "measure" };
        if i >= warm {
            times.push(vc_ns);
        }
        writeln!(
            &mut out,
            "{backend},{key_id},{phase},{i},{slot},{},{},{},{vc_ns},{db_ns},{},{self_verify_ns},{recheck_ns},{},{},{},{},{},{},{},{}",
            epoch.as_u64(),
            vote.signature.leaf_index(),
            vote.signature.as_bytes().len(),
            sample.sign_ns,
            sample.gpu_ns,
            sample.hashes,
            sample.submissions,
            sample.bundled,
            sample.leaf_count,
            hex_bytes(root.as_slice()),
            hex_bytes(pubkey.as_bytes()),
            hex_bytes(vote.signature.as_bytes()),
        )
        .unwrap();
    }
    times.sort_unstable();
    let p50 = (times[(count - 1) / 2] + times[count / 2]) as f64 / 2e6;
    let p95 = times[(count * 95).div_ceil(100) - 1] as f64 / 1e6;
    std::fs::write(&filename, out).unwrap();
    eprintln!(
        "ORB_VC backend={backend} key={key_id} measured={count} warm={warm} p50_ms={p50:.6} p95_ms={p95:.6} csv={filename}"
    );
}
// ORB_BENCH_END
