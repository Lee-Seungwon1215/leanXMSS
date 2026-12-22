import json
import os
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
OUT = Path(sys.argv[1]).resolve()
OUT.mkdir(exist_ok=True, parents=True)
HIST = REPO.parent / "leanxmss-sign-inclusive-0.22.0-20261210-141204/manifest.json"
baseline = json.loads(HIST.read_text())
rev = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO, text=True).strip()
assert rev == baseline["head"] == "9d84a9bf3f07f812c6ad7b7126787defa8db61f4"
tools = REPO.parent.parent / ".m2-tools"
env = dict(os.environ, **baseline["build_env"])
env.update(PATH=str(tools/"cargo/bin") + ":" + env["PATH"], CARGO_HOME=str(tools/"cargo"),
           RUSTUP_HOME=str(tools/"rustup"), CARGO_TARGET_DIR=str(OUT/"build"))
profile = json.loads((REPO.parent/"cpu-profile-20261209/inputs/0.22.0.json").read_text())
env["DEVELOPER_DIR"] = json.loads((Path(profile["baseline_folder"])/"environment.json").read_text())["developer_dir"]
rustc = subprocess.check_output(["rustc", "-Vv"], text=True, env=env).strip()
assert rustc == baseline["rustc"]
cmd = ["cargo", "build", "--release", "--locked", "--offline", "-j", "4", "--manifest-path", str(HERE/"Cargo.toml")]
subprocess.run(cmd, check=True, env=env, cwd=REPO)
(OUT/"build-settings.json").write_text(json.dumps(dict(head=rev, rustc=rustc, command=cmd, env={k:env[k] for k in
    ["CARGO_TARGET_DIR", "CARGO_HOME", "RUSTUP_HOME", "RUSTFLAGS", "RUSTC_WRAPPER", "CARGO_PROFILE_RELEASE_DEBUG",
     "CARGO_PROFILE_RELEASE_SPLIT_DEBUGINFO","DEVELOPER_DIR"]}), indent=2)+"\n")
