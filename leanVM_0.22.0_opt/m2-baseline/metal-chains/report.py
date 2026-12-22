"""Validate per-condition files before computing timing summaries and CPU comparisons."""
import csv, json, math, sys
from collections import defaultdict
from pathlib import Path
from statistics import median
from run import HEAD, REPO, PROFILE, read, sha

def rows(p):
    with p.open(encoding="utf-8-sig",newline="") as f:
        return list(csv.DictReader(f))

def write(p, items):
    tmp=p.with_suffix(".tmp")
    with tmp.open("w",newline="",encoding="utf-8-sig") as f:
        w=csv.DictWriter(f,fieldnames=list(items[0]))
        w.writeheader()
        w.writerows(items)
    tmp.replace(p)

def stats(ms):
    return dict(p50=median(ms),p95=sorted(ms)[math.ceil(0.95*len(ms))-1],
                min=min(ms),max=max(ms),mad=median(abs(x-median(ms)) for x in ms))

def summarize(out):
    m=read(out/"manifest.json")
    assert m["head"]==HEAD and sha((out/"inputs.bin").read_bytes())==m["input_sha256"]
    assert sha(Path(m["binary"]).read_bytes())==m["binary_sha256"]
    for name, digest in m["source_sha256"].items():
        p=REPO/name
        if (out/"first-driver").is_dir() and name.startswith("m2-baseline/metal-chains/"):
            p=out/"first-driver"/p.relative_to(REPO/"m2-baseline/metal-chains")
        assert sha(p.read_bytes())==digest,p
    configs=[("CPU",0)]
    for r in rows(out/"pipelines.csv"):
        if r["status"]=="supported":
            assert r["device"]==m["device"] and int(r["group"])<=int(r["max_threads"])
            configs.append((r["variant"],int(r["group"])))
    checks=rows(out/"correctness.csv")
    assert [(r["variant"],int(r["group"])) for r in checks]==configs
    assert all((r["test_rows"],r["chain_ends_compared"],r["accepted_known"],r["rejected_known"],r["mixed_results"],r["all_valid"])==("2059","131776","1","11","7","true") for r in checks)
    expected={(n,label,t) for n in m["n"] for label,t in configs}
    assert {(int(r["n"]),r["variant"],int(r["group"])) for r in rows(out/"warmup.csv") if int(r["trial"])==0}==expected
    raw,summary,compare=[],[],[]
    work={}
    for n in m["n"]:
        group=[]
        for label,t in configs:
            data=rows(out/"checkpoints"/f"n{n}-{label}-{t}.csv")
            assert [int(r["trial"]) for r in data]==list(range(1,m["repetitions"]+1))
            for r in data:
                assert (int(r["n"]),r["variant"],int(r["group"]))==(n,label,t)
                assert r["ends_equal"]=="true" and int(r["accepted"])==n
                trial=int(r["trial"])
                assert r["input"]==(f"single-{trial}" if n==1 else f"prefix-{n}")
                hist=tuple(int(r[x]) for x in ["zero","one","two","three"])
                assert sum(hist)==n*64 and sum(i*h for i,h in enumerate(hist))==int(r["hashes"])==n*59,(n,label,t,trial,hist)
                assert work.setdefault(r["input"],hist)==hist
                gpu=int(label!="CPU")
                active={"CPU":0,"Flat":64*n,"Pair":32*n}.get(label,64*n-hist[0])
                for op in ["chain","verify"]:
                    assert int(r[op+"_threads"])==active and int(r[op+"_submits"])==gpu
                    assert 0<=int(r[op+"_gpu_ns"])<=int(r[op+"_ns"]) and int(r[op+"_ns"])>0
                    assert (int(r[op+"_gpu_ns"])>0)==bool(gpu)
            raw.extend(data)
            res=dict(n=n,variant=label,group=t,count=len(data),workers=1,hashes=59*n)
            for op in ["chain","verify"]:
                for unit in ("","_gpu","_outside_gpu"):
                    xs=[int(r[op+unit+"_ns"]) if unit!="_outside_gpu" else int(r[op+"_ns"])-int(r[op+"_gpu_ns"]) for r in data]
                    result=stats(xs)
                    for k,val in result.items():
                        res[op+unit+"_"+k+"_ms"]=val/1e6 if t or not unit else ""
            res["verified_per_s"]=1000*n/res["verify_p50_ms"]
            group.append(res)
        base=group[0]
        for r in group:
            for op in ("chain","verify"):
                field=op+"_p50_ms"
                r[op+"_speedup"]=base[field]/r[field]
                r[op+"_saved_ms"]=base[field]-r[field]
        best=min(group[1:],key=lambda r:r["verify_p50_ms"])
        fast_chain=min(group[1:],key=lambda r:r["chain_p50_ms"])
        fixed=next(r for r in group if r["variant"]=="Sorted" and r["group"]==64)
        cpu=read(PROFILE)["cases"]
        compare.append(dict(n=n,cpu_ms=base["verify_p50_ms"],cpu_chain_ms=base["chain_p50_ms"],
             fastest_metal=best["variant"],group=best["group"],best_ms=best["verify_p50_ms"],best_speedup=best["verify_speedup"],
             sorted64_ms=fixed["verify_p50_ms"],sorted64_chain_ms=fixed["chain_p50_ms"],sorted64_speedup=fixed["verify_speedup"],
             chain_min=fast_chain["variant"],chain_min_group=fast_chain["group"],chain_min_ms=fast_chain["chain_p50_ms"],
             prior_4_workers_ms=cpu.get(f"direct-n{n}-w4",{}).get("p50_ms",""),
             prior_8_workers_ms=cpu.get(f"direct-n{n}-w8",{}).get("p50_ms","")))
        summary.extend(group)
    assert len(summary)==len(expected)==len(list((out/"checkpoints").glob("*.csv")))
    write(out/"raw.csv",raw)
    write(out/"summary.csv",summary)
    write(out/"comparison.csv",compare)
    audit=dict(rows=len(raw),conditions=len(summary),gpu_configurations=len(configs)-1,
          n=m["n"],accepted=sum(int(r["accepted"]) for r in raw),
          chain_hashes=sum(int(r["hashes"]) for r in raw),
          samples_per_condition=m["repetitions"],input_sha256=m["input_sha256"],
          source_and_executable_checked=True,
          sha256={str(p.relative_to(out)):sha(p.read_bytes()) for p in [*out.glob("*.csv"),*sorted((out/"checkpoints").glob("*.csv"))]})
    (out/"audit.json").write_text(json.dumps(audit,indent=2)+"\n")
    print(out, len(raw), "verified rows",len(summary),"cases")
    for x in compare:
        print("{n}: CPU {cpu_ms:.6f} best {fastest_metal} {group} {best_ms:.6f} Sorted64 {sorted64_ms:.6f} speedup {sorted64_speedup:.3f}x".format(**x))
if __name__=="__main__":
    for d in sys.argv[1:]:
        summarize(Path(d).resolve())
