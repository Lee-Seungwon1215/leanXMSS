#!/usr/bin/env python3
"""Port Lighthouse's local Izar test harness to a native-width leanXMSS revision.

Use a fresh disposable Lighthouse tree per version. No keys, DBs or network
traffic may be shared across versions. The VRF dependency is unchanged.
"""
from pathlib import Path
import argparse
import json
import os
import re

HERE = Path(__file__).resolve().parent
LIGHTHOUSE = "fbd087d2ebafcb5944a1e1a80e868efd13f21720"
PARAMS = {"22": (32, 1556, 16), "23": (36, 1894, 32), "25": (40, 2264, 16)}
LITERAL_FILES = """
beacon_node/store/src/hdiff.rs
beacon_node/beacon_chain/src/validator_pubkey_cache.rs
beacon_node/http_api/src/izar_duties_tests.rs
consensus/state_processing/src/per_block_processing/izar.rs
consensus/state_processing/src/per_epoch_processing/izar.rs
validator_client/slashing_protection/src/xmss_leaf_tests.rs
validator_client/slashing_protection/src/parallel_tests.rs
validator_client/slashing_protection/src/slashing_database.rs
validator_client/initialized_validators/src/lib.rs
validator_client/lighthouse_validator_store/src/izar_tests.rs
validator_client/signing_method/src/pq.rs
consensus/types/src/builder/builder.rs
consensus/types/src/validator/validator.rs
""".split()


