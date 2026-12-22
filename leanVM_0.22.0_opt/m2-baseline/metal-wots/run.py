"""Reproduce the M2 WOTS signing comparison in a separate result directory."""
import argparse
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import shutil
import statistics
import subprocess
from datetime import datetime
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
CPU = REPO.parent / "leanxmss-sign-inclusive-0.22.0-20261210-141204"
CPU_RAW = CPU / "wots-public-leaves-raw.csv"
CPU_HASH = "fb2dc13b8a888d834ec6004797faa81a9f18b56d0853a94a75140d1181678451"
HEAD = "9d84a9bf3f07f812c6ad7b7126787defa8db61f4"
GROUPS = (32, 64, 128)
VARIANTS = (1, 2, 4)
median = statistics.median


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save_csv(path, rows):
    with path.open("x", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def capture(args, **kwargs):
    return subprocess.check_output(args, text=True, **kwargs).strip()


def historical():
    m = json.loads((CPU / "manifest.json").read_text())
    assert m["head"] == HEAD == capture(["git", "rev-parse", "HEAD"], cwd=REPO)
    assert sha(CPU_RAW) == CPU_HASH
    assert sha(CPU / "build/driver.rs") == m["driver_sha256"]
    assert sha(CPU / "build/driver/Cargo.lock") == m["cargo_lock_sha256"]
    with CPU_RAW.open() as f:
        rows = list(csv.DictReader(f))
    assert [int(r["trial"]) for r in rows] == list(range(1, 11)) == m["measured_trials"]
    for r in rows:
        assert (r["revision"], r["workers"], r["sign_calls"], r["wots_public_leaves_calls"]) == (HEAD, "1", "1", "1")
        assert r["trial"] == r["leaf"] and r["key_mode"] == "pruned 0..=1023"
        assert r["binary_sha256"] == m["binary_sha256"] and r["verified"] == "True"
    return m, rows


def build(out, env, name, metal):
    cmd = ["cargo", "build", "--locked", "--offline", "--release", "-j", "4", "--manifest-path", str(HERE / "Cargo.toml")]
    if metal:
        cmd.extend(["--features", "metal"])
    subprocess.run(cmd, cwd=REPO, env=env, check=True)
    binary = out / name
    shutil.copy2(out / "build/release/m2-wots-measure", binary)
    return binary


def signature(line, variant, group, ref, sequence):
    tag, trial, leaf, key_ns, start, end, host_ns, sign_ns, first, count, length, pk, digest, verified = line.split("\t")
    assert tag == "SIGN" and trial == leaf and int(trial) in range(11)
    assert (first, count, length, verified) == ("0", "1024", "1556", "true")
    if int(trial):
        r = ref[int(trial)-1]
        assert (pk, digest) == (r["public_key"], r["signature_keccak"])
    gpu_ns = round((float(end) - float(start)) * 1e9)
    assert 0 < gpu_ns <= int(host_ns) <= int(sign_ns)
    return dict(dispatches=variant, chain_group=group, final_group=group if variant == 1 else 32,
                trial=int(trial), warmup=int(trial)==0, sequence=sequence, leaf=int(leaf), subtree_first=int(first),
                subtree_count=int(count), keygen_ns=int(key_ns), gpu_start_seconds=start, gpu_end_seconds=end,
                gpu_ns=gpu_ns, wots_public_leaves_ns=int(host_ns), sign_ns=int(sign_ns), signature_bytes=int(length),
                verified=verified, public_key=pk, signature_keccak=digest)


def setup(lines, variant, group):
    tag, device, v, g, setup_ns, buffers_ns = lines[0].split("\t")
    assert (tag, device, int(v), int(g)) == ("SETUP", "Apple M2", variant, group)
    pipes = []
    for line in lines[1:]:
        tag, name, width, maximum, ns = line.split("\t")
        assert tag == "PIPELINE" and int(width) > 0
        used = 32 if name == "wots_finish" else group
        assert int(maximum) >= used
        pipes.append(dict(dispatches=variant, chain_group=group, kernel=name, used_threads=used,
                          execution_width=int(width), max_total_threads=int(maximum), pipeline_setup_ns=int(ns)))
    assert len(pipes) == variant
    return dict(dispatches=variant, chain_group=group, device=device, setup_ns=int(setup_ns),
                pipelines_ns=sum(p["pipeline_setup_ns"] for p in pipes), buffers_ns=int(buffers_ns)), pipes


def gate(binary, oracle, out, ref):
    checks = []
    for v in VARIANTS:
        for g in GROUPS:
            cmd = [str(binary), "check", str(oracle), str(v), str(g)]
            log = out / f"check-{v}-{g}.tsv"
            with log.open("x") as f:
                subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT, check=True)
            lines = log.read_text().splitlines()
            leaves = [line.split("\t")[1:] for line in lines if line.startswith("LEAVES\t")]
            assert leaves == [[str(a), str(b), "true"] for a,b in [(0,1),(19,5),(2**32-5,5),(0,1024)]]
            sigs = [signature(line, v, g, ref, -1) for line in lines if line.startswith("SIGN\t")]
            assert [r["trial"] for r in sigs] == list(range(11))
            checks.append(dict(dispatches=v,chain_group=g,leaf_cases=len(leaves),leaves_equal=sum(int(x[1]) for x in leaves),
                               signatures_equal=len(sigs),bytes_per_signature=1556,verified=len(sigs)))
            print(f"validated {v} dispatch(es), group {g}", flush=True)
    save_csv(out / "validation.csv", checks)


