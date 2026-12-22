"""Audit completed checkpoints and report only verified measurements."""
import csv
import json
import math
import os
import platform
import statistics
import subprocess
import sys
from collections import defaultdict
from pathlib import Path
from functools import lru_cache
from run import CPU,HERE,HIST,REPO,atomic,capture,csv_file,read_json,sha,write_json

median=statistics.median
out=Path(sys.argv[1]).resolve()
m=read_json(out/"manifest.json")
ck=sorted((out/"checkpoints").glob("*.json"))
assert len(ck)==len(m["wots"])*len(m["searches"])
all_rows=[]
data={}
setups=[]
for p in ck:
    d=read_json(p)
    cfg=tuple(d["config"])
    assert d["fingerprint"]==m["fingerprint"] and cfg not in data
    data[cfg]=[]
    setups.append(dict(wots_dispatches=cfg[0],wots_group=cfg[1],least_t=cfg[2],least_g=cfg[3],b=cfg[4],
                       setup_ns=d["setup_ns"],wall_s=d["wall_s"],sequence=d["sequence"],completed=d["completed"]))
    for r in d["rows"]:
        i=str(r["id"])
        assert r["cpu_c"]==r["returned_c"]==m["inputs"][i]["c"]
        assert r["cpu_verified"] and r["byte_identical"] and r["signature_bytes"]==1556
        assert r["signature_keccak"]==m["inputs"][i]["signature_keccak"]
        r["sequence"]=d["sequence"]
        r["search_gpu_ns"]=r["gpu_ns"]
        r["total_gpu_ns"]=r["gpu_ns"]+r["wots_gpu_ns"]
        r["wots_submissions"]=int(cfg[0]>0)
        r["adaptive_target_ns"]=m["calibration"]["target_ns"] if cfg[4]=="adaptive" else ""
        if not cfg[0]: r["wots_ns"]=r["wots_gpu_ns"]=""
        r["fingerprint"]=m["fingerprint"]
        all_rows.append(r)
        if r["population"]=="primary": data[cfg].append(r)
    assert [r["id"] for r in data[cfg]]==list(range(1,11))