def patch(root, lean_root, version, backend):
    pk, sig, budget = PARAMS[version]
    prefix = 48 - pk
    n = pk // 2
    metal = backend != "cpu"
    variant = f"leanVM_0.{version}.0" + ("_opt" if metal else "")
    lean = (lean_root / variant / "crates/lean_xmss").resolve(strict=True)
    fixture = (lean / "tests/lean_xmss/known_answer.hex").read_text()
    if [len(bytes.fromhex(line)) for line in fixture.splitlines()[:2]] != [pk, sig]:
        raise ValueError(f"native fixture dimensions in {variant} do not match expected widths")
    files = {}

    def read(name):
        if name not in files:
            files[name] = (root / name).read_text()
        return files[name]

    def sub(name, before, after, count=1):
        src = read(name)
        if src.count(before) != count:
            raise ValueError(f"unexpected {name} (expected {count} occurrence(s) of {before!r}); use a fresh Lighthouse {LIGHTHOUSE}")
        files[name] = src.replace(before, after)

    sub("Cargo.toml",
        'lean_xmss = { git = "https://github.com/leanEthereum/leanVM", rev = "9e2be15fa108cebd2b374f20e7e5955af6cacdbf" }',
        f'lean_xmss = {{ path = {json.dumps(os.path.relpath(lean, root), ensure_ascii=False)} }}')
    if metal:
        sub("crypto/xmss/Cargo.toml", "[features]",
            '[features]\ndefault = ["orb-metal"]\norb-metal = ["lean_xmss/metal-trial", "lean_xmss/metal-timings"]')
    lib = "crypto/xmss/src/lib.rs"
    sub(lib, "|| lean_xmss::sign(&self.0, message, leaf_index)", "|| orb_sign(&self.0, message, leaf_index)")
    instrumentation = (HERE / "orb.rs").read_text()
    instrumentation = instrumentation.replace("ORB_DEFAULT_GPU", "true" if backend == "gpu" else "false")
    instrumentation = instrumentation.replace("ORB_BUDGET", str(budget))
    if not metal:
        instrumentation = instrumentation.replace('feature = "orb-metal"', 'any()')
    files[lib] += instrumentation

    if version != "25":
        sub(lib, "of 40\n//! and 2264 bytes respectively. A signature carries its own big-endian leaf index.",
            f"of {pk}\n//! and {sig} bytes respectively. A signature carries its own little-endian leaf index.")
        sub(lib, "(public parameter followed by Merkle root)", "(Merkle root followed by public parameter)")
        sub(lib, "The 40-byte public key.", f"The {pk}-byte public key.")
        sub(lib, "The 2264-byte signature.", f"The {sig}-byte signature.")
        sub("consensus/types/src/core/consts.rs", "XMSS_DEPOSIT_PREFIX: [u8; 8] = [0; 8];",
            f"XMSS_DEPOSIT_PREFIX: [u8; {prefix}] = [0; {prefix}];")
        keys = "consensus/types/src/pq/keys.rs"
        sub(keys, "XmssPublicKey::from(padded_digest(&preimage))",
            "XmssPublicKey::from(padded_digest::<XMSS_PUBLIC_KEY_BYTES_LEN>(&preimage))")
        sub(keys, "super::VrfRoot::from(padded_digest(&preimage))",
            "super::VrfRoot::from(padded_digest::<40>(&preimage))")
        sub(keys, "fn padded_digest(preimage: &[u8]) -> [u8; 40] {\n    let mut bytes = [0; 40];",
            "fn padded_digest<const LEN: usize>(preimage: &[u8]) -> [u8; LEN] {\n    let mut bytes = [0; LEN];")
        sub(keys, "last 40 bytes", f"last {pk} bytes")
        sub(keys, "eight-byte prefix", f"{prefix}-byte prefix")
        sub("crypto/eth2_keystore/src/pq.rs", "PQ_PUBKEY_LEN: usize = 40;", f"PQ_PUBKEY_LEN: usize = {pk};")
        sub("validator_client/slashing_protection/src/slashing_database.rs",
            "length(xmss_public_key) = 40", f"length(xmss_public_key) = {pk}", 2)
        package = "validator_client/initialized_validators/src/izar_package.rs"
        files[package] = read(package).replace("0.25", f"0.{version}")
        sub(package, "8 + 20 * nodes", f"8 + {n} * nodes")
        for before, after in [("1288", 8 + n * 64), ("80 * 1024 * 1024 + 8", f"{4 * n} * 1024 * 1024 + 8"), ("48", 8 + 2 * n)]:
            sub(package, f"xmss_record_len(), {before}", f"xmss_record_len(), {after}")

        for name in LITERAL_FILES:
            src, changed = re.subn(r"(XmssPublicKey::from\(\[[^\]\n]*; )40(\]\))",
                                   lambda m: m[1] + str(pk) + m[2], read(name))
            if not changed:
                raise ValueError(f"missing public key literal in {name}")
            files[name] = src
        sub("consensus/state_processing/src/per_block_processing/izar.rs",
            "let mut key = [0; 40];", f"let mut key = [0; {pk}];")
        sub("consensus/types/src/pq/signatures.rs", "message[32..], [0; 8]", "message[32..], [0; XMSS_MESSAGE_BYTES_LEN - 32]")
        pq = "validator_client/signing_method/src/pq.rs"
        sub(pq, "deposit_pubkey.as_serialized()[..8], [0; 8]", f"deposit_pubkey.as_serialized()[..{prefix}], [0; {prefix}]")
        sub(pq, "deposit_pubkey.as_serialized()[8..], [0xab; 40]", f"deposit_pubkey.as_serialized()[{prefix}..], [0xab; {pk}]")
        for kind, size in [("builder", 85), ("validator", 150)]:
            name = f"consensus/types/src/{kind}/{kind}.rs"
            files[name] = (read(name).replace("[0x11; 40]", f"[0x11; {pk}]")
                           .replace('"11".repeat(40)', f'"11".repeat({pk})')
                           .replace('"00".repeat(8)', f'"00".repeat({prefix})')
                           .replace("last 40 bytes", f"last {pk} bytes")
                           .replace("the 40 bytes", f"the {pk} bytes")
                           .replace("the 40-byte", f"the {pk}-byte")
                           .replace(f"ssz_fixed_len(), {size}", f"ssz_fixed_len(), {size - 40 + pk}"))
        sub("consensus/types/src/validator/validator.rs", "hash32_concat(&[0x11; 32], &chunk(&[0x11; 8]))",
            "[0x11; 32]" if pk == 32 else "hash32_concat(&[0x11; 32], &chunk(&[0x11; 4]))")

        files["crypto/xmss/test_vectors/known_answer.hex"] = fixture
        tests = "crypto/xmss/src/tests.rs"
        files[tests] = (read(tests).replace("bindings-v0.25.0", f"bindings-v0.{version}.0")
                        .replace(", 40);", f", {pk});").replace(".repeat(40)", f".repeat({pk})")
                        .replace("2264", str(sig)).replace("2263", str(sig - 1))
                        .replace("8 + 2 * 20", f"8 + 2 * {n}")
                        .replace("to_be_bytes()", "to_le_bytes()").replace("from_be_bytes(", "from_le_bytes(")
                        .replace("XMSS_PUBLIC_KEY_BYTES_LEN.div_ceil(32), 2", f"XMSS_PUBLIC_KEY_BYTES_LEN.div_ceil(32), {(pk+31)//32}")
                        .replace("XMSS_SIGNATURE_BYTES_LEN.div_ceil(32), 71", f"XMSS_SIGNATURE_BYTES_LEN.div_ceil(32), {(sig+31)//32}")
                        .replace("public_key_tree_hash_root_is_that_of_two_chunks", "public_key_tree_hash_matches_fixed_width"))
        sub(tests, "second_chunk[..8]", f"second_chunk[..{pk - 32}]")
        if pk == 32:
            sub(tests, "hash32_concat(&first_chunk, &second_chunk)", "first_chunk")
            sub(tests, '    assert!(serde_json::from_str::<XmssPublicKey>(&format!("\\"0x{}\\"", "ab".repeat(32))).is_err());', '    assert!(serde_json::from_str::<XmssPublicKey>(&format!("\\"0x{}\\"", "ab".repeat(XMSS_PUBLIC_KEY_BYTES_LEN - 1))).is_err());')
    return files


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("lighthouse", type=Path)
    p.add_argument("version", choices=PARAMS)
    p.add_argument("backend", choices=("cpu", "gpu", "dual"), default="dual", nargs="?")
    p.add_argument("--lean-root", type=Path, default=Path(__file__).resolve().parents[2])
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()
    root = args.lighthouse.resolve(strict=True)
    files = patch(root, args.lean_root, args.version, args.backend)
    if not args.dry_run:
        for name, text in files.items():
            (root / name).write_text(text)
    print(f"Lighthouse 0.{args.version}.0 {args.backend}: {len(files)} files " +
          ("checked" if args.dry_run else "patched"))


if __name__ == "__main__":
    main()
