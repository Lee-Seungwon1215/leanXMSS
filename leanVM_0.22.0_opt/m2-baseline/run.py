#!/usr/bin/env python3
import argparse
import csv
from datetime import datetime
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import statistics
import subprocess
import sys
import tarfile
from identity import check_checkout, check_binary, KEY_MODE, TAG

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / "m2-baseline"
RESULTS = HERE / "results"
OPS = ("sign", "verify-one", "direct", "prove", "proof-verify", "aggregator")
SINGLE = {"sign", "verify-one"}
SERIAL = SINGLE | {"proof-verify"}
NS = [128, 256, 512, 1024, 2048]
FLAGS = {"full": "", "smoke": "", "profile": "m2-stages", "prepare": ""}
BASE_FIELDS = "folder revision patch_id build_features implementation request_mode actual_mode split scope kernel operation n workers key_mode".split()
RAW = BASE_FIELDS + "trial host_ns gpu_ns direct_ns prove_ns votes_per_s proofs_per_s proof_bytes vm_steps vm_memory_cells committed_words peak_rss_bytes process_peak_rss_bytes swap_before_bytes swap_after_bytes input_keccak proof_keccak claims_keccak signature_keccak arrived_by_collect verified_by_collect included_by_send ready_ns wire_bytes on_time".split()
SUMMARY = BASE_FIELDS + "completed target p50_ms p95_ms votes_per_s_at_p50 proofs_per_s_at_p50 max_rss_bytes proof_bytes vm_steps on_time_rate mean_included_by_send".split()
PROFILE = BASE_FIELDS + "trial kind name parent aggregation count value unit denominator denominator_unit percentage tool criterion trace command".split()


def cmd(*args, **kwargs):
    return subprocess.check_output(args, cwd=ROOT, **kwargs)

def output(*args):
    return cmd(*args, text=True, stderr=subprocess.STDOUT).strip()

def optional(*args):
    try:
        return output(*args)
    except (OSError, subprocess.CalledProcessError) as e:
        return getattr(e, "output", "") or str(e)

def stamp():
    return datetime.now().astimezone().isoformat()

def atomic(path, data):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(data)
    tmp.replace(path)

def save(path, obj):
    atomic(path, json.dumps(obj, indent=2, ensure_ascii=False) + "\n")

def table(path, fields, data):
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(data)
    tmp.replace(path)

def sha(data):
    return hashlib.sha256(data).hexdigest()

def fingerprint():
    patch = cmd("git","diff","HEAD","--binary","--no-ext-diff")
    files = sorted(os.fsdecode(p) for p in cmd("git","ls-files","--others","--exclude-standard","-z").split(b"\0") if p)
    h = hashlib.sha256(patch)
    for name in files:
        p = ROOT / name
        if p.is_file() or p.is_symlink():
            h.update(b"\0" + os.fsencode(name) + b"\0")
            h.update(hashlib.sha256(os.fsencode(os.readlink(p)) if p.is_symlink() else p.read_bytes()).digest())
    return h.hexdigest(), patch, files

def swap():
    raw = optional("/usr/sbin/sysctl","vm.swapusage")
    match = re.search(r"used\s*=\s*([\d.]+)([KMGT]?)",raw)
    if not match:
        raise RuntimeError("cannot read vm.swapusage: " + raw)
    return int(float(match[1]) * 1024 ** (" KMGT".index(match[2]) if match[2] else 0))

def paths_list(words, fn):
    values = [fn(x) for word in words for x in word.split(",")]
    return list(dict.fromkeys(values))

def arguments():
    parser = argparse.ArgumentParser(description="M2 release measurements in the current clone")
    parser.add_argument("action", choices=FLAGS)
    parser.add_argument("--mode", choices=["cpu","all","metal","hybrid"],default=None)
    parser.add_argument("--n",nargs="+")
    parser.add_argument("--workers",nargs="+",default=["1","4","8"])
    parser.add_argument("--operations","--ops",nargs="+")
    parser.add_argument("--repeat",type=int)
    parser.add_argument("--collect-ms",type=int,default=1000)
    parser.add_argument("--send-ms",type=int,default=4000)
    parser.add_argument("--profile-part",choices=["both","stages","instruments"],default="both")
    a = parser.parse_args()
    a.mode = a.mode or "cpu"
    a.n = paths_list(a.n,int) if a.n else ([2] if a.action=="smoke" else NS)
    a.workers = paths_list(a.workers,int)
    a.ops = paths_list(a.operations,str) if a.operations else list(OPS)
    a.repeat = a.repeat if a.repeat is not None else (2 if a.action=="smoke" else 100)
    if min(a.n+a.workers+[a.repeat,a.collect_ms])<1 or a.send_ms<=a.collect_ms or set(a.ops)-set(OPS):
        parser.error("check N, workers, repetitions, deadlines and operation names")
    if a.mode!="cpu":
        parser.exit(2,"The Metal implementation awaits the CPU profiles. Use --mode cpu to run the CPU measurements.\n")
    return a

