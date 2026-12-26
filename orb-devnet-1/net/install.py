"""Append only to a disposable Lighthouse checkout; originals are not overwritten."""
import argparse
import pathlib

HERE = pathlib.Path(__file__).resolve().parent
RELATIVE = "beacon_node/beacon_chain/src/block_production/izar/tests.rs"
MARK = "// ORB_PAIR_IZAR_V1\n"


def install(root):
    path = pathlib.Path(root).resolve() / RELATIVE
    manifest = pathlib.Path(root).resolve() / 'beacon_node/beacon_chain/Cargo.toml'
    cargo = manifest.read_text()
    if 'orb-gossip = ' not in cargo:
        assert cargo.count('[features]\n') == cargo.count('[dependencies]\n') == 1
        cargo = cargo.replace('[features]\n', '[features]\norb-gossip = ["dep:lighthouse_network", "dep:libp2p"]\n')
        cargo = cargo.replace('[dependencies]\n', '[dependencies]\n'
                              'lighthouse_network = { workspace = true, optional = true }\n'
                              'libp2p = { workspace = true, optional = true }\n')
    text = path.read_text()
    previous, _, _ = text.partition(MARK)
    begin = previous.index('fn genesis_harness()')
    end = previous.index('#[tokio::test]', begin)
    helper = previous[begin:end].replace('fn genesis_harness()', 'fn orb_genesis()')
    key = '&[seed; 32], 0..=31'
    if helper.count(key) != 1 or 'spec.orbit_size = 16;' not in helper or 'mock_execution_layer()' not in helper:
        raise RuntimeError('Unexpected Lighthouse test fixture. Expected fbd087d.')
    # Public synthetic fixture only. Keep the signer, block and PTC leaves disjoint.
    helper = helper.replace(key, '&[seed; 32], 0..=1023')
    updated = previous.rstrip() + '\n\n' + MARK + helper + (HERE / 'orb_gossip.rs').read_text() + (HERE / 'orb_pair.rs').read_text()
    if manifest.read_text() != cargo:
        manifest.write_text(cargo)
    if text != updated:
        path.write_text(updated)
    print(path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('disposable_lighthouse')
    install(parser.parse_args().disposable_lighthouse)