def measure(binary, oracle, out, ref):
    rows, setups, pipelines = [], [], []
    for g in GROUPS:
        children, logs = {}, {}
        def line(v):
            value = children[v].stdout.readline()
            if not value:
                raise RuntimeError(f"GPU driver stopped: {logs[v].name}")
            logs[v].write(value)
            logs[v].flush()
            return value.rstrip("\n")
        try:
            for v in VARIANTS:
                cmd = [str(binary), "paced", str(oracle), str(v), str(g)]
                logs[v] = (out / f"bench-{v}-{g}.tsv").open("x")
                children[v] = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                              stderr=subprocess.STDOUT, text=True, bufsize=1)
                header = []
                while True:
                    value = line(v)
                    if value == "READY":
                        break
                    header.append(value)
                s, p = setup(header, v, g)
                setups.append(s)
                pipelines.extend(p)
            for trial in range(11):
                # Rotate the active process for each input. Only one sign is in flight on this M2.
                rotate = (trial + GROUPS.index(g)) % len(VARIANTS)
                for v in VARIANTS[rotate:] + VARIANTS[:rotate]:
                    children[v].stdin.write(f"{trial}\n")
                    children[v].stdin.flush()
                    row = signature(line(v), v, g, ref, len(rows))
                    assert row["trial"] == trial
                    rows.append(row)
            for child in children.values():
                child.stdin.close()
                if child.wait() != 0:
                    raise RuntimeError("failed GPU benchmark")
        finally:
            for child in children.values():
                if child.poll() is None:
                    child.terminate()
                    child.wait()
            for f in logs.values():
                f.close()
        print(f"measured group {g}: 3 configurations x 10 valid trials", flush=True)
    save_csv(out / "gpu-raw.csv", rows)
    save_csv(out / "setup.csv", setups)
    save_csv(out / "pipelines.csv", pipelines)
    return [r for r in rows if not r["warmup"]]