def cases(a):
    for op in a.ops:
        for n in ([1] if op in SINGLE else a.n):
            for w in ([1] if op in SERIAL else a.workers):
                yield op,n,w

def build(env, feature, run):
    check_checkout()
    args = ["cargo","build","--locked","--offline","--release","-j","4","-p","leanvm-bench","--bin","m2-measure"]
    if feature:
        args += ["--features",feature]
    with (run/"build.log").open("a") as log:
        print(stamp(), shlex.join(args),file=log,flush=True)
        subprocess.run(args,cwd=ROOT,env=env,stdout=log,stderr=subprocess.STDOUT,check=True)
    built = Path(env["CARGO_TARGET_DIR"])/"release"/"m2-measure"
    digest = sha(built.read_bytes())
    label = feature or "baseline"
    immutable = ROOT/"target"/"m2-binaries"/label/digest/built.name
    immutable.parent.mkdir(parents=True, exist_ok=True)
    if not immutable.exists():
        shutil.copy2(built, immutable)
    symbols = built.with_suffix(".dSYM")
    target_symbols = immutable.with_suffix(".dSYM")
    if symbols.is_dir() and not target_symbols.exists():
        shutil.copytree(symbols, target_symbols)
    check_binary(immutable)
    save(run/(label+"-binary.json"), dict(path=str(immutable),sha256=digest,revision=check_checkout(),
         tag=TAG,features=label,dSYM=str(target_symbols),build_command=shlex.join(args)))
    return immutable

def summarize(run, a, common):
    raw, stats, profiles = [],[],[]
    for op,n,w in cases(a):
        conf = dict(common,operation=op,n=n,workers=w)
        folder = run/f"{op}-n{n}-w{w}"
        samples = []
        for record in sorted(folder.glob("trial-*.json")):
            v=json.loads(record.read_text())
            meta_path = folder/(v["attempt"]+".json")
            meta = json.loads(meta_path.read_text()) if meta_path.exists() else {}
            sample=dict(conf, **v["raw"], swap_before_bytes=meta.get("swap_before"), swap_after_bytes=meta.get("swap_after"), process_peak_rss_bytes=meta.get("process_peak_rss"))
            raw.append(sample)
            samples.append(sample)
            profiles.extend(dict(conf,**p) for p in v["stages"])
        if (folder/"functions.json").exists():
            profiles.extend(dict(conf,**p) for p in json.loads((folder/"functions.json").read_text()))
        if samples:
            times=sorted(s["host_ns"] for s in samples)
            mid=statistics.median(times)
            verified=[s for s in samples if "on_time" in s]
            stats.append(dict(conf,completed=len(times),target=a.repeat,p50_ms=mid/1e6,p95_ms=times[math.ceil(0.95*len(times))-1]/1e6,
                votes_per_s_at_p50=n*1e9/mid, proofs_per_s_at_p50=1e9/mid if op=="proof-verify" else "",
                max_rss_bytes=max((s["process_peak_rss_bytes"] or s["peak_rss_bytes"]) for s in samples),proof_bytes=samples[0]["proof_bytes"],
                vm_steps=samples[0]["vm_steps"],on_time_rate=statistics.mean(s["on_time"] for s in verified) if verified else "",
                mean_included_by_send=statistics.mean(s["included_by_send"] for s in verified) if verified else ""))
    table(run/"raw.csv",RAW,raw)
    table(run/"summary.csv",SUMMARY,stats)
    if a.action=="profile": table(run/"profile.csv",PROFILE,profiles)

