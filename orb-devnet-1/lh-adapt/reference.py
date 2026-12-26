#!/usr/bin/env python3
"""Independently validate VC rows with an unmodified CPU leanXMSS checkout.

Builds two tiny leaf libraries with rustc, without Cargo, Metal or Lighthouse.
This is a correctness check, never a timing run.
"""
import argparse
import csv
import json
from pathlib import Path
import struct
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
WIDTHS = {"22": (32, 1556), "23": (36, 1894), "25": (40, 2264)}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def build(root, rustc, dest):
    common = [rustc, "--edition=2024", "-C", "opt-level=2", "-C", "target-cpu=native",
              "-L", f"dependency={dest}"]
    libraries = []
    for name in ("keccak256", "lean_xmss"):
        output = dest / f"lib{name}.rlib"
        subprocess.run(common + ["--crate-type=rlib", "--crate-name", name, "--cfg", 'feature="std"',
                                 str(root / name / "src/lib.rs"), "-o", str(output)] + libraries,
                       check=True)
        libraries.extend(["--extern", f"{name}={output}"])
    executable = dest / "reference"
    subprocess.run(common + [str(HERE / "reference.rs"), "-o", str(executable)] + libraries, check=True)
    return executable


def records(path, widths, replay_all):
    pk, sig = widths
    seen = {}
    checked = {"cpu": 0, "gpu": 0}
    replayed = 0
    output = bytearray()
    for backend in checked:
        files = sorted(path.glob(f"*-{backend}.csv"))
        require(files, f"no *-{backend}.csv under {path}")
        for file in files:
            with file.open(newline="") as src:
                rows = list(csv.DictReader(src))
            require(rows, f"empty file {file}")
            for i, row in enumerate(rows):
                label = f"{file} line {i+2}"
                key, leaf = int(row["key_id"]), int(row["leaf"])
                message = bytes.fromhex(row["signing_root"])
                public = bytes.fromhex(row["pubkey"])
                signature = bytes.fromhex(row["signature"])
                require((len(message), len(public), len(signature)) == (32, pk, sig), label)
                require(row["backend"] == backend and int(row["signature_bytes"]) == sig, label)
                if backend == "cpu":
                    require((key, leaf) not in seen, f"repeated leaf in {label}")
                    seen[key, leaf] = message, public, signature
                else:
                    require(seen.pop((key, leaf), None) == (message, public, signature),
                            f"pair mismatch in {label}")
                # Both copies are verified. Deterministic signing runs once per
                # unique selected input, after comparing the copies bytewise.
                replay = backend == "cpu" and (replay_all or i in (0, len(rows)-1))
                output.extend(struct.pack("<BBI", key, int(replay), leaf) + message + public + signature)
                replayed += replay
                checked[backend] += 1
    require(not seen, f"{len(seen)} unmatched CPU rows")
    return output, checked, replayed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version", choices=WIDTHS)
    parser.add_argument("data", type=Path, nargs="?", help="single-version VC data folder, omit for KAT only")
    parser.add_argument("--lean-root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--rustc", default="rustc")
    parser.add_argument("--all", action="store_true", help="re-sign every unique VC input instead of endpoints")
    args = parser.parse_args()
    root = args.lean_root / f"leanVM_0.{args.version}.0" / "crates"
    kat = (root / "lean_xmss/tests/lean_xmss/known_answer.hex").read_text().splitlines()
    public, signature = (bytes.fromhex(line) for line in kat[:2])
    require((len(public), len(signature)) == WIDTHS[args.version], "unexpected reference fixture")
    payload, checked, expected = bytearray(), {"cpu": 0, "gpu": 0}, 0
    if args.data is not None:
        payload, checked, expected = records(args.data, WIDTHS[args.version], args.all)
    total = sum(checked.values())
    data = public + signature + struct.pack("<I", total) + payload
    with tempfile.TemporaryDirectory(dir=HERE) as tmp:
        executable = build(root, args.rustc, Path(tmp))
        result = subprocess.run([str(executable)], input=data, stdout=subprocess.PIPE, check=True)
    count, keys, signed = map(int, result.stdout.split())
    require((count, signed) == (total, expected), "reference check incomplete")
    print(json.dumps({"official_cpu_version": f"0.{args.version}.0", "kat_passed": True,
                      "vc_verified": checked, "unique_keys": keys, "wrong_message_rejected": count,
                      "byte_identical_pairs": checked["cpu"], "unique_inputs_resigned": signed}))


if __name__ == "__main__":
    main()
