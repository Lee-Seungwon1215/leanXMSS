"""Restore the original Lighthouse traces and check the published tables offline."""
import argparse
import csv
import hashlib
import json
import lzma
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
SRC = REPO / "orb-devnet-1" / "cachevc"
CHUNK = 1024 * 1024


def restore(dest):
    for line in (HERE / "raw/SHA256SUMS").read_text().splitlines():
        digest, name = line.split("  ", 1)
        rel = Path(name)
        if len(rel.parts) != 4 or rel.parts[0] != "raw" or ".." in rel.parts:
            raise ValueError(rel)
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        original = HERE / rel
        if original.name == "signed.bin":
            with target.open("xb") as out:
                for part in sorted(original.parent.glob("signed.bin.*.xz")):
                    with lzma.open(part, "rb") as inp:
                        shutil.copyfileobj(inp, out, length=CHUNK)
        else:
            shutil.copyfile(original, target)
        check = hashlib.sha256()
        with target.open("rb") as f:
            for data in iter(lambda: f.read(CHUNK), b""):
                check.update(data)
        if check.hexdigest() != digest:
            raise ValueError(f"Raw data mismatch in {name}")
    print("All original raw data hashes matched.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true", help="Run the stock Rust verifiers")
    parser.add_argument("--out", type=Path, help="Keep a restored copy in a new directory")
    parser.add_argument("--excel", action="store_true", help="Check the published workbook against the CSV tables with openpyxl")
    args = parser.parse_args()
    env = dict(os.environ)
    env.pop("PYTHONOPTIMIZE", None)
    with tempfile.TemporaryDirectory() as tmp:
        dest = args.out.resolve() if args.out else Path(tmp) / "cachevc"
        dest.mkdir(parents=True, exist_ok=False)
        for path in ["src", "meta"]:
            shutil.copytree(SRC / path, dest / path)
        for path in list(SRC.glob("*.py")):
            shutil.copyfile(path, dest / path.name)
        restore(dest)
        binaries = json.loads((dest / "meta/binaries.json").read_text())
        for group in ("main", "full"):
            for version, sha in binaries.items():
                run_info = json.loads((dest / "raw" / group / version / "run.json").read_text())
                if run_info["binary_sha256"] != sha or run_info["status"] != 0:
                    raise ValueError(f"Unexpected executable or run failure in {group}/{version}")

        def run(script, *params):
            subprocess.run([sys.executable, "-B", str(dest / script), *params], env=env, check=True)

        if args.verify:
            run("oracle.py", str(REPO))
            if json.loads((dest / "oracle_results.json").read_text()) != json.loads((HERE / "oracle_results.json").read_text()):
                raise ValueError("Independent CPU verification differed")
        else:
            shutil.copyfile(HERE / "oracle_results.json", dest / "oracle_results.json")
        run("analyze.py")
        run("report.py")
        for item in (dest / "tables").iterdir():
            published = (HERE if item.name.startswith("REPORT.") else HERE / "tables") / item.name
            if item.read_bytes() != published.read_bytes():
                raise ValueError(f"Regenerated file differs from {published}")
        with (dest / "tables/by-count.csv").open(encoding="utf-8-sig") as f, (HERE / "tables/main-18.csv").open(encoding="utf-8-sig") as m:
            items = [x for x in csv.DictReader(f) if int(x["반복 세트"]) == 20]
            if items != list(csv.DictReader(m)):
                raise ValueError("Main 18-size subset differs")
        if args.excel:
            shutil.copyfile(HERE / "Lighthouse-B3-cache.xlsx", dest / "tables/Lighthouse-B3-cache.xlsx")
            subprocess.run([sys.executable, "-B", str(SRC / "check_book.py"), str(dest / "tables")],
                           env=env, check=True)
        print("All CSV tables, audit and report matched the published results.")


if __name__ == "__main__":
    main()
