"""Seal the fixture and executable identities before recording or resuming a run."""
import fcntl, hashlib, json, os, subprocess, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
BASE = REPO.parent
HEAD = "9d84a9bf3f07f812c6ad7b7126787defa8db61f4"
HIST = BASE/"leanxmss-metal-profile-0.22.0-20261212-1032"
PROFILE = BASE/"cpu-profile-20261209/inputs/0.22.0.json"
NS = (1,8,16,32,64,128,256,512,1024,2048)

def sha(data):
    return hashlib.sha256(data).hexdigest()

def read(path):
    return json.loads(path.read_text())

def run(out, mode):
    out.mkdir(parents=True, exist_ok=True)
    lock = (out/"run.lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX|fcntl.LOCK_NB)
    old = read(BASE/"metal-least-trial-20261211-172506/build-settings.json")
    build_env = dict(old["env"], CARGO_TARGET_DIR=str(out/"build"))
    env = dict(os.environ, **build_env)
    env["PATH"] = build_env["CARGO_HOME"]+"/bin:"+env["PATH"]
    def call(*args):
        return subprocess.check_output(args, cwd=REPO, env=env, text=True).strip()
    profile = read(PROFILE)
    assert HEAD == old["head"] == profile["head"] == call("git","rev-parse","HEAD") == call("git","rev-parse","bindings-v0.22.0^{commit}")
    assert old["rustc"] == call("rustc","-Vv")
    assert call("sysctl","-n","machdep.cpu.brand_string")=="Apple M2" and call("uname","-m")=="arm64"
    cooked = bytearray()
    singles = read(HIST/"input-manifest.json")
    expected = []
    for j in range(11):
        r = singles[str(j)]
        sig = (HIST/"inputs"/f"input-{j}.sig").read_bytes()
        assert len(sig) == 1556 and sha(sig) == r["signature_sha256"] and int.from_bytes(sig[:4],"little")==j
        if j: assert profile["cases"]["sign-n1-w1"]["signatures"][j-1]==r["signature_keccak"]
        cooked.extend(bytes.fromhex(r["public_key"]+r["message"])+sig)
        expected.append(r["signature_keccak"])
    cache=REPO/"m2-baseline/cache"/HEAD/"v1"
    msg=bytes(5*i+1 for i in range(32))
    for i in range(max(NS)):
        b=(cache/f"vote-{i}.bin").read_bytes()
        assert len(b)==1588 and b[32:36]==bytes(4)
        cooked.extend(b[:32]+msg+b[32:])
    for n in [n for n in NS if n>=128]:
        expected.append(profile["cases"][f"direct-n{n}-w1"]["input"])
    sources={}
    for base in (REPO/"crates/lean_xmss", REPO/"crates/metal-runtime",REPO/"crates/keccak256",HERE):
        for file in [base/"Cargo.toml",*(base/"src").rglob("*")]:
            if file.is_file(): sources[str(file.relative_to(REPO))]=sha(file.read_bytes())
    for f in [HERE/"Cargo.lock", REPO/"scripts/tier-rustc", *list((REPO/"crates/lean_xmss/tests/lean_xmss").glob("*.hex"))]:
        sources[str(f.relative_to(REPO))]=sha(f.read_bytes())
    binary=out/"build/release/m2-chain-measure"
    cmd=["cargo","build","--locked","--offline","--release","-j4","--manifest-path",str(HERE/"Cargo.toml")]
    mp=out/"manifest.json"
    if not mp.exists():
        if mode!="prepare": raise SystemExit("run prepare first")
        with (out/"prepare-build.log").open("w") as stream:
            subprocess.run(cmd,env=env,cwd=REPO,stdout=stream,stderr=subprocess.STDOUT,check=True)
        (out/"inputs.bin").write_bytes(cooked)
        (out/"expected.txt").write_text("\n".join(expected)+"\n")
    assert sha(cooked)==sha((out/"inputs.bin").read_bytes()) and (out/"expected.txt").read_text().splitlines()==expected
    manifest=dict(head=HEAD,device="Apple M2",platform=call("sw_vers"),rustc=old["rustc"],env=build_env,build=cmd,
        binary=str(binary),binary_sha256=sha(binary.read_bytes()),source_sha256=sources,input_sha256=sha(cooked),
        expected_keccak=expected,cache=str(cache),prior_cpu=str(PROFILE),single_inputs=str(HIST),
        cpu_workers=1,key="pruned 0..=1023",n=list(NS),repetitions=10,warmup=1,
        schedule="flat, pair, compact, sorted times 32/64/128/256/512 capped by Metal, CPU reference",
        clocks="Independent calls. verify_ns includes encoding, recovery, leaf hash and path check. chain_ns starts after digit extraction. GPU nanoseconds use command-buffer timestamps. Times overlap conceptually, do not add.",
        validation="Same key, message and signature digests as historical runs. Check ordered ends and direct verification separately. Counter rows for two independent submissions, never added to a single verification cost.")
    if mp.exists():
        assert read(mp)==manifest, "Changed settings or binary. Choose a fresh results directory."
    else:
        mp.write_text(json.dumps(manifest,indent=2,ensure_ascii=False)+"\n")
    print(mode,binary,manifest["binary_sha256"],flush=True)
    if mode=="bench":
        if (out/"checkpoints").exists():
            import csv
            for path in (out/"checkpoints").glob("*.csv"):
                with path.open() as f:
                    records=list(csv.DictReader(f))
                assert [int(r["trial"]) for r in records]==list(range(1,11)),path
                for r in records:
                    assert path.name=="n{n}-{variant}-{group}.csv".format(**r)
                    assert r["ends_equal"]=="true" and r["accepted"]==r["n"]
                    assert int(r["verify_ns"])>0 and int(r["chain_ns"])>0
        with (out/"progress.log").open("a") as f:
            subprocess.run([str(binary),str(out)],env=env,cwd=REPO,stdout=f,stderr=subprocess.STDOUT,check=True)
if __name__=="__main__":
    assert len(sys.argv)==3 and sys.argv[1] in ("prepare","bench")
    run(Path(sys.argv[2]).resolve(),sys.argv[1])
