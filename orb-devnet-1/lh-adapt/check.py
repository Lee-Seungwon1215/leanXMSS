#!/usr/bin/env python3
"""Check the patch against a clean checkout without modifying it or building Rust."""
from pathlib import Path
from tempfile import TemporaryDirectory
import argparse
import shutil
import subprocess
import sys
import adapt

p = argparse.ArgumentParser(description=__doc__)
p.add_argument("lighthouse", type=Path)
p.add_argument("--lean-root", type=Path, default=Path(__file__).resolve().parents[2])
p.add_argument("--rustfmt", default="rustfmt")
args = p.parse_args()
source = args.lighthouse.resolve()
home = Path(__file__).resolve().parent
for version, (pk, size, _) in adapt.PARAMS.items():
    for backend in ("cpu", "gpu", "dual"):
        patches = adapt.patch(source, args.lean_root, version, backend)
        with TemporaryDirectory(dir=home) as tmp:
            tree = Path(tmp)
            for name in set(patches).union({
                "validator_client/lighthouse_validator_store/src/izar_tests.rs",
                "validator_client/lighthouse_validator_store/src/izar.rs",
                "validator_client/signing_method/src/pq.rs",
                "beacon_node/beacon_chain/src/block_production/izar/tests.rs",
                "beacon_node/beacon_chain/Cargo.toml",
            }):
                path = tree / name
                path.parent.mkdir(exist_ok=True, parents=True)
                if name in patches:
                    path.write_text(patches[name])
                else:
                    shutil.copyfile(source / name, path)
            for script in ("lh-bench/inject.py", "net/install.py"):
                if (home.parent / script).exists():
                    subprocess.run([sys.executable, str(home.parent / script), str(tree)],
                                   check=True, stdout=subprocess.DEVNULL)
            lib = (tree / "crypto/xmss/src/lib.rs").read_text()
            assert "fn orb_take_sample" in lib and "|| orb_sign(" in lib
            assert f"{size}-byte signature" in lib and f"{pk}-byte public key" in lib
            if backend != "cpu":
                assert "metal-timings" in (tree / "crypto/xmss/Cargo.toml").read_text()
            subprocess.run([args.rustfmt, "--edition", "2024", "--config", "skip_children=true",
                            "--emit", "stdout", *map(str, tree.rglob("*.rs"))],
                           check=True, stdout=subprocess.DEVNULL)
            print(f"0.{version}.0 {backend}: patches + Rust parse OK")
