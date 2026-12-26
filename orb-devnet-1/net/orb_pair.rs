// Local two-process Lighthouse Izar functional check. Never use a live validator.
// Genesis, committee assignments, signing domain, gossip verification, pool, fork
// choice and imports use Lighthouse code. Two MinimalEthSpec chains run with
// independent mock execution layers. Vote transport is selected explicitly.
#[tokio::test]
#[ignore = "isolated two-process Izar + mock EL; see net/README.md"]
async fn orb_pair() {
    use crate::attestation_verification::Error as GossipError;
    use ssz::Encode as _;
    use std::io::{Read as _, Write as _};
    use std::net::{Ipv4Addr, TcpListener, TcpStream};
    use std::time::{Duration, Instant};
    use types::{AttestationData, Checkpoint, SingleAttestationIzar};
    const SIG: usize = xmss::XMSS_SIGNATURE_BYTES_LEN;
    const VOTE_LEN: usize = 16 + 128 + SIG;
    const LEAF: xmss::LeafIndex = 17; // 0..5 are reserved for two blocks, envelopes and PTC
    let timeout = Duration::from_secs(150);
    let (h, keys) = orb_genesis();
    let chain = &h.chain;
    let head = chain.canonical_head.cached_head();
    let slot = Slot::new(1);
    let root = head.head_block_root();
    let state = &head.snapshot.beacon_state;
    let committees = state.get_beacon_committees_at_slot(slot).unwrap();
    let mut duties = Vec::new();
    for c in committees {
        for &i in c.committee {
            duties.push((c.index, i));
        }
    }
    assert!(!duties.is_empty());
    let data = AttestationData {
        slot,
        beacon_block_root: root,
        target: Checkpoint {
            root,
            epoch: E::genesis_epoch(),
        },
        ..Default::default()
    };
    let domain = chain.spec.get_domain(
        data.target.epoch,
        Domain::BeaconAttester,
        &state.fork(),
        state.genesis_validators_root(),
    );
    let child_port = std::env::var("ORB_TEST_RECEIVE_PORT").ok();
    let make_socket = |s: TcpStream| {
        s.set_read_timeout(Some(timeout)).unwrap();
        s.set_write_timeout(Some(timeout)).unwrap();
        s.set_nodelay(true).unwrap();
        s
    };
    if let Some(port) = child_port {
        let port = port.parse::<u16>().unwrap();
        let mut s = make_socket(TcpStream::connect((Ipv4Addr::LOCALHOST, port)).unwrap());
        s.write_all(root.as_slice()).unwrap();
        let mut wire =
            orb_wire::Wire::open(s, true, &chain.spec, slot, state.genesis_validators_root()).await;
        // ORB_VC_INIT
        for &(committee_index, i) in &duties {
            let start = Instant::now();
            // ORB_VC_INPUT
            let sig = xmss_sign(&keys[i], data.signing_root(domain), LEAF).unwrap();
            let sign_ns = start.elapsed().as_nanos();
            assert_ne!(sig, XmssSignature::empty());
            assert_eq!(sig.leaf_index(), LEAF);
            let vote = SingleAttestationIzar {
                committee_index,
                attester_index: i as u64,
                data: data.clone(),
                signature: sig,
            };
            assert_eq!(vote.ssz_bytes_len(), VOTE_LEN);
            wire.send_wait_ack(&vote).await;
            let total_ns = start.elapsed().as_nanos();
            println!(
                "ORB_TX sig={SIG} attester={i} leaf={LEAF} ssz_bytes={VOTE_LEN} sign_ns={sign_ns} sign_to_ack_ns={total_ns} vote_root={:#x}",
                vote.tree_hash_root()
            );
        }
        return;
    }

    // The launcher invokes a CPU receiver; optionally use the other test binary
    // for signing so the stock CPU and B3 can interoperate on the actual wire.
    let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).unwrap();
    listener.set_nonblocking(true).unwrap();
    let sender_bin = std::env::var_os("ORB_SENDER_BIN")
        .map(std::path::PathBuf::from)
        .unwrap_or_else(|| std::env::current_exe().unwrap());
    let mut tx = std::process::Command::new(sender_bin)
        .args(["orb_pair", "--ignored", "--nocapture", "--test-threads=1"])
        .env(
            "ORB_TEST_RECEIVE_PORT",
            listener.local_addr().unwrap().port().to_string(),
        )
        .env_remove("ORB_SENDER_BIN")
        .spawn()
        .unwrap();
    let started = Instant::now();
    let mut s = loop {
        match listener.accept() {
            Ok((stream, peer)) => {
                assert!(peer.ip().is_loopback());
                stream.set_nonblocking(false).unwrap();
                break make_socket(stream);
            }
            Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => {
                if let Some(status) = tx.try_wait().unwrap() {
                    panic!("sender exited before connection {status}");
                }
                if started.elapsed() >= timeout {
                    let _ = tx.kill();
                    let _ = tx.wait();
                    panic!("sender startup timed out");
                }
                std::thread::sleep(Duration::from_millis(10));
            }
            Err(e) => panic!("listen error {e:?}"),
        }
    };
    let mut tx_root = [0u8; 32];
    s.read_exact(&mut tx_root).unwrap();
    assert_eq!(tx_root.as_slice(), root.as_slice());
    let mut wire =
        orb_wire::Wire::open(s, false, &chain.spec, slot, state.genesis_validators_root()).await;
    let transport = wire.transport();
    println!(
        "ORB_GENESIS mock_el=true transport={transport} validators={} core={} orbit={} head={root:#x} duties={}",
        keys.len(),
        chain.spec.core_size,
        chain.spec.orbit_size,
        duties.len()
    );
    let mut valid_votes = Vec::new();
    for &(committee, i) in &duties {
        let vote = wire.receive(VOTE_LEN).await;
        assert_eq!(vote.ssz_bytes_len(), VOTE_LEN);
        assert_eq!(vote.attester_index, i as u64);
        assert_eq!(vote.committee_index, committee);
        assert_eq!(vote.signature.leaf_index(), LEAF);
        assert_eq!(vote.data, data);
        assert_ne!(vote.signature, XmssSignature::empty());
        let begin = Instant::now();
        let verified = chain
            .verify_single_attestation_izar_for_gossip(&vote, Some(types::SubnetId::from(0)))
            .unwrap();
        let verify_ns = begin.elapsed().as_nanos();
        chain.apply_attestation_to_fork_choice(&verified).unwrap();
        chain.add_to_single_attestation_pool(&verified);
        let accept_ns = begin.elapsed().as_nanos();
        wire.accept().await;
        assert!(matches!(
            chain.verify_single_attestation_izar_for_gossip(&vote, Some(types::SubnetId::from(0))),
            Err(GossipError::PriorAttestationKnown { .. })
        ));
        println!(
            "ORB_RX sig={SIG} attester={i} verify_ns={verify_ns} verify_to_pool_ns={accept_ns} duplicate_rejected=true vote_root={:#x}",
            vote.tree_hash_root()
        );
        assert!(!valid_votes.contains(&vote.signature));
        valid_votes.push(vote.signature);
    }
    assert!(tx.wait().unwrap().success());
    assert_eq!(
        chain.single_attestation_pool.read().num_signatures(),
        valid_votes.len()
    );
    let mut remaining = valid_votes.clone();
    let mut included = 0usize;
    for n in 1..=2 {
        let slot = Slot::new(n);
        let imported = make_and_import(&h, &keys, slot).await;
        let current = chain.head_beacon_block();
        let SignedBeaconBlock::Izar(block) = current.as_ref() else {
            panic!("expected Izar")
        };
        for att in block.message.body.attestations.iter() {
            for sig in att.signature.iter() {
                let index = remaining
                    .iter()
                    .position(|v| v == sig)
                    .expect("duplicate or unknown attestation signature in block");
                remaining.swap_remove(index);
                included += 1;
            }
        }
        if n == 1 {
            assert_eq!(included, 0);
        }
        println!("ORB_BLOCK slot={n} root={imported:#x} signatures_included_total={included}");
    }
    assert!(remaining.is_empty(), "missing attestation in slot 2");
    assert_eq!(included, valid_votes.len());
    println!(
        "ORB_RESULT sig={SIG} received={} imported=2 included={included} mock_el=true",
        valid_votes.len()
    );
}