assert sorted(s["sequence"] for s in setups)==list(range(1,len(data)+1))
raw=[r for r in all_rows if r["population"]=="primary"]
csv_file(out/"raw.csv",raw)
csv_file(out/"warmup.csv",[r for r in all_rows if r["population"]=="warmup"])
extra=[r for r in all_rows if r["population"]=="extra"]
if extra: csv_file(out/"extra.csv",extra)
csv_file(out/"setups.csv",setups)
def audit():
    limit=max(r["least_t"]*r["least_g"]*r["rounds"] for r in all_rows)
    env=dict(os.environ,**m["base"]["build_settings"]["env"])
    env["CARGO_TARGET_DIR"]=str(out/"build")
    env["PATH"]=str(Path(env["CARGO_HOME"])/"bin")+":"+env["PATH"]
    subprocess.run(["cargo","build","--example","reference_hits","--release","--locked","--offline",
                    "--manifest-path",str(HERE/"Cargo.toml")],env=env,cwd=REPO,check=True)
    exe=Path(env["CARGO_TARGET_DIR"])/"release/examples/reference_hits"
    txt=capture([exe,out/"oracle.tsv",limit])
    atomic(out/"cpu-admissible.tsv",txt)
    hits=defaultdict(list)
    for line in txt.splitlines():
        i,c=map(int,line.split("\t"));hits[i].append(c)
    @lru_cache(maxsize=None)
    def expected(i,t,g,rounds):
        # Earliest hit per group over the executed grid. No group can skip an earlier local round.
        stride=t*g
        group_counts=[rounds]*g
        for c in hits[i]:
            if c>=rounds*stride: break
            group=(c%stride)//t
            group_counts[group]=min(group_counts[group],1+c//stride)
        return sum(group_counts)*t,sum(group_counts),max(group_counts)
    for r in all_rows:
        c=r["cpu_c"];i=r["id"];t=r["least_t"];g=r["least_g"];b=r["b"]
        assert hits[i][0]==c
        if t:
            work=expected(i,t,g,r["rounds"])
            assert (r["hashes"],r["group_rounds"],r["rounds"])==work,(r,work)
            assert r["rounds"]*t*g<=1<<32 and r["search_dispatches"]==r["search_waits"]==r["submissions"]
            if b!="adaptive": assert r["submissions"]==1+c//(t*g*int(b))
        else:
            assert r["hashes"]==64*(c//64+1) and r["submissions"]==0
    return dict(cpu_search_limit_per_input=limit,cpu_enumeration_inputs=len(hits),cpu_hits=sum(map(len,hits.values())),
                validated_rows=len(all_rows),gpu_primary=sum(bool(r["least_t"]) for r in raw),
                oracle_enumerator_sha256=sha(exe),cpu_admissible_sha256=sha(out/"cpu-admissible.tsv"))

verified=audit()
def stats(v):
    s=sorted(v)
    return (median(s),s[math.ceil(.95*len(s))-1],s[0],s[-1])
def divs(v):
    return [x/1e6 for x in v]
def label(cfg):
    v,w,t,g,b=cfg
    wl=f"Metal {v}회·{w}" if v else "CPU"
    ll=f"T={t}, G={g}, B={b}" if t else "CPU"
    return wl,ll
summaries={}
for cfg,rows in data.items():
    v,w,t,g,b=cfg
    summary=dict(wots_dispatches=v,wots_group=w,least_t=t,least_g=g,b=b,n=len(rows))
    for src,dst,scale in (("sign_ns","sign","ms"),("least_ns","least","ms"),("gpu_ns","search_gpu","ms"),
                          ("key_ns","key","ms"),("hashes","hashes","count"),("submissions","submissions","count")):
        vals=[r[src] for r in rows]
        for name,val in zip(("p50","p95","min","max"),stats(divs(vals) if scale=="ms" else vals)):
            summary[f"{dst}_{name}_{scale}"]=val
    summaries[cfg]=summary
basecfg=(0,0,0,0,"cpu")
base=summaries[basecfg]
ranked=sorted(summaries,key=lambda c:summaries[c]["sign_p50_ms"])
for rank,cfg in enumerate(ranked,1):
    v,w,*_=cfg
    s=summaries[cfg]
    control=(v,w,0,0,"cpu")
    ctrl=summaries[control]
    s.update(rank=rank,sign_saved_from_cpu_ms=base["sign_p50_ms"]-s["sign_p50_ms"],
             sign_speedup_from_cpu=base["sign_p50_ms"]/s["sign_p50_ms"],
             sign_saved_same_wots_ms=ctrl["sign_p50_ms"]-s["sign_p50_ms"],
             least_saved_same_wots_ms=ctrl["least_p50_ms"]-s["least_p50_ms"],
             paired_sign_saved_same_wots_ms=median((a["sign_ns"]-b["sign_ns"])/1e6 for a,b in zip(data[control],data[cfg])))
csv_file(out/"summary.csv",[summaries[c] for c in ranked])
best=ranked[0]
vw=best[:2]
ctrl=(*vw,0,0,"cpu")
win=summaries[best]
same=summaries[ctrl]
by_wots=[next(c for c in ranked if c[:2]==tuple(w)) for w in m["wots"]]
csv_file(out/"best-per-wots.csv",[summaries[c] for c in by_wots])
equal=[(t,g) for t,g in [(32,128),(64,64),(128,32),(256,16)] if t<=m["maximum"]]
budgets=("1","8","32","adaptive")
csv_file(out/"equal-4096.csv",[summaries[(*w,t,g,b)] for w in m["wots"] for t,g in equal for b in budgets])
ordered=sorted(data[best],key=lambda r:r["cpu_c"])
sample_ids=[ordered[k]["id"] for k in (0,(len(ordered)-1)//2,-1)]
types=["이른 입력","가운데 입력","늦은 입력"]
def at(cfg,i): return next(r for r in data[cfg] if r["id"]==i)
representatives=[]
for cat,i in zip(types,sample_ids):
    for name,cfg in [("CPU 전용",basecfg),("같은 WOTS·CPU 탐색",ctrl),("서명 p50 최저",best)]:
        r=at(cfg,i)
        representatives.append(dict(category=cat,setting=name,**r))
csv_file(out/"representatives.csv",representatives)
late=sample_ids[-1]
if extra: late=max(extra,key=lambda r:r["cpu_c"])["id"]
def late_at(cfg):
    if not extra: return at(cfg,late)
    return next(r for r in extra if (r["wots_dispatches"],r["wots_group"],r["least_t"],r["least_g"],r["b"])==cfg and r["id"]==late)
late_all=[late_at(cfg) for cfg in ranked if cfg[2]]
csv_file(out/"late-by-budget.csv",late_all)
late_fixed=[late_at((*vw,64,64,b)) for b in budgets]
late_winner=[late_at((*vw,best[2],best[3],b)) for b in budgets]
wots_control_ms=median(r["wots_ns"] for r in data[ctrl])/1e6
wots_winner_ms=median(r["wots_ns"] for r in data[best])/1e6
paired_wins=sum(a["sign_ns"]<b["sign_ns"] for a,b in zip(data[best],data[ranked[1]]))
hist=list(csv.DictReader((HIST/"summary.csv").open()))
history=[]
for h in hist:
    v=int(h["dispatches"]);w=int(h["chain_group"] or 0)
    new=summaries[(v,w,0,0,"cpu")]["sign_p50_ms"]
    history.append(dict(wots_dispatches=v,wots_group=w,old_sign_p50_ms=h["sign_p50_ms"],new_sign_p50_ms=new))
csv_file(out/"historical-comparison.csv",history)
key_p50=median(r["key_ns"] for r in raw)/1e6
fixed_fast=min(late_fixed,key=lambda r:r["least_ns"])
printable=dict(configs=len(data),primary=len(raw),warmups=sum(r["population"]=="warmup" for r in all_rows),
               extra=len(extra),best_config=best,best=win,runner_up=summaries[ranked[1]],slowest=summaries[ranked[-1]],
               cpu=base,same_wots_cpu_least=same,late_fixed=late_fixed,late_winning_layout=late_winner,paired_wins_vs_runner_up=paired_wins,early_middle_late=representatives,
               equal4096=[summaries[(*vw,t,g,b)] for t,g in equal for b in budgets],audit=verified,
               key_p50_ms=key_p50,device=m["device"],binary_sha256=m["base"]["binary_sha256"])
write_json(out/"findings.json",printable)
md=[]
def line(text=""): md.append(text)
def table(headers,rows):
    line(); line("| "+" | ".join(headers)+" |"); line("|"+"|".join("---" for _ in headers)+"|")
    for r in rows: line("| "+" | ".join(map(str,r))+" |")
    line()
def fmt(x):return f"{x:,.3f}"
line("# Apple M2 leanXMSS 단건 서명")
line()
line(f"0.22.0, {m['device']}, CPU 워커 1개, pruned 키 0..=1023. {len(data):,}개 설정에서 각각 워밍업 1회와 유효 서명 10건을 실행했다. 입력 1~10은 모든 설정에서 동일하다. 키 준비, 파이프라인 생성, 바이트 대조 및 직접 검증은 서명 시간 밖에서 수행했다.")
line()
line("## 서명 전체 결과")
table(["경로","공개 리프","최소 후보 탐색","서명 p50 (ms)","p95 (ms)","탐색 p50 (ms)"],
      [(name,*label(cfg),fmt(summaries[cfg]["sign_p50_ms"]),fmt(summaries[cfg]["sign_p95_ms"]),fmt(summaries[cfg]["least_p50_ms"])) for name,cfg in
       [("CPU 전용",basecfg),("공개 리프만 Metal",ctrl),("서명 p50 최저",best),("다음 순위",ranked[1]),("가장 느린 설정",ranked[-1])]])
line(f"CPU 전용 대비 서명 {fmt(win['sign_saved_from_cpu_ms'])} ms 단축, {win['sign_speedup_from_cpu']:.2f}배. 공개 리프 설정을 고정하고 탐색만 바꾸면 서명 p50은 {fmt(win['sign_saved_same_wots_ms'])} ms, 탐색 p50은 {fmt(win['least_saved_same_wots_ms'])} ms 줄었다. 동일 입력별 서명 단축량의 중앙값은 {fmt(win['paired_sign_saved_same_wots_ms'])} ms다.")
line()
line(f"같은 공개 리프 구현의 함수 자체 중앙값도 {fmt(wots_control_ms)} ms에서 {fmt(wots_winner_ms)} ms로 달라졌다. GPU 클럭과 전력 상태를 따로 계측하지 않아 이 차이의 원인은 확정할 수 없다. 1·2위 서명 중앙값 차이는 {fmt(summaries[ranked[1]]['sign_p50_ms']-win['sign_p50_ms'])} ms이고, 같은 입력끼리 비교하면 1위 설정이 더 빠른 경우는 10개 중 {paired_wins}개다.")
line()
line("## 정답 위치별 비교")
table(["입력","ID","CPU 최소 c","CPU 전용 서명 (ms)","같은 WOTS·CPU 탐색 서명 (ms)","최저 중앙값 조합 서명 (ms)","최저 중앙값 조합 탐색 (ms)"],
      [(cat,i,f"{at(best,i)['cpu_c']:,}",*(fmt(at(cfg,i)["sign_ns"]/1e6) for cfg in (basecfg,ctrl,best)),fmt(at(best,i)["least_ns"]/1e6)) for cat,i in zip(types,sample_ids)])
line("10개 입력을 최소 c로 정렬해 첫째·다섯째·마지막을 골랐다. 각 입력은 설정당 한 번 측정했다.")
line()
line("## 늦은 입력의 B 비교")
line()
line(f"서명 중앙값이 가장 낮았던 공개 리프 {label(best)[0]}, T={best[2]}, G={best[3]}에서 B만 바꿨다. 입력 {late}의 CPU 최소 c는 {late_winner[0]['cpu_c']:,}이다.")
table(["B","실제 해시","그리드 라운드","탐색 제출·대기","GPU (ms)","탐색 전체 (ms)","서명 (ms)"],
      [(r["b"],f"{r['hashes']:,}",r["rounds"],r["submissions"],*(fmt(r[k]/1e6) for k in ("gpu_ns","least_ns","sign_ns"))) for r in late_winner])
quick=min(late_winner,key=lambda r:r["least_ns"])
line(f"이 늦은 입력의 탐색은 B={quick['b']}에서 {fmt(quick['least_ns']/1e6)} ms로 가장 짧았다.")
line()
line(f"같은 공개 리프와 입력을 두고 라운드가 4,096후보인 T=64, G=64에서도 비교했다.")
table(["B","실제 해시","그리드 라운드","탐색 제출·대기","GPU (ms)","탐색 전체 (ms)","서명 (ms)"],
      [(r["b"],f"{r['hashes']:,}",r["rounds"],r["submissions"],*(fmt(r[k]/1e6) for k in ("gpu_ns","least_ns","sign_ns"))) for r in late_fixed])
line(f"이 입력과 배치에서는 B={fixed_fast['b']}의 탐색 {fmt(fixed_fast['least_ns']/1e6)} ms가 가장 짧았다. 각 그룹이 처음 합격한 라운드에서 멈추며, 같은 제출의 다른 그룹은 자기 범위를 처리한다. 제출을 줄이면 CPU 대기가 줄어들고 이미 전역 최소값을 지난 그룹이 수행하는 해시는 늘어날 수 있다.")
line()
line("## 라운드당 4,096후보")
line()
line(f"공개 리프를 {label(best)[0]}로 고정했다. 각 열은 같은 B의 탐색 p50(ms)이다.")
table(["T","G",*budgets],[(t,g,*(fmt(summaries[(*vw,t,g,b)]["least_p50_ms"]) for b in budgets)) for t,g in equal])
line("## 검증과 재현")
line()
line(f"서명은 모두 1,556바이트로 CPU 기준과 일치했고 CPU 직접 검증을 통과했다. 서로 다른 두 그룹의 복수 합격, 다음 제출의 첫 후보, 0xffffffff 합격과 직전 구간의 무해답, 128비트 덧셈 올림을 검사했다. 별도 CPU 열거에서 입력당 {verified['cpu_search_limit_per_input']:,}후보까지 검사해 워밍업을 포함한 {verified['validated_rows']:,}행의 실제 해시 수를 대조했다.")
line()
line(f"적응형은 서명마다 B=1로 시작한다. 예비 입력 11~16의 3개 배치에서 GPU 목표시간 0.25·0.5·1·2 ms를 두 차례 비교해 {m['calibration']['target_ns']/1e6:g} ms를 선택했다. 다음 B는 직전 B에 목표시간/실제 GPU 시간을 곱하며 배율을 0.25~4, B를 1~1,048,576으로 제한한 뒤 버림한다. GPU 시간 하한은 1 μs다. 모든 조건에서 같은 목표를 썼다.")
line()
line(f"유효 10회에서 p95는 최근접 순위의 관측 최댓값이다. 이번 원시값의 키 준비 중앙값은 {fmt(key_p50)} ms다. 구간을 포함하는 서명 시간에 구간 시간을 다시 더하지 않는다. 순위는 같은 10개 입력에서 관측한 중앙값 기준이다.")
line()
line("raw.csv에 모든 유효 시행, summary.csv에 전체 설정 순위, warmup.csv와 setups.csv에 예열·준비, equal-4096.csv와 late-by-budget.csv에 통제 비교가 있다. CPU WOTS 경과 시간은 이번 시행에서 타이머를 켜지 않아 빈칸이다. GPU 시간·제출·대기는 탐색과 전체 서명을 구별해 기록했다. 해시 수는 각 그룹의 마지막 유효 라운드에서 일한 lane까지 포함한다. rounds는 각 제출에서 가장 오래 돈 그룹의 라운드 수를 더한 값이고 group_rounds는 모든 그룹의 합이다.")
line()
line("## 같은 조합을 서명에 적용하기")
line()
line("서명 스레드에서 한 번 설정한 뒤 같은 스레드에서 준비된 키로 서명한다. Cargo 의존 기능은 `lean_xmss/metal-trial`이다.")
line()
line("```rust")
line("use lean_xmss::{metal_trial, metal_wots};")
v,w,t,g,b=best
if v:
    variant={1:"Fused",2:"Two",4:"Four"}[v]
    line("metal_wots::use_cpu(false);")
    line(f"metal_wots::prepare(metal_wots::Variant::{variant}, {w})?;")
else: line("metal_wots::use_cpu(true);")
if t:
    budget=(f"metal_trial::Budget::Fixed({b})" if b!="adaptive" else
            f"metal_trial::Budget::Adaptive {{ target_ns: {m['calibration']['target_ns']} }}")
    line("metal_trial::configure(Some(metal_trial::Config {")
    line(f"    threads: {t}, groups: {g}, budget: {budget},")
    line("}))?;")
else: line("metal_trial::configure(None)?;")
line("let signature = lean_xmss::sign(&prepared_key, &message, leaf_index);")
line("```")
line()
default_config=(2,32,64,64,"8")
line(f"별도 설정 호출 없이 metal-trial 기능을 켠 기본 경로는 WOTS 2회·32와 탐색 T=64·G=64·B=8이다. 이 조합을 명시한 측정의 서명 중앙값은 {fmt(summaries[default_config]['sign_p50_ms'])} ms였다.")
line()
line("같은 환경의 재개 및 독립 실행 명령은 REPRODUCE.md에 있다. manifest.json은 소스·도구·입력·바이너리 지문을 담는다.")
atomic(out/"REPORT.ko.md","\n".join(md)+"\n")
print("verified",len(data),len(raw),best,win["sign_p50_ms"],verified)
