"""Start an independent run with the recorded binary, inputs and calibrated target."""
import argparse
from pathlib import Path
import shutil
import subprocess
import sys
from run import HERE,read_json,sha

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument("original",type=Path)
parser.add_argument("new_output",type=Path)
args=parser.parse_args()
src=args.original.resolve()
dst=args.new_output.resolve()
if dst.exists():
    parser.error("choose a new output path; use run.py to resume an existing run")
m=read_json(src/"manifest.json")
binary=Path("build/release/m2-trial-measure")
assert sha(src/binary)==m["base"]["binary_sha256"]
dst.mkdir(parents=True)
(dst/binary.parent).mkdir(parents=True)
shutil.copy2(src/binary,dst/binary)
shutil.copytree(src/"inputs",dst/"inputs")
for name in ("manifest.json","build-settings.json","oracle.tsv","edges.tsv","preflight.json","pilot.csv","calibration.json"):
    shutil.copy2(src/name,dst/name)
subprocess.run([sys.executable,str(HERE/"run.py"),str(dst)],check=True)
