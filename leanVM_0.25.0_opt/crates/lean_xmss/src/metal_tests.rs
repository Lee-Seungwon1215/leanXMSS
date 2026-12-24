//! Cross-check the Metal paths on the same inputs as this release's CPU implementation.
use crate::{
    LeanXmssExpandedSecretKey, LeanXmssPublicKey, LeanXmssSignature, Message, N, RANDOMIZER_LEN, V, codeword,
    digest_input, first_randomizer, key_values, message_digest, metal_chains as mc, metal_trial as mt,
    metal_wots as mw, randomizer_plus, sign, verify,
};

fn unhex<const L: usize>(text: &str) -> [u8; L] {
    assert_eq!(text.len(), 2 * L);
    std::array::from_fn(|i| u8::from_str_radix(&text[2 * i..2 * i + 2], 16).unwrap())
}
fn known() -> mc::Vote {
    let mut lines = include_str!("../tests/lean_xmss/known_answer.hex").lines();
    let pk = LeanXmssPublicKey::from_bytes(&unhex(lines.next().unwrap()));
    let sig = LeanXmssSignature::from_bytes(&unhex(lines.next().unwrap()));
    (pk, std::array::from_fn(|i| (7 * i + 3) as u8), sig)
}
fn reject_cases() -> Vec<mc::Vote> {
    include_str!("../tests/lean_xmss/known_answer_rejects.hex")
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

fn cpu() {
    mt::configure(None).unwrap();
    mw::use_cpu(true);
    mc::use_cpu();
}

#[test]
#[ignore = "requires a Metal device"]
fn metal_sign_matches_cpu() {
    cpu();
    let seed = [29; 32];
    let sk = LeanXmssExpandedSecretKey::pruned(&seed, 1022..=2049).unwrap();
    let pk = sk.public_key();
    let sk_prf = key_values(&seed, &sk.leaf_indices()).1;
    for (k, e) in [1022u32, 1587, 2049].into_iter().enumerate() {
        let msg: Message = std::array::from_fn(|i| (i * 3 + 13 * k) as u8);
        cpu();
        let reference = sign(&sk, &msg, e);
        let sample = mt::take_sample().unwrap();
        assert_eq!(sample.submissions, 0);
        assert!(mw::take_sample().is_none());
        let base = first_randomizer(&sk_prf, &pk.public_param, e, &msg);
        assert_eq!(randomizer_plus(&base, sample.candidate.unwrap()), reference.randomizer);
        mw::use_cpu(false);
        let cfg = mt::Config {
            threads: [32, 64, 128][k],
            groups: [3, 64, 31][k],
            budget: if k == 1 {
                mt::Budget::Adaptive { target_ns: 250_000 }
            } else {
                mt::Budget::Fixed(8)
            },
        };
        mt::configure(Some(cfg)).unwrap();
        for (j, variant) in [
            mw::Variant::Fused,
            mw::Variant::Two,
            mw::Variant::Four,
            mw::Variant::InterLeaf,
        ]
        .into_iter()
        .enumerate()
        {
            let t = [32, 64, 128][(j + k) % 3];
            mw::prepare(variant, t).unwrap();
            let got = sign(&sk, &msg, e);
            let gs = mt::take_sample().unwrap();
            let ls = mw::take_sample().unwrap();
            assert!(gs.submissions > 0 && gs.gpu_ns > 0 && ls.gpu.end > ls.gpu.start);
            assert_eq!(gs.candidate, sample.candidate);
            assert_eq!(ls.count, [2, 1024, 2][k]);
            assert_eq!(got.to_bytes(), reference.to_bytes());
            assert!(verify(&pk, &msg, &got));
            for (first, n) in [(0, 1), (77, 37), (u32::MAX - 1023, 1024)] {
                mw::check_leaves(&pk.public_param, &seed, first, n).unwrap();
            }
        }
    }
    cpu();
}

#[test]
#[ignore = "requires a Metal device"]
fn metal_trial_windows_and_carry() {
    let (pk, m, sig) = known();
    let e = sig.leaf_index();
    let input = digest_input(&[0; RANDOMIZER_LEN], &pk.public_param, &pk.merkle_root, e, &m);
    let base = [0xff; RANDOMIZER_LEN];
    let accepted = |c| {
        codeword(&message_digest(
            &randomizer_plus(&base, c),
            &pk.public_param,
            &pk.merkle_root,
            e,
            &m,
        ))
        .is_some()
    };
    let least = (1..crate::MAX_RANDOMIZER_TRIALS).find(|&c| accepted(c)).unwrap();
    mt::configure(Some(mt::Config {
        threads: 64,
        groups: 17,
        budget: mt::Budget::Fixed(17),
    }))
    .unwrap();
    assert_eq!(mt::search_range(&input, &base, 1..least).unwrap().candidate, None);
    assert_eq!(
        mt::search_range(&input, &base, 1..least + 1).unwrap().candidate,
        Some(least)
    );
    assert_eq!(mt::search_range(&input, &base, least..least).unwrap().submissions, 0);
    // Place the known answer at the last allowed 32-bit trial, also the reduction's sentinel.
    let last = u64::from(u32::MAX);
    let mut start = sig.randomizer;
    let mut sub = last;
    for b in start.iter_mut().rev() {
        let (d, borrow) = b.overflowing_sub(sub as u8);
        *b = d;
        sub = (sub >> 8) + u64::from(borrow);
    }
    assert_eq!(
        mt::search_range(&input, &start, last..last + 1).unwrap().candidate,
        Some(last)
    );
    assert!(mt::search_range(&input, &base, last..last + 2).is_err());
    assert!(mt::search_range(&input[..input.len() - 1], &base, 0..1).is_err());
    cpu();
}

#[test]
#[ignore = "requires a Metal device"]
fn metal_verify_matches_cpu() {
    cpu();
    let mut votes = reject_cases();
    assert_eq!(votes.len(), 11);
    let reject = votes.clone();
    assert!(votes.iter().all(|(pk, m, s)| !verify(pk, m, s)));
    votes.insert(0, known());
    for (i, e) in [0u32, 128, 0x8000_0055, u32::MAX].into_iter().enumerate() {
        let sk = LeanXmssExpandedSecretKey::pruned(&[i as u8 + 7; 32], e..=e).unwrap();
        let m: Message = std::array::from_fn(|j| (j + i) as u8);
        let s = sign(&sk, &m, e);
        votes.insert(i * 3 + 1, (sk.public_key(), m, s));
    }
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
            let mut got = vec![[[0; N]; V]; valid_inputs.len()];
            mc::recover(&valid_inputs, &mut got).unwrap();
            assert_eq!(got, ends);
        }
    }
    cpu();
}