def phase(binary, a, conf, folder, cache):
    done=sorted(folder.glob("trial-*.json"))
    if len(done)==a.repeat: return
    first=len(done)+1
    if done and int(done[-1].stem.split("-")[1])!=len(done): raise RuntimeError("incomplete journal sequence")
    attempt="attempt-"+datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    args=[str(binary),"--op",conf["operation"],"--n",str(conf["n"]),"--workers",str(conf["workers"]),"--repeat",str(a.repeat),"--first",str(first),"--cache",str(cache),"--collect-ms",str(a.collect_ms),"--send-ms",str(a.send_ms)]
    if a.action=="profile": args+=["--stages"]
    logname=folder/(attempt+".log")
    check_binary(binary)
    before=swap()
    meta=dict(start=stamp(),command=shlex.join(args),swap_before=before)
    save(folder/(attempt+".json"),meta)
    tags,one,stages={}, {}, []
    peak=0
    with logname.open("w",buffering=1) as log, subprocess.Popen(args,cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True) as p:
        for line in p.stdout:
            log.write(line)
            f=line.rstrip("\n").split("\t")
            if f[0]=="INPUT": tags["input_keccak"]=f[1]
            elif f[0]=="PROOF": tags.update(proof_keccak=f[1],claims_keccak=f[2])
            elif f[0]=="SIGNATURE": one["signature_keccak"]=f[2]
            elif f[0]=="AGGREGATOR": one.update(direct_ns=int(f[2]),prove_ns=int(f[3]))
            elif f[0]=="DEADLINE":
                arrived,verified,included,ready,size=map(int,f[2:])
                one.update(arrived_by_collect=arrived,verified_by_collect=verified,included_by_send=included,ready_ns=ready,wire_bytes=size,on_time=int(included>0))
            elif f[0]=="STAGE":
                i,path,ns,total,how,count=f[1:]
                stages.append(dict(trial=i,kind="stage",name=path.split(" / ")[-1],parent=path.rpartition(" / ")[0],aggregation=how,count=count,
                    value=ns,unit="ns",denominator=total,denominator_unit="operation elapsed ns",percentage=100*int(ns)/int(total),tool="tracing spans + Instant",criterion="wall clock",command=shlex.join(args)))
            elif f[0]=="RAW":
                i,elapsed,size,vm,cells,words,rss=map(int,f[1:])
                if not first<=i<=a.repeat: raise RuntimeError("bad trial index")
                one.update(tags,trial=i,host_ns=elapsed,votes_per_s=conf["n"]*1e9/elapsed,proof_bytes=size,vm_steps=vm,vm_memory_cells=cells,
                    committed_words=words,peak_rss_bytes=rss,proofs_per_s=1e9/elapsed if conf["operation"]=="proof-verify" else "")
                peak=max(peak,rss)
                save(folder/f"trial-{i:07d}.json",dict(attempt=attempt,raw=one,stages=stages))
                one,stages={},[]
        _, wait_status, usage = os.wait4(p.pid, 0)
        status = p.returncode = os.waitstatus_to_exitcode(wait_status)
        peak = max(peak, usage.ru_maxrss)
    meta.update(end=stamp(),exit_status=status,swap_after=swap(),process_peak_rss=peak or None)
    save(folder/(attempt+".json"),meta)
    if status or len(list(folder.glob("trial-*.json")))!=a.repeat:
        raise RuntimeError(f"bench exited {status}, see {logname}")

