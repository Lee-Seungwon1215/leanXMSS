// ORB_SLOT_VC
#[tokio::test]
#[ignore = "offline Izar slot-1 duty workload"]
async fn orb_slot_sign() {
    use std::fmt::Write as _;
    use types::MainnetEthSpec as M;
    let root: Hash256 = std::env::var("ORB_BLOCK_ROOT").unwrap().parse().unwrap();
    let genesis: Hash256 = std::env::var("ORB_GENESIS_ROOT").unwrap().parse().unwrap();
    let backend = std::env::var("ORB_BACKEND").unwrap();
    assert!(matches!(backend.as_str(),"cpu" | "gpu"));
    let spec = Arc::new(ForkName::Izar.make_genesis_spec(M::default_spec()));
    assert_eq!((spec.core_size, spec.orbit_size), (7168, 1024));
    let path = tempdir().unwrap();
    let mut validators = InitializedValidators::from_definitions(
        ValidatorDefinitions::open_or_create(path.path()).unwrap(),
        path.path().into(),Default::default()).await.unwrap();
    let db = SlashingDatabase::open_or_create(&path.path().join("slashing.sqlite")).unwrap();
    let assignments = std::fs::read_to_string(std::env::var_os("ORB_SLOT_DUTIES").unwrap()).unwrap();
    let mut duties = Vec::new();
    let mut indices = std::collections::BTreeSet::new();
    for row in assignments.lines() {
        let fields = row.split(',').collect::<Vec<_>>();
        let index = fields[0].parse::<u64>().unwrap();
        let committee = fields[1].parse::<u64>().unwrap();
        assert!(index < 16000 && indices.insert(index));
        let mut seed = [0xD1u8;32];
        seed[..8].copy_from_slice(&index.to_le_bytes());
        let mut vrf = seed;
        vrf[31] = 0xA8;
        let signer = Arc::new(PqSigner::from_seeds(
            PqSeeds::new(Zeroizing::new(seed),Zeroizing::new(vrf)), xmss_leaves(), VRF_TREE_DEPTH).unwrap());
        let pk = signer.xmss_public_key();
        assert_eq!(fields[2].parse::<XmssPublicKey>().unwrap(),pk);
        let id = types::xmss_deposit_pubkey(&pk);
        validators.set_pq_signer(id, signer).unwrap();
        db.register_validator(id).unwrap();
        duties.push((id,pk,index,committee));
    }
    assert_eq!(duties.len(),256);
    let runtime = TestRuntime::default();
    let store = Arc::new(LighthouseValidatorStore::<TestingSlotClock,M>::new(
        validators,db,genesis,spec.clone(),None,slot_clock_at(1),&Config::default(),runtime.task_executor.clone()));
    for (id, _, i, _) in &duties { store.set_validator_index(id, *i); }
    assert_eq!(store.start_izar_leaf_counters(Some(17)).unwrap().not_started,0);
    let data = AttestationData {
        slot:Slot::new(1),beacon_block_root:root,
        target:Checkpoint{ root,epoch:M::genesis_epoch() },..Default::default()
    };
    let domain = spec.get_domain(M::genesis_epoch(),Domain::BeaconAttester,
        &spec.fork_at_epoch(M::genesis_epoch()),genesis);
    let signing_root = data.signing_root(domain);
    let mut csv = String::from("index,committee,vc_ns,sign_ns,db_ns,self_verify_ns,gpu_ns,hashes,submissions,pk,root,signature,leaf\n");
    let hex = |bytes:&[u8]| bytes.iter().map(|v|format!("{v:02x}")).collect::<String>();
    for (id,pk,index,committee) in duties {
        let inputs=vec![AttestationToSign{pubkey:id,attester_index:index,committee_index:committee,data:data.clone()}];
        let start=std::time::Instant::now();
        let signed:Vec<SingleAttestationIzar>=store.sign_izar_attestations(inputs).map(|batch|batch.unwrap()).concat().await;
        let vc_ns=start.elapsed().as_nanos();
        assert_eq!(signed.len(),1);
        let vote=&signed[0];
        let sample=xmss::orb_take_sample().unwrap();
        assert_eq!((vote.attester_index,vote.committee_index,vote.signature.leaf_index()),(index,committee,17));
        assert_eq!(vote.data,data);
        assert!(xmss_verify(&pk, signing_root,&vote.signature));
        if backend=="gpu" {
            assert!(sample.gpu_ns>0 && sample.submissions>0 && sample.bundled && sample.leaf_count==1024);
        } else {assert_eq!((sample.gpu_ns,sample.submissions),(0,0));}
        let db_ns=super::izar::orb_db_ns();
        let self_ns=PqSigner::orb_self_verify_ns();
        assert!(db_ns>0 && self_ns>0);
        writeln!(csv,"{index},{committee},{vc_ns},{},{db_ns},{self_ns},{},{},{},{},{},{},17",
            sample.sign_ns, sample.gpu_ns,sample.hashes,sample.submissions,
            hex(pk.as_bytes()),hex(signing_root.as_slice()),hex(vote.signature.as_bytes())).unwrap();
    }
    std::fs::write(std::env::var_os("ORB_BENCH_CSV").unwrap(),csv).unwrap();
    println!("ORB_SLOT backend={backend} votes=256");
}
