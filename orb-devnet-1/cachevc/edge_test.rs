//! CPU-only functional checks for both cache slots. Fixed disposable test key.
use lean_xmss::*;

fn main() {
    let seed = [14; 32];
    let sk = LeanXmssExpandedSecretKey::pruned(&seed, 1024..=3072).unwrap();
    let bytes = sk.cache_to_bytes();
    let pk = sk.public_key();
    let msg = [5; MESSAGE_LEN];
    let check = |key: &LeanXmssExpandedSecretKey, mode, leaf, status| {
        cache_select(mode);
        assert_eq!(cache_status(), 0);
        let s = sign(key, &msg, leaf);
        assert_eq!(cache_status(), status);
        assert!(verify(&key.public_key(), &msg, &s));
        s.to_bytes()
    };

    // Repeat only the identical input at a given key and leaf.
    let s = check(&sk, 0, 1030, 0);
    assert_eq!(s, check(&sk, 1, 1030, 1));
    assert_eq!(s, check(&sk, 1, 1030, 2));
    assert_eq!(s, check(&sk, 2, 1030, 1));
    assert_eq!(s, check(&sk, 2, 1030, 2));
    assert_eq!(s, check(&sk, 3, 1030, 1));
    assert_eq!(s, check(&sk, 4, 1030, 1));
    assert_eq!(s, check(&sk, 0, 1030, 0));

    // A freshly loaded key has its own empty slots.
    let other = LeanXmssExpandedSecretKey::from_cache_bytes(&seed, &pk, &bytes).unwrap();
    assert_eq!(s, check(&other, 1, 1030, 1));
    assert_eq!(s, check(&sk, 1, 1030, 2));

    // Cross a full block boundary, enter the one-leaf final block, and return.
    // The other slot still holds the first block.
    check(&sk, 1, 2047, 2);
    check(&sk, 1, 2048, 1);
    check(&sk, 1, 2049, 2);
    check(&sk, 1, 3072, 1);
    check(&sk, 1, 3072, 2);
    check(&sk, 1, 1024, 1);
    check(&sk, 2, 1024, 2);

    // Fresh threads see empty status but share the key's warmed slots.
    std::thread::scope(|scope| {
        for (m, k) in [(1, 1040), (2, 1041)] {
            scope.spawn(|| {
                assert_eq!(cache_status(), 0);
            });
            let key = &sk;
            scope.spawn(move || {
                check(key, m, k, 2);
            });
        }
    });
    assert_eq!(bytes, sk.cache_to_bytes());
}
