// ORB_SCALE_MAINNET
// SSZ layout adapted from Lighthouse consensus/types/src/test_utils/izar.rs at fbd087d.
fn mainnet_izar_bytes() -> Vec<u8> {
    use typenum::Unsigned;
    type E = types::MainnetEthSpec;
    let mut bytes = Vec::new();
    let mut offsets = vec![];
    let mut fixed = |size| {
        if size == 0 {
            offsets.push(bytes.len());
        }
        bytes.resize(bytes.len() + if size == 0 { 4 } else { size }, 0u8);
    };
    let roots_len = E::slots_per_historical_root() * 32;
    for size in [
        // Versioning and history
        8,
        32,
        8,
        16,
        112,
        roots_len,
        roots_len,
        0,
        // Validators, balances, randomness, slashings
        0,
        0,
        E::epochs_per_historical_vector() * 32,
        <E as EthSpec>::EpochsPerSlashingsVector::to_usize() * 8,
        // Participation, finality and inactivity
        0,
        0,
        1,
        40,
        40,
        40,
        0,
        // Execution hash, withdrawals and historical summaries
        32,
        8,
        8,
        0,
        // Churn, pending operations and lookahead
        8,
        8,
        8,
        8,
        8,
        0,
        0,
        0,
        E::proposer_lookahead_slots() * 8,
        // Builders, availability, pending payments, withdrawals and bid
        0,
        8,
        E::slots_per_historical_root().div_ceil(8),
        52 * E::builder_pending_payments_limit(),
        0,
        0,
        0,
        // PTC window, attesting sets and core entry balance
        E::ptc_window_length() * E::ptc_size_izar() * 8,
        0,
        8,
    ] {
        fixed(size);
    }
    let fixed_len = bytes.len();
    bytes
        .get_mut(fixed_len - 8..)
        .expect("core entry balance in the SSZ fixture")
        .copy_from_slice(&7u64.to_le_bytes());
    // The bid has one dynamic field, the empty blob commitment list.
    let mut bid = [0u8; 224];
    bid[188..192].copy_from_slice(&224u32.to_le_bytes());
    for (i, offset) in offsets.iter().enumerate() {
        let start = bytes.len() as u32;
        bytes
            .get_mut(*offset..*offset + 4)
            .expect("fixed-width offset in the SSZ fixture")
            .copy_from_slice(&start.to_le_bytes());
        if i == offsets.len() - 3 {
            bytes.extend_from_slice(&bid);
        }
    }
    // Three 24-byte sets, following the vector's three offsets.
    for offset in [12u32, 36, 60] {
        bytes.extend_from_slice(&offset.to_le_bytes());
    }
    for epoch in 0..3u64 {
        bytes.extend_from_slice(&epoch.to_le_bytes());
        bytes.extend_from_slice(&24u32.to_le_bytes());
        bytes.extend_from_slice(&24u32.to_le_bytes());
        bytes.extend_from_slice(&0u64.to_le_bytes());
    }

    bytes
}

