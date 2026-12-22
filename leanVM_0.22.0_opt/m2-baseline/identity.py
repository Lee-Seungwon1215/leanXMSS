"""Bind every launch to this release and to the immutable copy of its executable."""
import hashlib
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REVISION = "9d84a9bf3f07f812c6ad7b7126787defa8db61f4"
TAG = "bindings-v0.22.0"
KEY_MODE = "pruned 0..=1023"

def check_checkout():
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()
    if (Path(git("rev-parse", "--show-toplevel")).resolve() != ROOT or
        git("rev-parse", "HEAD") != REVISION or git("rev-parse", TAG + "^{commit}") != REVISION or
        ROOT.name != "leanVM_0.22.0"):
        raise RuntimeError(f"checkout mismatch at {ROOT}; expected {TAG} {REVISION}")
    return REVISION

def check_binary(binary):
    check_checkout()
    binary = Path(binary).resolve(strict=True)
    if ROOT / "target" not in binary.parents:
        raise RuntimeError(f"binary outside release tree: {binary}")
    digest = hashlib.sha256(binary.read_bytes()).hexdigest()
    if binary.parent.name != digest:
        raise RuntimeError(f"binary digest mismatch: {binary}")
    return digest
