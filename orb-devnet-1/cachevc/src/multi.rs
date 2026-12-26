// ORB_MULTI: compare four stores with matching disposable, publicly defined keys.
// One invocation of the native streaming signer per batch. No crypto changes.
#[tokio::test]
#[ignore = "local Izar multi-validator test fixtures only"]
async fn orb_multi_sign() {
    use types::MainnetEthSpec as M;
    use std::{io::Write as _,collections::{BTreeMap,BTreeSet}, time::Instant};
    let root:Hash256=std::env::var("ORB_BLOCK_ROOT").unwrap().parse().unwrap();
    let genesis:Hash256=std::env::var("ORB_GENESIS_ROOT").unwrap().parse().unwrap();
    let plan=std::fs::read_to_string(std::env::var_os("MULTI_PLAN").unwrap()).unwrap();
    let target=std::path::PathBuf::from(std::env::var_os("MULTI_DIR").unwrap());
    let mk=|s:&str|std::io::BufWriter::new(std::fs::OpenOptions::new().create_new(true).write(true).open(target.join(s)).unwrap());
    let (mut batches,mut traces,mut raw)=(mk("batches.csv"),mk("traces.csv"),mk("signed.bin"));
    writeln!(batches,"step,phase,round,n,arm,backend,epoch,first_ns,wall_ns,chunks,first_count,workers,signature_bytes,root").unwrap();
    writeln!(traces,"step,backend,position,index,leaf,thread,poll,worker,db_begin,db_enter,db_commit,sign_begin,sign_ns,end,verify_ns,config_ns,trial_ns,gpu_ns,first_gpu_start,first_gpu_end,candidate,hashes,submissions,cache_status,bundled,leaf_count").unwrap();
    let spec=Arc::new(ForkName::Izar.make_genesis_spec(M::default_spec()));
    assert_eq!((spec.core_size,spec.orbit_size,M::slots_per_epoch()),(7168,1024,32));
    let assignments=std::fs::read_to_string(std::env::var_os("ORB_SLOT_DUTIES").unwrap()).unwrap();
    let mut duties=Vec::new();
    let mut slots=BTreeMap::new();
    for row in assignments.lines() {
        let fields:Vec<_>=row.split(',').collect();
        let index=fields[0].parse::<u64>().unwrap();
        let committee=fields[1].parse::<u64>().unwrap();
        assert!(index<16000 && slots.insert(index,duties.len()).is_none());
        let mut seed=[0xD1u8;32];
        seed[..8].copy_from_slice(&index.to_le_bytes());
        let mut vrf=seed;vrf[31]=0xA8;
        let signer=Arc::new(PqSigner::from_seeds(PqSeeds::new(Zeroizing::new(seed),Zeroizing::new(vrf)),xmss_leaves(), VRF_TREE_DEPTH).unwrap());
        let pk=signer.xmss_public_key();
        assert_eq!(fields[2].parse::<XmssPublicKey>().unwrap(),pk);
        let id=types::xmss_deposit_pubkey(&pk);
        duties.push((id,pk,index,committee,signer));
    }
    assert_eq!(duties.len(),256);
    let runtime=TestRuntime::default();
    let mut stores=Vec::new();
    let first_leaf=std::env::var("MULTI_LEAF").unwrap().parse::<u32>().unwrap();
    assert!(first_leaf>17);
    let mut next_leaf=[first_leaf;256];
    for _ in 0..4 {
        let path=tempdir().unwrap();
        let mut validators=InitializedValidators::from_definitions(
            ValidatorDefinitions::open_or_create(path.path()).unwrap(),
            path.path().into(),Default::default()).await.unwrap();
        let db=SlashingDatabase::open_or_create(&path.path().join("slashing.sqlite")).unwrap();
        for (id,_,_,_,signer) in &duties {
            validators.set_pq_signer(*id,signer.clone()).unwrap();
            db.register_validator(*id).unwrap();
        }
        let store=Arc::new(LighthouseValidatorStore::<TestingSlotClock,M>::new(
            validators,db,genesis,spec.clone(),None,slot_clock_at(1),&Config::default(),runtime.task_executor.clone()));
        for (id,_,i,_,_) in &duties { store.set_validator_index(id,*i); }
        assert_eq!(store.start_izar_leaf_counters(Some(first_leaf)).unwrap().not_started,0);
        stores.push((store,path));
    }
    let workers=stores[0].0.izar_keys.multi_workers();
    assert!(stores.iter().all(|(s,_)|s.izar_keys.multi_workers()==workers));
    eprintln!("MULTI_READY workers={workers} keys=256 first_leaf={first_leaf}");
    let mut last_epoch=0;
    for row in plan.lines().skip(1) {
        let f=row.split(',').map(|x|x.parse::<usize>().unwrap()).collect::<Vec<_>>();
        let &[step,phase,round,n,epoch,offset,stride,o0,o1,o2,o3]=f.as_slice() else {panic!("bad plan")};
        assert!(epoch>last_epoch && n>0 && n<=256 && stride%2==1);
        last_epoch=epoch;
        let epoch=Epoch::new(epoch as u64);
        let slot=Slot::new(1+32*epoch.as_u64());
        let mut head=root;
        head[..8].copy_from_slice(&epoch.as_u64().to_le_bytes());
        let data=AttestationData{slot,beacon_block_root:head,
            source:Checkpoint{epoch:Epoch::new(epoch.as_u64()-1),root},
            target:Checkpoint{epoch,root:head},..Default::default()};
        let domain=spec.get_domain(epoch,Domain::BeaconAttester,&spec.fork_at_epoch(epoch),genesis);
        let signing_root=data.signing_root(domain);
        let keys=(0..n).map(|pos|(offset+pos*stride)%256).collect::<Vec<_>>();
        let mut canonical=None;
        let order=[o0,o1,o2,o3];
        let mut sorted=order;
        sorted.sort_unstable();
        assert_eq!(sorted,[0,1,2,3]);
        for (arm,kind) in order.into_iter().enumerate() {
            let gpu=kind%2==1;
            let backend=["cpu","gpu","cpu_cache","gpu_cache"][kind];
            let expected_cache=if kind<2 {0} else if step==0 || phase==3 {1} else {2};
            let store=&stores[kind].0;
            store.slot_clock.set_slot(slot.as_u64());
            let inputs:Vec<_>=keys.iter().map(|&i| {
                let (id,_,index,committee,_)=&duties[i];
                AttestationToSign{pubkey:*id,attester_index:*index,committee_index:*committee,data:data.clone()}
            }).collect();
            xmss::multi_select(kind as u8, phase==3);
            super::izar::multi_begin();
            let mut chunks=Vec::with_capacity(n);
            let begin=Instant::now();
            let stream=store.sign_izar_attestations(inputs);
            futures::pin_mut!(stream);
            while let Some(chunk)=stream.next().await {
                let stamp=begin.elapsed().as_nanos();
                chunks.push((stamp,chunk.unwrap()));
            }
            let wall=begin.elapsed().as_nanos();
            let stats=super::izar::multi_drain();
            assert_eq!(stats.len(),n,"incomplete signatures for {n}");
            assert_eq!(chunks.iter().map(|(_,v)|v.len()).sum::<usize>(),n);
            assert!(!chunks[0].1.is_empty());
            writeln!(batches,"{step},{phase},{round},{n},{arm},{backend},{},{},{wall},{},{},{workers},{},{signing_root:#x}",
                epoch.as_u64(),chunks[0].0,chunks.len(),chunks[0].1.len(),xmss::XMSS_SIGNATURE_BYTES_LEN).unwrap();
            let mut observations=BTreeMap::new();
            for t in stats {assert!(observations.insert(t.id.serialize(),t).is_none());}
            let mut votes=BTreeMap::new();
            for (_,chunk) in chunks {
                for v in chunk {
                    let i=slots[&v.attester_index];
                    assert!(votes.insert(i,v).is_none());
                }
            }
            let mut answers=Vec::with_capacity(n);
            let mut threads=BTreeSet::new();
            for (pos,&i) in keys.iter().enumerate() {
                let (id,pk,index,committee,_)=&duties[i];
                let v=votes.remove(&i).unwrap();
                let t=observations.remove(&id.serialize()).unwrap();
                let sample=t.sample;
                let leaf=v.signature.leaf_index();
                assert_eq!((v.attester_index,v.committee_index,leaf),(*index,*committee,next_leaf[i]));
                assert_eq!(v.data,data);
                assert!(xmss_verify(pk,signing_root,&v.signature));
                assert!(sample.sign_ns>0 && sample.trial_ns>0 && t.verify>0);
                assert_eq!(sample.cache,expected_cache,"cache mode on {backend}, step {step}");
                if gpu {
                    if sample.cache==2 {
                        assert!(!sample.bundled && sample.leaf_count==0 && sample.first_end_ns==0);
                    }else{
                        assert!(sample.bundled && sample.leaf_count==1024 && sample.first_end_ns>sample.first_start_ns);
                    }
                    assert!(sample.submissions>0 && sample.gpu_ns>0);
                    assert_eq!(sample.hashes,(sample.candidate+1).next_multiple_of(16384));
                }else{assert_eq!(sample.hashes,(sample.candidate+1).next_multiple_of(64));}
                let elapsed=|at:Instant| at.duration_since(begin).as_nanos();
                let tid=format!("{:?}",t.tid);
                threads.insert(tid.clone());
                writeln!(traces,"{step},{backend},{pos},{index},{leaf},{tid},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{}",
                    elapsed(t.poll),elapsed(t.worker),elapsed(t.db),elapsed(t.entered),elapsed(t.committed),
                    elapsed(sample.started.unwrap()),sample.sign_ns,elapsed(t.end),t.verify,sample.config_ns,sample.trial_ns,
                    sample.gpu_ns,sample.first_start_ns,sample.first_end_ns,sample.candidate,sample.hashes,sample.submissions,sample.cache,sample.bundled as u8,sample.leaf_count).unwrap();
                answers.push((v.signature,sample.candidate));
            }
            assert!(votes.is_empty() && observations.is_empty());
            assert!(threads.len()>=1);
            if let Some(expected)=canonical.as_ref(){assert_eq!(expected,&answers);}
            else {canonical=Some(answers);}
        }
        for (&i,(sig,_)) in keys.iter().zip(canonical.unwrap()) {
            raw.write_all(sig.as_bytes()).unwrap();
            next_leaf[i]+=1;
        }
        if n>=128 || step%12==0 || phase==0 {
            batches.flush().unwrap();traces.flush().unwrap();raw.flush().unwrap();
            eprintln!("MULTI_OK step={step} phase={phase} r={round} n={n} epoch={epoch} max_next_leaf={}",next_leaf.iter().max().unwrap());
        }
    }
    eprintln!("MULTI_END last_epoch={last_epoch} max_next_leaf={}",next_leaf.iter().max().unwrap());
}
