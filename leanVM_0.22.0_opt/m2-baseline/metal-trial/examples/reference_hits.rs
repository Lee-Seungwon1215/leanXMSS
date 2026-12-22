//! Independent CPU enumeration for auditing GPU work counts after the benchmark.
use lean_xmss::{LeanXmssPublicKey, internals::{TWEAK_MSG, address, codeword, pk_public_param, tweak}};
use std::{env, fs};

fn hex32(value: &str) -> [u8; 32] {
    assert_eq!(value.len(), 64);
    std::array::from_fn(|i| u8::from_str_radix(&value[2*i..2*i+2], 16).unwrap())
}

fn main() {
    let args: Vec<_> = env::args().collect();
    let limit: u64 = args[2].parse().unwrap();
    let mut randomizers = [0; 64];
    let mut digests = [0; 64];
    let oracle = fs::read_to_string(&args[1]).unwrap();
    for row in oracle.lines() {
        let cols: Vec<_> = row.split('\t').collect();
        if !matches!(cols[2], "primary" | "warmup" | "extra") { continue; }
        let id: u32 = cols[1].parse().unwrap();
        let base = u128::from_str_radix(cols[4],16).unwrap();
        let pk = LeanXmssPublicKey::from_bytes(&hex32(cols[6]));
        let mut input = [0; 80];
        input[..16].copy_from_slice(pk_public_param(&pk));
        input[16..32].copy_from_slice(&address(&tweak(TWEAK_MSG, 0, id)));
        input[32..64].copy_from_slice(&hex32(cols[5]));
        let fixed = keccak256::final_state(&input);
        for first in (0..limit).step_by(64) {
            let n = (limit-first).min(64) as usize;
            for (k,r) in randomizers[..n].iter_mut().enumerate() {
                *r = base.wrapping_add(u128::from(first + k as u64));
            }
            keccak256::digest_halves_from(&fixed,8,&randomizers[..n],&mut digests[..n]);
            for (k,d) in digests[..n].iter().enumerate() {
                if codeword(&d.to_le_bytes()).is_some() { println!("{id}\t{}",first+k as u64); }
            }
        }
    }
}