def main():
    os.chdir(ROOT)
    a=arguments()
    rev=check_checkout()
    RESULTS.mkdir(exist_ok=True)
    lock=(RESULTS/".running").open("a")
    fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
    if platform.machine()!="arm64" or platform.system()!="Darwin": raise RuntimeError("requires native arm64 macOS")
    xcode=output("xcodebuild","-version")
    sdk=output("xcrun","--sdk","macosx","--show-sdk-build-version")
    build_id=sha((xcode+"\n"+sdk).encode())[:12]
    env=dict(os.environ,CARGO_TARGET_DIR=str(ROOT/"target"/"m2-native"),RUSTC_WRAPPER=str(ROOT/"scripts/tier-rustc"),RUSTFLAGS="-C target-cpu=native",CARGO_PROFILE_RELEASE_DEBUG="1",CARGO_PROFILE_RELEASE_SPLIT_DEBUGINFO="packed")
    rev=check_checkout()
    patch_id,patch,files=fingerprint()
    rust=output("rustc","-vV")
    chip=output("/usr/sbin/sysctl","-n","machdep.cpu.brand_string")
    if chip!="Apple M2": raise RuntimeError("expected Apple M2, got "+chip)
    config=dict(action=a.action, mode=a.mode, n=a.n, workers=a.workers, repeat=a.repeat, operations=a.ops,collect_ms=a.collect_ms,send_ms=a.send_ms,
        revision=rev,patch_id=patch_id,rustc=rust,chip=chip,os=output("sw_vers","-buildVersion"),xcode=xcode,sdk=sdk,flags=env["RUSTFLAGS"],log_inv_rate=2,prover="experimental",key_mode=KEY_MODE)
    run=RESULTS/(a.action+"-"+sha(json.dumps(config,sort_keys=True).encode())[:14])
    run.mkdir(exist_ok=True)
    print(run,flush=True)
    save(run/"config.json",config)
    common=dict(folder=ROOT.name,revision=rev,patch_id=patch_id,build_features="experimental cpu_tiers native release debug=1"+(" m2-stages" if a.action=="profile" else ""),
        implementation="original CPU",request_mode=a.mode,actual_mode="cpu",split="",scope="full",kernel="",key_mode=KEY_MODE)
    status=output("git","status","--short")
    meta=dict(branch=output("git","branch","--show-current"),describe=output("git","describe","--tags","--always"),git_status_short=status,
        arch=platform.machine(),memory_bytes=output("sysctl","-n","hw.memsize"),hw_cpus=output("sysctl","-n","hw.ncpu"),macos=output("sw_vers"),
        developer_dir=env.get("DEVELOPER_DIR") or output("xcode-select","-p"),xcode=xcode,sdk=sdk,native_cfg=output("rustc","-C","target-cpu=native","--print","cfg"),
        invocation=shlex.join(["./m2-baseline/run.sh",*sys.argv[1:]]),updated=stamp(),build_env={k:env.get(k) for k in ("CARGO_TARGET_DIR","RUSTC_WRAPPER","RUSTFLAGS","CARGO_PROFILE_RELEASE_DEBUG","CARGO_PROFILE_RELEASE_SPLIT_DEBUGINFO","LEANVM_TIER")})
    save(run/"environment.json",meta)
    (run/"tracked.patch").write_bytes(patch)
    if not (run/"driver-sources.tar.gz").exists():
        with tarfile.open(run/"driver-sources.tar.gz","w:gz") as ar:
            for name in files:
                ar.add(ROOT/name,arcname=name)
    shutil.copyfile(HERE/"input.json",run/"input.json")
    cache=HERE/"cache"/rev/"v1"
    cache.mkdir(parents=True,exist_ok=True)
    problems=[]
    if a.action in ("full", "profile", "prepare"):
        gate = json.loads((ROOT.parent/"cpu-results"/"smoke-ok.json").read_text())
        if gate.get("verified_releases") != {"0.19.2": 2404, "0.22.0": 1556}:
            raise RuntimeError("missing two-release smoke proof")
    if a.action == "prepare":
        binary = build(env, "", run)
        check_binary(binary)
        args = [str(binary), "--op", "prepare", "--n", str(max(a.n)), "--workers", str(max(a.workers)),
                "--repeat", "1", "--cache", str(cache)]
        with (run/"prepare.log").open("a", buffering=1) as log:
            print(stamp(), shlex.join(args), file=log, flush=True)
            subprocess.run(args, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, check=True)
        save(run/"status.json", dict(status="complete", n=max(a.n), updated=stamp()))
        return
    if a.action!="profile" or a.profile_part!="instruments":
        binary=build(env,FLAGS[a.action],run)
        meta.update(binary_sha256=check_binary(binary), binary_path=str(binary))
        save(run/"environment.json",meta)
        try:
            for op,n,w in cases(a):
                folder=run/f"{op}-n{n}-w{w}"
                folder.mkdir(exist_ok=True)
                print(f"{op} N={n} workers={w}",flush=True)
                try:
                    phase(binary,a,dict(common,operation=op,n=n,workers=w),folder,cache)
                except RuntimeError as err:
                    if not str(err).startswith("bench exited ") or a.action == "smoke":
                        raise
                    problems.append(f"{op} N={n} w={w} {err}")
                    save(folder/"failure.json", dict(error=str(err), updated=stamp()))

                summarize(run,a,common)
        finally:
            summarize(run,a,common)
    if a.action=="profile" and a.profile_part!="stages":
        import instruments
        try:
            problems.extend(instruments.run(a,run,cases(a),cache,env,build))
        except (OSError, subprocess.CalledProcessError) as err:
            problems.append(f"Instruments initialization: {err}")
        summarize(run,a,common)
    save(run/"status.json",dict(updated=stamp(),status="partial" if problems else "complete",requested_part=a.profile_part if a.action=="profile" else a.mode,problems=problems))
    if problems: raise SystemExit("\n".join(problems))
if __name__=="__main__": main()
