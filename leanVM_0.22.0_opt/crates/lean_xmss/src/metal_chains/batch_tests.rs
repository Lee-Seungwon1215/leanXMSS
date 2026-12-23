//! Compare every batch configuration with scalar verification on valid and rejected votes.
use crate::{
    LeanXmssExpandedSecretKey, LeanXmssPublicKey, LeanXmssSignature, Message, N, V, metal_chains as mc, sign, verify,
};

fn unhex<const L: usize>(text: &str) -> [u8; L] {
    assert_eq!(text.len(), 2 * L);
    std::array::from_fn(|i| u8::from_str_radix(&text[2 * i..2 * i + 2], 16).unwrap())
}
fn known() -> mc::Vote {
    let mut lines = include_str!("../../tests/lean_xmss/known_answer.hex").lines();
    let pk = LeanXmssPublicKey::from_bytes(&unhex(lines.next().unwrap()));
    let sig = LeanXmssSignature::from_bytes(&unhex(lines.next().unwrap()));
    (pk, std::array::from_fn(|i| (7 * i + 3) as u8), sig)
}
fn reject_cases() -> Vec<mc::Vote> {
    include_str!("../../tests/lean_xmss/known_answer_rejects.hex")
        .lines()
        .map(|line| {
            let mut fields = line.split_whitespace().skip(1);
            let pk = LeanXmssPublicKey::from_bytes(&unhex(fields.next().unwrap()));
            let message = unhex(fields.next().unwrap());
            let sig = LeanXmssSignature::from_bytes(&unhex(fields.next().unwrap()));
            assert!(fields.next().is_none());
            (pk, message, sig)
        })
        .collect()
}

#[test]
#[ignore = "requires a Metal device"]
fn metal_verify_matches_cpu() {
    mc::use_cpu();
    #[cfg(feature = "metal-trial")]
    {
        crate::metal_trial::configure(None).unwrap();
        crate::metal_wots::use_cpu(true);
    }
    let mut votes = reject_cases();
    assert_eq!(votes.len(), 11);
    let reject = votes.clone();
    assert!(votes.iter().all(|(pk, m, s)| !verify(pk, m, s)));
    let (pk, message, sig) = known();
    assert!(verify(&pk, &message, &sig));
    votes.insert(0, (pk, message, sig));
    for (i, e) in [0u32, 128, 0x8000_0055, u32::MAX].into_iter().enumerate() {
        let sk = LeanXmssExpandedSecretKey::pruned(&[i as u8 + 7; 32], e..=e).unwrap();
        let m: Message = std::array::from_fn(|j| (j + i) as u8);
        let s = sign(&sk, &m, e);
        votes.insert(i * 3 + 1, (sk.public_key(), m, s));
    }
    let mut bad_path = votes[0].clone();
    let mut bytes = bad_path.2.to_bytes();
    bytes[crate::SIG_SIZE - 1] ^= 1;
    bad_path.2 = LeanXmssSignature::from_bytes(&bytes);
    votes.insert(2, bad_path);
    let mut bad_message = votes[0].clone();
    bad_message.1[0] ^= 1;
    votes.push(bad_message);
    let expected: Vec<_> = votes.iter().map(|(pk, m, s)| verify(pk, m, s)).collect();
    assert_eq!(expected.iter().filter(|&&v| v).count(), 5);
    let valid_inputs: Vec<_> = votes.iter().filter_map(mc::Input::from_vote).collect();
    let ends: Vec<_> = valid_inputs.iter().map(mc::Input::ends).collect();
    assert_eq!(mc::verify_batch(&votes).unwrap(), expected);
    for variant in [
        mc::Variant::Flat,
        mc::Variant::Pair,
        mc::Variant::Compact,
        mc::Variant::Sorted,
    ] {
        mc::prepare(variant, 32, votes.len()).unwrap();
        assert_eq!(
            votes.iter().map(|(pk, m, s)| verify(pk, m, s)).collect::<Vec<_>>(),
            expected
        );
        assert_eq!(mc::verify_batch(&votes).unwrap(), expected);
        assert_eq!(mc::take_sample().unwrap().rows, valid_inputs.len());
        for finish in [
            mc::Finish::Leaf,
            mc::Finish::Split,
            mc::Finish::Fused,
            mc::Finish::FusedValues,
            mc::Finish::FusedPaths,
            mc::Finish::FusedBoth,
        ] {
            mc::prepare_verify(variant, 64, votes.len(), finish, 32).unwrap();
            assert_eq!(mc::verify_batch(&votes).unwrap(), expected, "{variant:?} {finish:?}");
            let sample = mc::take_sample().unwrap();
            assert!(sample.gpu_ns > 0);
            assert_eq!(sample.rows, valid_inputs.len());
            assert_eq!(mc::verify_batch(&reject).unwrap(), vec![false; reject.len()]);
            assert_eq!(mc::verify_batch(&votes[..1]).unwrap(), vec![true]);
            assert!(mc::verify_batch(&[]).unwrap().is_empty());
            assert!(mc::take_sample().is_none());
            assert!(verify(&votes[0].0, &votes[0].1, &votes[0].2));
            assert_eq!(mc::take_sample().unwrap().rows, 1);
            let mut got = vec![[[0; N]; V]; valid_inputs.len()];
            mc::recover(&valid_inputs, &mut got).unwrap();
            assert_eq!(got, ends);
        }
    }
    mc::prepare_verify(mc::Variant::Sorted, 64, 1, mc::Finish::Fused, 32).unwrap();
    assert!(mc::prepare_verify(mc::Variant::Sorted, 64, 1, mc::Finish::Fused, 0).is_err());
    assert!(mc::verify_batch(&votes).is_err());
    assert_eq!(mc::verify_batch(&votes[..1]).unwrap(), vec![true]);
    assert_eq!(mc::take_sample().unwrap().rows, 1);
    mc::use_cpu();
    assert_eq!(mc::verify_batch(&votes).unwrap(), expected);
    assert!(mc::take_sample().is_none());
}
