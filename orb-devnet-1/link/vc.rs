// ORB_WIRE_VC
// This isolated process accepts one set of slot-one duties for a disposable
// Izar genesis. The controller passes the roots and indices, never a secret.
#[tokio::test]
#[ignore = "explicit, local disposable orb-pair fixtures only"]
async fn orb_live_vc() {
    use std::io::{BufRead, Write};
    let root: Hash256 = std::env::var("ORB_BLOCK_ROOT").unwrap().parse().unwrap();
    let genesis: Hash256 = std::env::var("ORB_GENESIS_ROOT").unwrap().parse().unwrap();
    let backend = std::env::var("ORB_BACKEND").unwrap();
    assert!(matches!(backend.as_str(),"cpu" | "gpu"));
    let assignments = std::env::var("ORB_DUTIES").unwrap();
    let mut validators = Vec::new();
    let mut duties = Vec::new();
    let mut seen = std::collections::BTreeSet::new();
    for item in assignments.split(',') {
        let (committee, index) = item.split_once('/').unwrap();
        let validator_index: u64 = index.parse().unwrap();
        assert!(validator_index < 32 && seen.insert(validator_index));
        let seed = (validator_index + 1) as u8;
        let signer = new_signer(seed);
        let id = types::xmss_deposit_pubkey(&signer.xmss_public_key());
        validators.push((id, signer.clone()));
        duties.push((id, signer, validator_index, committee.parse::<u64>().unwrap()));
    }
    let mut spec = ForkName::Izar.make_genesis_spec(types::MinimalEthSpec::default_spec());
    spec.core_size = 16;
    spec.orbit_size = 16;
    let store = harness_without_leaf_counters(spec, validators, None).await;
    for (id, _, idx, _) in &duties { store.store.set_validator_index(id, *idx); }
    assert_eq!(store.store.start_izar_leaf_counters(Some(17)).unwrap().not_started, 0);
    let slot = Slot::new(1);
    store.store.slot_clock.set_slot(slot.as_u64());
    let data = AttestationData {
        slot, beacon_block_root: root,
        target: Checkpoint { root, epoch: E::genesis_epoch() },
        ..Default::default()
    };
    let domain = store.spec.get_domain(E::genesis_epoch(), Domain::BeaconAttester,
        &store.spec.fork_at_epoch(E::genesis_epoch()), genesis);
    let signing_root = data.signing_root(domain);
    println!("\nORB_READY {}", duties.len());
    std::io::stdout().flush().unwrap();
    let mut lines = std::io::stdin().lock().lines();
    for (id, signer, index, committee) in duties {
        assert_eq!(lines.next().unwrap().unwrap(), format!("VOTE {index}"));
        let inputs = vec![AttestationToSign {
            attester_index:index, pubkey:id, committee_index:committee, data:data.clone(),
        }];
        let start = std::time::Instant::now();
        let signed = store.sign_attestations(inputs).await;
        let vc_ns = start.elapsed().as_nanos();
        assert_eq!(signed.len(),1);
        let v = &signed[0];
        let sample = xmss::orb_take_sample().expect("sign must run");
        let db_ns = super::izar::orb_db_ns();
        assert_eq!((v.attester_index,v.committee_index),(index,committee));
        assert_eq!(v.data, data);
        assert_eq!(v.signature.leaf_index(),17);
        assert!(db_ns>0 && PqSigner::orb_self_verify_ns()>0);
        assert!(xmss_verify(&signer.xmss_public_key(), signing_root, &v.signature));
        if backend=="gpu" {
            assert!(sample.submissions>0 && sample.gpu_ns>0 && sample.bundled);
            assert_eq!(sample.leaf_count,1024);
        } else { assert_eq!(sample.submissions,0); }
        let sig_hex: String = v.signature.as_bytes().iter().map(|b|format!("{b:02x}")).collect();
        println!("ORB_RESPONSE {index} {sig_hex} {vc_ns} {} {db_ns} {} {} {}",
            sample.sign_ns,sample.gpu_ns,sample.submissions,sample.bundled);
        std::io::stdout().flush().unwrap();
    }
}