def summarize(out, raw, ref):
    summaries, paired = [], []
    cpu_sign = median(int(r["sign_ns"]) for r in ref)
    metrics = ("gpu_ns", "wots_public_leaves_ns", "sign_ns")
    def summary(v, g, data):
        row = dict(backend="Metal" if v else "CPU",dispatches=v,chain_group=g,
                   final_group=(32 if v>1 else g) if v else "",valid=len(data))
        for m in metrics:
            a = sorted(int(r[m]) for r in data) if v or m != "gpu_ns" else []
            for stat, val in (("p50",median(a) if a else None),("p95",a[math.ceil(.95*len(a))-1] if a else None),
                              ("min",min(a) if a else None),("max",max(a) if a else None)):
                row[f"{m[:-3]}_{stat}_ms"] = val/1e6 if val is not None else ""
        row["sign_saved_ms"] = cpu_sign/1e6 - row["sign_p50_ms"]
        row["sign_speedup"] = cpu_sign/1e6 / row["sign_p50_ms"]
        return row
    summaries.append(summary(0, "", ref))
    for g in GROUPS:
        by_v = {v: sorted((r for r in raw if r["dispatches"] == v and r["chain_group"] == g),
                          key=lambda r:r["trial"]) for v in VARIANTS}
        for v, data in by_v.items():
            assert [r["trial"] for r in data] == list(range(1,11))
            summaries.append(summary(v,g,data))
        for a,b in ((1,2),(2,4)):
            for x,y in zip(by_v[a],by_v[b]):
                paired.append(dict(group=g,dispatches_a=a,dispatches_b=b,trial=x["trial"],
                                   **{m.replace("_ns","_a_minus_b_ms"):(x[m]-y[m])/1e6 for m in metrics}))
    save_csv(out / "summary.csv", summaries)
    save_csv(out / "paired.csv", paired)
    return summaries


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    out = parser.parse_args().output.resolve()
    out.mkdir(parents=True,exist_ok=True)
    if (out / "manifest.json").exists() or any(out.glob("bench-*.tsv")) or any(out.glob("check-*.tsv")):
        raise SystemExit("Use a fresh output directory for an independent measurement.")
    cpu_manifest, ref = historical()
    sw = json.loads((REPO.parent / "cpu-profile-20261209/inputs/0.22.0.json").read_text())
    setup_env = json.loads((Path(sw["baseline_folder"]) / "environment.json").read_text())
    tool = REPO.parent.parent / ".m2-tools"
    env = dict(os.environ, PATH=str(tool/"cargo/bin")+":"+os.environ["PATH"], CARGO_HOME=str(tool/"cargo"),
               RUSTUP_HOME=str(tool/"rustup"), DEVELOPER_DIR=setup_env["developer_dir"])
    for key,value in setup_env["build_env"].items():
        if value is None:
            env.pop(key,None)
        else:
            env[key]=value
    env["CARGO_TARGET_DIR"] = str(out/"build")
    compiler = capture(["rustc","-Vv"],env=env)
    assert compiler == cpu_manifest["rustc"]
    assert capture(["/usr/sbin/sysctl","-n","machdep.cpu.brand_string","hw.optional.arm.FEAT_SHA3"]).splitlines() == ["Apple M2","1"]
    baseline_sources = json.loads((REPO.parent/"leanxmss-profile-20261209/protected.json").read_text())
    for name in ["wots.rs","hash.rs","scheme.rs"]:
        path = REPO/"crates/lean_xmss/src"/name
        assert sha(path) == baseline_sources[str(path)]["sha256"]
    cpu_bin = build(out,env,"cpu-oracle",False)
    gpu_bin = build(out,env,"metal-wots",True)
    oracle = out / "cpu-signatures.bin"
    with (out/"oracle.tsv").open("x") as f:
        subprocess.run([str(cpu_bin),"oracle",str(oracle)],stdout=f,check=True)
    assert oracle.stat().st_size == 1556*11
    files = [HERE/"Cargo.toml",HERE/"Cargo.lock",HERE/"src/main.rs",HERE/"run.py",
             REPO/"crates/lean_xmss/Cargo.toml",REPO/"crates/lean_xmss/src/lib.rs",REPO/"crates/lean_xmss/src/tree.rs",
             REPO/"crates/lean_xmss/src/metal_wots.rs",REPO/"crates/lean_xmss/src/metal_wots/wots.metal",
             REPO/"crates/metal-runtime/Cargo.toml",REPO/"crates/metal-runtime/src/lib.rs"]
    manifest = dict(version="0.22.0",source_head=HEAD,started=datetime.now(ZoneInfo("Asia/Seoul")).isoformat(),
                    device="Apple M2",arch=platform.machine(),os=capture(["sw_vers","-productVersion"]),rustc=compiler,
                    build_env={k:env.get(k) for k in cpu_manifest["build_env"]},cpu_workers=1,
                    cpu_raw=str(CPU_RAW),cpu_raw_sha256=sha(CPU_RAW),cpu_manifest=str(CPU/"manifest.json"),
                    cpu_oracle_binary=str(cpu_bin),cpu_oracle_sha256=sha(cpu_bin),oracle_signatures_sha256=sha(oracle),
                    metal_binary=str(gpu_bin),metal_binary_sha256=sha(gpu_bin),source_sha256={str(f.relative_to(REPO)):sha(f) for f in files},
                    key_mode="pruned 0..=1023",input_driver=str(CPU/"build/driver.rs"),single_command_buffer=True,
                    final_group_split=32,warmup_trial=0,valid_trials=list(range(1,11)),validation_order=list(VARIANTS))
    gate(gpu_bin,oracle,out,ref)
    raw=measure(gpu_bin,oracle,out,ref)
    summaries=summarize(out,raw,ref)
    assert sha(CPU_RAW)==CPU_HASH
    manifest.update(finished=datetime.now(ZoneInfo("Asia/Seoul")).isoformat(),valid_gpu_trials=len(raw),
                    hashes={f.name:sha(f) for f in sorted(out.glob("*.csv"))})
    (out/"manifest.json").write_text(json.dumps(manifest,indent=2)+"\n")
    print(out)
    for r in summaries:
        print(r["backend"],r["dispatches"],r["chain_group"],round(r["sign_p50_ms"],3),flush=True)


if __name__ == "__main__":
    main()
