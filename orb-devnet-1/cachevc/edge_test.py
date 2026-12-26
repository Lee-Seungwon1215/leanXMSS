#!/usr/bin/env python3
"""Reproduce the standalone CPU cache checks after prepare.py and backend.py.

From work/orb with rustc on PATH, run:
    python3 -B cachevc/edge_test.py --lean-root ~/leanXMSS

Only rustc and the Python standard library are used. The original _opt trees
are read to check that the isolated sources match the backend.py transform.
No Cargo, Lighthouse or Metal code is run. Both cache slots use CPU hashing.
"""
import argparse
from pathlib import Path
import subprocess as sp
from tempfile import TemporaryDirectory

import backend


HERE = Path(__file__).resolve().parent


def check_version(version, lean_root, rustc):
    root = HERE / f"lean{version}" / "crates"
    original = lean_root / f"leanVM_0.{version}.0_opt" / "crates"
    names = ("tree.rs", "scheme.rs", "lib.rs")
    inputs = [(original / "lean_xmss/src" / name).read_text() for name in names]
    expected = backend.transform(*inputs, version)
    for name, text in zip(names, expected):
        path = root / "lean_xmss/src" / name
        if path.read_text() != text:
            raise ValueError(f"{path} does not match the isolated cache patch")

    with TemporaryDirectory(dir=root / "lean_xmss") as tmp:
        dest = Path(tmp)
        flags = [rustc, "--edition=2024", "-C", "opt-level=2", "-C", "target-cpu=native",
                 "-L", f"dependency={dest}"]
        libs = []
        for name in ("keccak256", "lean_xmss"):
            output = dest / f"lib{name}.rlib"
            sp.run(flags + ["--crate-type=rlib", "--crate-name", name, "--cfg", 'feature="std"',
                            str(root / name / "src/lib.rs"), "-o", str(output)] + libs, check=True)
            libs.extend(["--extern", f"{name}={output}"])
        executable = dest / "checker"
        sp.run(flags + ["--crate-name", "cache_checker", str(HERE / "edge_test.rs"),
                        "-o", str(executable)] + libs, check=True)
        sp.run([str(executable)], check=True)
    print(version, "cache behavior & verification PASS", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lean-root", type=Path, default=Path.home() / "leanXMSS")
    parser.add_argument("--rustc", default="rustc")
    args = parser.parse_args()
    for version in ("22", "23", "25"):
        check_version(version, args.lean_root.expanduser().resolve(), args.rustc)


if __name__ == "__main__":
    main()
