
// ORB_REPLAY_V1
#[cfg(all(test, feature = "orb-metal", target_os = "macos"))]
mod orb_replay {
    use super::*;
    use lean_xmss::metal_chains::{self as metal, Finish, Sample, Variant, Vote};
    use std::fmt::Write as _;
    use std::sync::mpsc::sync_channel;
    use std::time::Instant;

    use rayon::prelude::*;
    static MULTI: std::sync::atomic::AtomicBool=std::sync::atomic::AtomicBool::new(false);
    const CAPACITY: usize = 256;
    const STEP: usize = 89; // coprime with both fixture sizes

    #[derive(Clone)]
    struct Input {
        pk: XmssPublicKey,
        root: [u8; 32],
        signature: XmssSignature,
    }

    impl Input {
        // Same padding as types::pq::signatures::xmss_message.
        fn message(&self) -> [u8; XMSS_MESSAGE_BYTES_LEN] {
            let mut message = [0; XMSS_MESSAGE_BYTES_LEN];
            message[..32].copy_from_slice(&self.root);
            message
        }
        fn vote(&self) -> Vote {
            (
                LeanXmssPublicKey::from_bytes(self.pk.as_bytes()),
                self.message(),
                LeanXmssSignature::from_bytes(self.signature.as_bytes()),
            )
        }
    }

    fn load() -> Vec<Input> {
        let text = std::fs::read_to_string(std::env::var_os("ORB_REPLAY_INPUT").unwrap()).unwrap();
        let mut seen = std::collections::HashSet::new();
        let mut inputs = Vec::new();
        for line in text.lines() {
            let columns: Vec<_> = line.split(',').collect();
            let [pk, root, signature, leaf] = columns.as_slice() else { panic!("bad replay row") };
            let row = Input {
                pk: pk.parse().unwrap(),
                root: decode_hex(root).unwrap(),
                signature: signature.parse().unwrap(),
            };
            assert_eq!(row.signature.leaf_index(), leaf.parse::<LeafIndex>().unwrap());
            assert!(seen.insert((row.pk, row.signature.leaf_index())));
            inputs.push(row);
        }
        if std::env::var("ORB_REPLAY_SLOT").as_deref() == Ok("1") {
            assert_eq!(inputs.len(), CAPACITY, "expected 256 distinct voters at one slot");
            for input in &inputs {
                assert_eq!(input.root, inputs[0].root);
                assert_eq!(input.signature.leaf_index(), 17);
            }
            // Duplicate (pubkey, leaf) pairs were rejected above.
        } else {
            assert_eq!(inputs.len(), 384, "expected four VC runs of 96 measured votes");
        }
        inputs
    }

    struct Timing {
        ns: u128,
        gpu: Option<Sample>,
    }

    fn check_batch(batch: &[Input], gpu: bool, reject: Option<usize>) -> Timing {
        assert!(metal::take_sample().is_none(), "stale GPU results");
        let start = Instant::now();
        let valid = if gpu {
            // Time conversion from the Lighthouse byte types, initial packing,
            // job preparation, GPU submission, synchronization and result checks.
            let votes = batch.iter().map(Input::vote).collect::<Vec<_>>();
            metal::verify_batch(&votes).expect("Metal replay")
        } else if batch.len()>1 && MULTI.load(std::sync::atomic::Ordering::Relaxed) {
            batch.par_iter().map(|v| super::verify(&v.pk, &v.message(), &v.signature)).collect()
        } else {
            batch.iter().map(|v| super::verify(&v.pk, &v.message(), &v.signature)).collect()
        };
        let ns = start.elapsed().as_nanos();
        let sample = metal::take_sample();
        assert!(ns > 0);
        assert_eq!(valid.len(), batch.len());
        for (i, &result) in valid.iter().enumerate() {
            assert_eq!(result, reject != Some(i), "wrong verdict at index {i}");
        }
        if gpu {
            let s = sample.expect("missing Metal submission");
            assert_eq!(s.rows, batch.len());
            assert!(s.threads > 0 && s.gpu_ns > 0);
        } else {
            assert!(sample.is_none(), "CPU replay used Metal");
        }
        Timing { ns, gpu: sample }
    }