#[cfg(test)]
#[test]
#[ignore = "isolated 16,000-validator MainnetEthSpec Izar state, no external network"]
fn orb_scale() {
    use std::collections::{BTreeMap, BTreeSet};
    use types::{MainnetEthSpec as Main, VrfRoot, XmssPublicKey};
    const COUNT: usize = 16_000;
    const ETH: u64 = 1_000_000_000;
    let mut spec = ForkName::Izar.make_genesis_spec(Main::default_spec());
    spec.core_size = 7168;
    spec.orbit_size = 1024;
    spec.min_genesis_active_validator_count = COUNT as u64;
    let slot = Slot::new(1);
    let epoch = Main::genesis_epoch();
    assert_eq!(Main::slots_per_epoch(), 32);
    let make_state = |keys: &BTreeMap<usize, XmssPublicKey>| {
        let mut state = BeaconState::<Main>::from_ssz_bytes(&mainnet_izar_bytes(), &spec).unwrap();
        *state.core_entry_balance_mut().unwrap() = 0;
        *state.fork_mut() = spec.fork_at_epoch(epoch);
        *state.genesis_time_mut() = spec.min_genesis_time;
        let mut stake = 0u64;
        for index in 0..COUNT {
            let balance = match index {
                0..3000 => 8192,
                3000..6000 => 2048,
                // Fixed repeatable coverage of the declared 32..=100 ETH interval.
                _ => 32 + (index as u64 - 6000) % 69,
            };
            let mut placeholder = [0u8; xmss::XMSS_PUBLIC_KEY_BYTES_LEN];
            placeholder[..8].copy_from_slice(&(index as u64 + 1).to_le_bytes());
            let public = keys
                .get(&index)
                .cloned()
                .unwrap_or_else(|| XmssPublicKey::from(placeholder));
            let mut credentials = Hash256::ZERO;
            credentials[0] = 2;
            credentials[24..].copy_from_slice(&(index as u64 + 1).to_be_bytes());
            let id = state
                .add_izar_validator_to_registry(
                    &public,
                    VrfRoot::ZERO,
                    credentials,
                    balance * ETH,
                    &spec,
                )
                .unwrap();
            assert_eq!(id, index);
            let validator = state.get_validator_mut(index).unwrap();
            validator.activation_epoch = epoch;
            validator.activation_eligibility_epoch = epoch;
            assert_eq!(validator.effective_balance, balance * ETH);
            stake += balance;
        }
        *state.genesis_validators_root_mut() = state.update_validators_tree_hash_cache().unwrap();
        initialize_attesting_sets(&mut state, &spec).unwrap();
        state
            .build_committee_cache(RelativeEpoch::Current, &spec)
            .unwrap();
        let set = state.get_attesting_set(epoch).unwrap();
        assert_eq!(set.core().len(), 7168);
        assert_eq!(set.orbit().len(), 1024);
        assert_eq!(set.orbit_candidate_count, 8832);
        assert!((0u64..6000).all(|i| set.is_core(i)));
        let committees = state.get_beacon_committees_at_slot(slot).unwrap();
        let mut seen = BTreeSet::new();
        let mut duties = Vec::new();
        for committee in &committees {
            for &index in committee.committee {
                assert!(seen.insert(index));
                let core = set.is_core(index as u64);
                assert_ne!(core, set.is_orbit(index as u64));
                duties.push((index, committee.index, core));
            }
        }
        assert_eq!(duties.len(), 256);
        let count = committees.len();
        (state, duties, count, stake)
    };
    let (_, preview, _, _) = make_state(&BTreeMap::new());
    let mut actual = BTreeMap::new();
    for &(index, _, _) in &preview {
        let mut seed = [0xD1u8; 32];
        seed[..8].copy_from_slice(&(index as u64).to_le_bytes());
        let key = xmss::XmssSecretKey::from_seed_pruned(&seed, 0..=1023).unwrap();
        assert!(actual.insert(index, key.public_key()).is_none());
    }
    // Rebuild from scratch with the final registry, including the public-key cache.
    let (mut state, duties, committees, stake) = make_state(&actual);
    assert_eq!(preview, duties);
    let genesis = state.genesis_validators_root();
    let mock_hash = execution_layer::test_utils::generate_genesis_block(Default::default(), 0)
        .unwrap()
        .block_hash;
    *state.latest_block_hash_mut().unwrap() = mock_hash;
    let bid = state.latest_execution_payload_bid_mut().unwrap();
    bid.parent_block_hash = mock_hash;
    bid.execution_requests_root =
        "0x0b80410cfa53bcf5287d3c0fe0a5aed81982300c242b365a7bb2ee5af2a5c661"
            .parse()
            .unwrap();
    let mut block = state_processing::genesis::genesis_block(&state, &spec).unwrap();
    state.latest_block_header_mut().body_root = block.body_root();
    *block.state_root_mut() = state.update_tree_hash_cache().unwrap();
    let root = block.tree_hash_root();
    let core_count = duties.iter().filter(|d| d.2).count();
    println!(
        "\nORB_SCALE validators=16000 core=7168 orbit=1024 slot=1 committees={committees} duties=256 genesis={genesis:#x} root={root:#x} stake_eth={stake} assigned_core={core_count} assigned_orbit={} actual_keys=256",
        256 - core_count
    );
    for (index, committee, core) in duties {
        let key = state.get_validator(index).unwrap().xmss_pubkey();
        assert_eq!(&key, actual.get(&index).unwrap());
        println!(
            "ORB_DUTY index={index} committee={committee} core={core} pk=0x{}",
            hex::encode(key.as_bytes())
        );
    }
}
