"""Join the native Izar VC to the isolated peers. Only touch a generated checkout."""
from pathlib import Path
import sys
import re
repo = Path(sys.argv[1]).resolve()
here = Path(__file__).resolve().parent
vc = repo/'validator_client/lighthouse_validator_store/src/izar_tests.rs'
bn = repo/'beacon_node/beacon_chain/src/block_production/izar/tests.rs'
tests = vc.read_text().partition('// ORB_WIRE_VC')[0]
genesis = '''        std::env::var("ORB_GENESIS_ROOT").map(|s| s.parse::<Hash256>().expect("genesis root")).unwrap_or(GENESIS_VALIDATORS_ROOT),
        spec.clone(),'''
if genesis not in tests:
    before = '        GENESIS_VALIDATORS_ROOT,\n        spec.clone(),'
    assert tests.count(before)==1
    tests = tests.replace(before,genesis)
vc.write_text(tests.rstrip()+'\n\n'+(here/'vc.rs').read_text())
text=bn.read_text().partition('// ORB_WIRE_BN')[0]
if '// ORB_VC_INIT' in text:
    text=text.replace('// ORB_VC_INIT', 'let mut orb_signer = OrbVc::new(state.genesis_validators_root(),root,&duties);')
    text,n=re.subn(r'// ORB_VC_INPUT\s*let sig = xmss_sign\(&keys\[i\], data.signing_root\(domain\), LEAF\).unwrap\(\);', 'let sig = orb_signer.sign(i);\n            assert!(types::xmss_verify(&keys[i].public_key(), data.signing_root(domain), &sig));',text)
    assert n>0 and '// ORB_VC_INPUT' not in text
    text=text.replace('sign_ns={sign_ns}', 'vc_ipc_local_check_ns={sign_ns}')
assert 'orb_signer.sign(i)' in text
bn.write_text(text.rstrip()+'\n\n'+(here/'bn.rs').read_text())
# Use the same unmodified Fused verification kernel for a single received vote.
p=repo/'crypto/xmss/src/lib.rs'
lib=p.read_text().partition('// ORB_WIRE_RX')[0]
if 'if ORB_RX.get()' not in lib:
    before='    lean_xmss::verify(\n'
    assert lib.count(before)==1
    lib=lib.replace(before,'''    if ORB_RX.get() {
        return lean_xmss::metal_chains::verify_batch(&[(
            LeanXmssPublicKey::from_bytes(public_key.as_bytes()),
            *message,
            LeanXmssSignature::from_bytes(signature.as_bytes()),
        )]).expect("Metal verification error")[0];
    }
''' + before)
p.write_text(lib.rstrip()+'\n\n'+(here/'rx.rs').read_text())
wire=bn.read_text()
if 'xmss::orb_begin_rx' not in wire:
    before = '    let mut valid_votes = Vec::new();'
    assert before in wire
    wire=wire.replace(before,'''    let rx_gpu = std::env::var("ORB_RX_BACKEND").unwrap_or_else(|_|"cpu".into()) == "gpu";
    xmss::orb_begin_rx(rx_gpu);
''' + before)
    wire=wire.replace('        wire.accept().await;', '''        let rx_gpu_ns = xmss::orb_rx_gpu_ns();
        assert_eq!(rx_gpu_ns>0,rx_gpu);
        wire.accept().await;''')
    wire=wire.replace('duplicate_rejected=true vote_root={:#x}"','duplicate_rejected=true vote_root={:#x} rx_gpu_ns={rx_gpu_ns}"')
    wire=wire.replace('    assert!(tx.wait().unwrap().success());', '''    xmss::orb_end_rx();
    assert!(tx.wait().unwrap().success());''')
    assert 'rx_gpu_ns={rx_gpu_ns}' in wire
    bn.write_text(wire)
lib=p.read_text().partition('// ORB_REPLAY_V1')[0]
p.write_text(lib.rstrip()+'\n\n'+(here.parent/'replay/test.rs').read_text())
for path, name in [(vc,here/'slot.rs'), (bn,here.parent/'net/scale.rs')]:
    s=name.read_text()
    path.write_text(path.read_text().partition(s.splitlines()[0])[0].rstrip()+'\n\n'+s)
manifest=repo/'crypto/xmss/Cargo.toml'
raw=manifest.read_text()
if 'rayon = ' not in raw:
    manifest.write_text(raw.replace('[dev-dependencies]', '[dev-dependencies]\nrayon = { workspace = true }'))
