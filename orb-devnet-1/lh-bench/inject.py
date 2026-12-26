"""Append an ignored real-VC signing test to an isolated adapted Lighthouse tree."""
from pathlib import Path
import argparse


def replace(text, before, after):
    if text.count(before) != 1:
        raise ValueError(f"unexpected Lighthouse source for {before}")
    return text.replace(before, after)


def main(root):
    vc = root / 'validator_client'
    izar = vc / 'lighthouse_validator_store/src/izar.rs'
    test = izar.with_name('izar_tests.rs')
    pq = vc / 'signing_method/src/pq.rs'
    xmss = (root / 'crypto/xmss/src/lib.rs').read_text()
    if 'fn orb_take_sample' not in xmss:
        raise ValueError("Apply lh-adapt first (requires xmss::orb_take_sample)")
    db_text = izar.read_text()
    sign_text = pq.read_text()
    tests = test.read_text()
    start = '// ORB_BENCH_BEGIN'
    if start in tests:
        tests = tests.split(start, 1)[0].rstrip() + '\n'
    if 'fn orb_db_ns()' not in db_text:
        db_text = replace(db_text,
            '            let leaf_index = slashing_protection\n',
            '''            #[cfg(test)]
            let orb_db_timer = std::time::Instant::now();
            let leaf_index = slashing_protection
''')
        db_text = replace(db_text,
            '            // A reservation that committed before expiry stays with the same signing root.',
            '''            #[cfg(test)]
            ORB_DB_NS.store(orb_db_timer.elapsed().as_nanos() as u64, std::sync::atomic::Ordering::Relaxed);
            // A reservation that committed before expiry stays with the same signing root.''')
        db_text += '''
#[cfg(test)]
static ORB_DB_NS: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
#[cfg(test)]
pub(super) fn orb_db_ns() -> u64 {
    ORB_DB_NS.swap(0, std::sync::atomic::Ordering::Relaxed)
}
'''
    if 'fn orb_self_verify_ns()' not in sign_text:
        sign_text = replace(sign_text,
            '        if !types::xmss_verify(&self.xmss_public_key(), signing_root, &signature) {',
            '''        let orb_verify_timer = std::time::Instant::now();
        if !types::xmss_verify(&self.xmss_public_key(), signing_root, &signature) {''')
        sign_text = replace(sign_text,
            '''            return Err(Error::InvalidPqXmssCache);
        }
        Ok(signature)
    }''',
            '''            return Err(Error::InvalidPqXmssCache);
        }
        ORB_VERIFY_NS.store(orb_verify_timer.elapsed().as_nanos() as u64, std::sync::atomic::Ordering::Relaxed);
        Ok(signature)
    }

    #[doc(hidden)]
    pub fn orb_self_verify_ns() -> u64 {
        ORB_VERIFY_NS.swap(0, std::sync::atomic::Ordering::Relaxed)
    }''')
        sign_text += '''
static ORB_VERIFY_NS: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
'''
    tests += Path(__file__).with_name('benchmark.rs').read_text()
    for path, src in [(izar, db_text), (pq, sign_text), (test, tests)]:
        if path.read_text() != src:
            path.write_text(src)
            print('Patched', path)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tree", type=Path)
    main(parser.parse_args().tree)
