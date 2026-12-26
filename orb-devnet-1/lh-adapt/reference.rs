// Standalone correctness oracle for the synthetic Lighthouse VC benchmark.
// Compiled directly against the selected unmodified CPU-only source tree.
use lean_xmss::{
    LeanXmssExpandedSecretKey, LeanXmssPublicKey, LeanXmssSignature, MESSAGE_LEN, PUB_KEY_SIZE,
    SIG_SIZE,
};
use std::collections::BTreeMap;
use std::io::{Read, stdin};

fn read<const N: usize>(input: &mut impl Read) -> [u8; N] {
    let mut data = [0; N];
    input.read_exact(&mut data).expect("short test record");
    data
}

fn check(pk: &[u8; PUB_KEY_SIZE], sig: &[u8; SIG_SIZE], msg: &[u8; MESSAGE_LEN], leaf: u32) {
    let public = LeanXmssPublicKey::from_bytes(pk);
    let signature = LeanXmssSignature::from_bytes(sig);
    assert_eq!(public.to_bytes(), *pk);
    assert_eq!(signature.to_bytes(), *sig);
    assert_eq!(signature.leaf_index(), leaf);
    assert!(lean_xmss::verify(&public, msg, &signature));
    let mut wrong_message = *msg;
    wrong_message[0] ^= 1;
    assert!(!lean_xmss::verify(&public, &wrong_message, &signature));
}

fn main() {
    let mut input = stdin().lock();
    let kat_public = read::<PUB_KEY_SIZE>(&mut input);
    let kat_signature = read::<SIG_SIZE>(&mut input);
    let kat_message = std::array::from_fn(|i| (7 * i + 3) as u8);
    check(&kat_public, &kat_signature, &kat_message, 0xa5c3_7e19);
    let count = u32::from_le_bytes(read(&mut input));
    let mut keys = BTreeMap::new();
    let mut signed = 0;
    for _ in 0..count {
        let [id, replay] = read(&mut input);
        let leaf = u32::from_le_bytes(read(&mut input));
        assert!((1..=1023).contains(&leaf));
        let mut message = [0; MESSAGE_LEN];
        message[..32].copy_from_slice(&read::<32>(&mut input));
        let pk = read::<PUB_KEY_SIZE>(&mut input);
        let sig = read::<SIG_SIZE>(&mut input);
        if replay == 2 {
            // Additional slot trial with distinct keys and signed duties.
            let index = u64::from_le_bytes(read(&mut input));
            let mut seed = [0xD1u8; 32];
            seed[..8].copy_from_slice(&index.to_le_bytes());
            let key = LeanXmssExpandedSecretKey::pruned(&seed, 0..=1023).unwrap();
            assert_eq!(key.public_key().to_bytes(), pk);
            check(&pk, &sig, &message, leaf);
            assert_eq!(lean_xmss::sign(&key, &message, leaf).to_bytes(), sig);
            signed += 1;
            assert!(keys.insert(id, key).is_none());
            continue;
        }
        let key = keys.entry(id).or_insert_with(|| {
            // Matches the public test fixture from Lighthouse's izar_tests.rs.
            LeanXmssExpandedSecretKey::pruned(&[id; 32], 0..=1023).unwrap()
        });
        assert_eq!(key.public_key().to_bytes(), pk);
        check(&pk, &sig, &message, leaf);
        if replay == 1 {
            assert_eq!(lean_xmss::sign(key, &message, leaf).to_bytes(), sig);
            signed += 1;
        }
    }
    let mut trailer = [0];
    assert_eq!(input.read(&mut trailer).unwrap(), 0);
    println!("{} {} {}", count, keys.len(), signed);
}