    fn preflight(inputs: &[Input], gpu: bool) {
        for chunk in inputs.chunks(CAPACITY) {
            check_batch(chunk, gpu, None);
        }
        // Damage a path byte, not the signed message. This still reaches the
        // GPU tail and tests the result at a nonzero index in the mixed batch.
        for count in [1, CAPACITY] {
            let mut mixed = inputs[..count].to_vec();
            let index = count / 2;
            mixed[index].signature.0[XMSS_SIGNATURE_BYTES_LEN - 1] ^= 1;
            check_batch(&mixed, gpu, Some(index));
        }
        eprintln!("ORB_PREFLIGHT gpu={gpu} valid={} altered_rejected=2", inputs.len());
    }

    #[test]
    #[ignore = "local Lighthouse VC fixture replay on Apple Metal"]
    fn verify_vc_batch() {
        let pairs: usize = std::env::var("ORB_REPLAY_PAIRS").unwrap().parse().unwrap();
        let warm: usize = std::env::var("ORB_REPLAY_WARM").unwrap().parse().unwrap();
        assert!(pairs >= 80 && pairs % 2 == 0 && warm % 2 == 0);
        if std::env::var("ORB_RAYON").as_deref()==Ok("1") {
            MULTI.store(true, std::sync::atomic::Ordering::Relaxed);
            rayon::ThreadPoolBuilder::new().num_threads(8).build_global().unwrap();
            eprintln!("ORB_RAYON threads={}",rayon::current_num_threads());
        }
        let mut inputs = load();
        let size = inputs.len();
        // A selected batch is contiguous, even if it wraps past the end.
        inputs.extend_from_within(..CAPACITY - 1);
        let inputs = &inputs[..];
        let mut out = String::from(
            "signature_bytes,phase,pair,batch,offset,order,cpu_ns,gpu_wall_ns,gpu_ns,gpu_rows,gpu_threads\n"
        );

        // Each thread has independent TLS. One outstanding synchronous request
        // at a time. No overlap, each timer starts on the executing thread.
        metal::use_cpu();
        preflight(&inputs[..size], false);
        std::thread::scope(|scope| {
            let (request, jobs) = sync_channel::<(usize, usize)>(0);
            let (reply, result) = sync_channel::<Timing>(0);
            let (ready, wait) = sync_channel::<()>(0);
            let worker = scope.spawn(move || {
                let info = metal::pipeline(Variant::Sorted).unwrap();
                eprintln!("ORB_REPLAY device={} kernel={} width={} finish=Fused capacity={CAPACITY}",
                          info.device, info.kernel, info.width);
                metal::prepare_verify(Variant::Sorted, 64, CAPACITY, Finish::Fused, 64).unwrap();
                preflight(&inputs[..size], true);
                ready.send(()).unwrap();
                for (offset, n) in jobs {
                    reply.send(check_batch(&inputs[offset..offset + n], true, None)).unwrap();
                }
                metal::use_cpu();
            });
            wait.recv().unwrap();
            for n in [1, CAPACITY] {
                for round in 0..(warm + pairs) {
                    let (phase, pair) = if round < warm {
                        ("warm", round)
                    } else {
                        ("measure", round - warm)
                    };
                    let offset = (round * STEP) % size;
                    let cpu = || check_batch(&inputs[offset..offset + n], false, None);
                    let gpu = || {
                        request.send((offset, n)).unwrap();
                        result.recv().unwrap()
                    };
                    let (c, g, order) = if pair % 2 == 0 {
                        let c = cpu();
                        (c, gpu(), "AB")
                    } else {
                        let g = gpu();
                        (cpu(), g, "BA")
                    };
                    let s = g.gpu.unwrap();
                    writeln!(&mut out, "{},{phase},{pair},{n},{offset},{order},{},{},{},{},{}",
                        XMSS_SIGNATURE_BYTES_LEN,c.ns,g.ns,s.gpu_ns,s.rows,s.threads).unwrap();
                }
            }
            drop(request);
            worker.join().unwrap();
        });
        std::fs::write(std::env::var_os("ORB_REPLAY_OUTPUT").unwrap(), out).unwrap();
    }
}
