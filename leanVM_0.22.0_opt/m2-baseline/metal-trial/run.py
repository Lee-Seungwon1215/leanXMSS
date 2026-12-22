"""Single-process-at-a-time Apple M2 comparison. A completed configuration is an atomic checkpoint."""
import argparse
import csv
import fcntl
import hashlib
import json
import os
from pathlib import Path
import random
import statistics
import subprocess
import sys
import time
from datetime import datetime
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
HIST = REPO.parent / "metal-wots-20261210-152324/measured"
CPU = REPO.parent / "leanxmss-sign-inclusive-0.22.0-20261210-141204"
HEAD = "9d84a9bf3f07f812c6ad7b7126787defa8db61f4"
SEED = 20261211
GROUPS = (1, 2, 4, 8, 16, 32, 64, 128)
METRICS = ("id","key_ns","cpu_c","returned_c","hashes","rounds","group_rounds","submissions","gpu_ns",
           "least_ns","sign_ns","wots_ns","wots_gpu_ns","signature_keccak")

def now():
    return datetime.now(ZoneInfo("Asia/Seoul")).isoformat(timespec="seconds")

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",",":")).encode()).hexdigest()

def atomic(path, data):
    tmp = path.with_suffix(path.suffix + ".part")
    with tmp.open("w") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)

def write_json(path, data):
    atomic(path,json.dumps(data,indent=2,ensure_ascii=False)+"\n")

def read_json(path):
    return json.loads(path.read_text())

def csv_file(path,rows):
    with path.with_suffix(".csv.part").open("w",newline="") as f:
        writer = csv.DictWriter(f,fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    path.with_suffix(".csv.part").replace(path)

def capture(cmd):
    p=subprocess.run([str(x) for x in cmd],capture_output=True,text=True)
    if p.returncode:
        raise RuntimeError(f"{cmd} exited {p.returncode}\n{p.stdout}\n{p.stderr}")
    return p.stdout

def sources():
    paths = [REPO/"crates/lean_xmss/Cargo.toml", REPO/"crates/metal-runtime/Cargo.toml",
             REPO/"crates/metal-runtime/src/lib.rs", REPO/"scripts/tier-rustc",
             HERE/"Cargo.toml", HERE/"Cargo.lock", HERE/"src/main.rs", HERE/"build.py", HERE/"run.py"]
    for part in ("lean_xmss","keccak256"):
        paths.extend(p for p in (REPO/"crates"/part/"src").rglob("*") if p.is_file())
    return {str(p.relative_to(REPO)):sha(p) for p in paths}

def run_bench(binary, inp, cfg, target, ids):
    v,w,t,g,b = cfg
    output = capture([binary,"bench",inp,*cfg,target,",".join(map(str,ids))])
    rows, pipes, setup = [], [], None
    for line in output.splitlines():
        tag,*values = line.split("\t")
        if tag == "WPIPE":
            name,width,limit,ns = values
            pipes.append(dict(name=name,width=int(width),limit=int(limit),setup_ns=int(ns)))
        elif tag == "SETUP":
            setup = int(values[0])
        elif tag == "ROW":
            assert len(values)==len(METRICS)
            r={k:(s if k=="signature_keccak" else int(s)) for k,s in zip(METRICS,values)}
            assert r["cpu_c"]==r["returned_c"] and r["hashes"]>=r["cpu_c"]+1
            assert 0 < r["least_ns"] <= r["sign_ns"] and r["gpu_ns"]<=r["least_ns"]
            n=r["submissions"]
            assert (n>0)==(t>0) and (r["wots_ns"]>0)==(v>0)
            r.update(wots_dispatches=v,wots_group=w,least_t=t,least_g=g,b=b,
                     gpu_c=r["returned_c"] if t else "",cpu_batches=0 if t else r["hashes"]//64,
                     search_dispatches=n,search_waits=n,total_dispatches=n+v,
                     total_submissions=n+int(v>0),total_waits=n+int(v>0),signature_bytes=1556,
                     byte_identical=True,cpu_verified=True)
            rows.append(r)
        else:
            raise ValueError(line)
    assert setup is not None and [r["id"] for r in rows]==ids
    return dict(setup_ns=setup,pipelines=pipes,rows=rows)

def prepare(out, binary, base):
    inp=out/"inputs"
    inp.mkdir(exist_ok=True)
    oraclelog=out/"oracle.tsv"
    if not oraclelog.exists():
        atomic(oraclelog,capture([binary,"oracle",inp,HIST/"cpu-signatures.bin"]))
    oracle={}
    included={}
    old=(HIST/"cpu-signatures.bin").read_bytes()
    for line in oraclelog.read_text().splitlines():
        _,i,role,c,randomizer,msg,pk,sig,seed=line.split("\t")
        i,c=int(i),int(c)
        if role=="screened": continue
        data=(inp/f"input-{i}.sig").read_bytes()
        assert len(data)==1556 and (i>10 or old[i*1556:(i+1)*1556]==data)
        atomic(inp/f"input-{i}.c",str(c)+"\n")
        oracle[i]=dict(id=i,role=role,c=c,base_hex=randomizer,message=msg,public_key=pk,
                       signature_keccak=sig,signature_sha256=hashlib.sha256(data).hexdigest(),seed=seed)
        included[i]=role
    assert [i for i,r in included.items() if r=="primary"]==list(range(1,11))
    assert [i for i,r in included.items() if r=="pilot"]==list(range(11,17))
    en=out/"edges.tsv"
    if not en.exists(): atomic(en,capture([binary,"edges"]))
    lines=en.read_text().splitlines()
    tag,device,width,maximum=lines[0].split("\t")
    assert tag=="PIPELINE" and device=="Apple M2" and all(any(key in s for s in lines) for key in
            ("multiple-groups-and-128bit-wrap","next-window-first","last-and-empty-tail"))
    gates=[]
    for v in (0,1,2,4):
        cfg=(v,32 if v else 0,32 if v else 0,128 if v else 0,"8" if v else "cpu")
        gates.append(run_bench(binary,inp,cfg,0,[0]))
    write_json(out/"preflight.json",gates)
    wots=[(0,0)]
    unsupported=[]
    for v,gate in zip((1,2,4),gates[1:]):
        for wg in (32,64,128):
            bad=[p for p in gate["pipelines"] if p["limit"]<(32 if p["name"]=="wots_finish" else wg)]
            if bad: unsupported.append(dict(wots_dispatches=v,wots_group=wg,reason=bad))
            else: wots.append((v,wg))
    searches=[(0,0,"cpu")]
    for t in (32,64,128,256):
        for g in GROUPS:
            for b in ("1","8","32","adaptive"):
                if t<=int(maximum): searches.append((t,g,b))
                else: unsupported.append(dict(t=t,g=g,b=b,reason=f"pipeline limit {maximum}"))
    return dict(base=base,inputs=oracle,device=device,width=int(width),maximum=int(maximum),wots=wots,
                searches=searches,unsupported=unsupported,preflight_at=now())

def calibrate(out,binary,prep):
    targets=[250000,500000,1000000,2000000]
    configs=[(32,8),(64,64),(256,128)]
    configs=[(t,g) for t,g in configs if t<=prep["maximum"]]
    jobs=[(cycle,t,g,target) for cycle in range(2) for t,g in configs for target in targets]
    random.Random(SEED+1).shuffle(jobs)
    pilot=[]
    for cycle,t,g,target in jobs:
        ids=list(range(11,17))
        if cycle: ids.reverse()
        data=run_bench(binary,out/"inputs",(2,32,t,g,"adaptive"),target,[11]+ids)
        for r in data["rows"][1:]:
            r.update(cycle=cycle,target_ns=target)
            pilot.append(r)
    csv_file(out/"pilot.csv",pilot)
    # Per input and placement compare against the best median across two pilot passes.
    scores={n:[] for n in targets}
    for t,g in configs:
        for i in range(11,17):
            timings={n:statistics.median(r["least_ns"] for r in pilot if
                    (r["least_t"],r["least_g"],r["id"],r["target_ns"])==(t,g,i,n)) for n in targets}
            best=min(timings.values())
            for n in targets: scores[n].append(timings[n]/best)
    med={n:statistics.median(s) for n,s in scores.items()}
    selected=min(targets,key=lambda n:(med[n],n))
    doc=dict(target_ns=selected,candidate_ns=targets,median_relative=med,pilot_ids=list(range(11,17)),
             placements=configs,cycles=2,rule="floor(clamp(B * clamp(target_ns / max(previous_gpu_ns, 1000), 0.25, 4), 1, 1048576)); reset to 1 per sign",
             selection="minimum median slowdown relative to best target per pilot input and placement; tie -> smaller target")
    write_json(out/"calibration.json",doc)
    return doc

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",type=Path)
    args=parser.parse_args()
    out=args.output.resolve()
    out.mkdir(exist_ok=True,parents=True)
    lock=(out/"run.lock").open("a")
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    binary=out/"build/release/m2-trial-measure"
    base=dict(head=capture(["git","-C",REPO,"rev-parse","HEAD"]).strip(),binary_sha256=sha(binary),
              build_settings=read_json(out/"build-settings.json"),source_sha256=sources(),
              historical_cpu_sha256=sha(CPU/"wots-public-leaves-raw.csv"),historical_raw_sha256=sha(HIST/"gpu-raw.csv"),
              historical_signatures_sha256=sha(HIST/"cpu-signatures.bin"))
    h=read_json(HIST/"manifest.json")
    assert base["head"]==HEAD and base["historical_cpu_sha256"]==h["cpu_raw_sha256"]
    assert base["historical_signatures_sha256"]==h["oracle_signatures_sha256"]
    manifest=out/"manifest.json"
    if manifest.exists():
        m=read_json(manifest)
        assert m["base"]==base, "build, sources or historical inputs changed; resume refused"
        for i,v in m["inputs"].items():
            assert sha(out/"inputs"/f"input-{i}.sig")==v["signature_sha256"]
            assert int((out/"inputs"/f"input-{i}.c").read_text())==v["c"]
        assert sha(out/"pilot.csv")==m["pilot_sha256"] and sha(out/"calibration.json")==m["calibration_sha256"]
    else:
        m=prepare(out,binary,base)
        m["calibration"]=calibrate(out,binary,m)
        m.update(pilot_sha256=sha(out/"pilot.csv"),calibration_sha256=sha(out/"calibration.json"),
                 experiment_seed=SEED, workers=1,key_mode="pruned 0..=1023",warmup=[0],primary_ids=list(range(1,11)),
                 key_preparation="fresh Key::pruned before every warmup and valid sample",api="lean_xmss::sign",
                 counters="no per-candidate atomics; exact valid lanes through each group's first matching round, including partial final groups",
                 reference_commit="631521ad64fef5f8bff9173a2f22c6e9731f73d6")
        m["fingerprint"]=digest(m)
        write_json(manifest,m)
        m=read_json(manifest)
    target=m["calibration"]["target_ns"]
    cfgs=[(*w,*s) for w in m["wots"] for s in m["searches"]]
    random.Random(SEED).shuffle(cfgs)
    checks=out/"checkpoints"; checks.mkdir(exist_ok=True)
    ids=[0]+m["primary_ids"]+[int(i) for i,x in m["inputs"].items() if x["role"]=="extra"]
    def emit(msg):
        line=f"{now()} {msg}"
        with (out/"progress.log").open("a") as f: print(line,file=f,flush=True)
        print(line,flush=True)
    emit(f"start/resume configs={len(cfgs)} effective_target_ns={target} primary={len(m['primary_ids'])}")
    durations=[]
    done=0
    for cfg in cfgs:
        dest=checks/("-".join(map(str,cfg))+".json")
        if dest.exists():
            d=read_json(dest)
            assert d["fingerprint"]==m["fingerprint"] and tuple(d["config"])==cfg
            assert [r["id"] for r in d["rows"]]==ids
            durations.append(d["wall_s"]);done+=1
            continue
        started=time.monotonic()
        try:
            data=run_bench(binary,out/"inputs",cfg,target,ids)
            for r in data["rows"]:
                ref=m["inputs"][str(r["id"])]
                assert (r["cpu_c"],r["signature_keccak"])==(ref["c"],ref["signature_keccak"])
                r["population"]=ref["role"]
            wall=time.monotonic()-started
            data.update(config=cfg,fingerprint=m["fingerprint"],wall_s=wall,completed=now(),sequence=done+1)
            write_json(dest,data)
        except Exception as err:
            emit(f"error cfg={cfg} {err}")
            raise
        done+=1;durations.append(wall)
        if done==1 or done%10==0 or done==len(cfgs):
            eta=round(statistics.mean(durations)*(len(cfgs)-done))
            emit(f"done={done}/{len(cfgs)} primary={done*10} last_s={wall:.3f} remaining_est_s={eta}")
    emit(f"complete configs={done} primary={done*10}")

if __name__=="__main__":
    main()
