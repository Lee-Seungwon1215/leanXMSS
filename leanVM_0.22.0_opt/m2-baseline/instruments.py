"""Record Instruments samples, using the trace clock for both measurement boundaries."""

from bisect import bisect_right
from identity import check_binary
from collections import Counter
from datetime import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shlex
import statistics
import subprocess
import tempfile
import xml.etree.ElementTree as ET


def save(path, obj):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, indent=2) + "\n")
    tmp.replace(path)


def rows(path, schema):
    # Instruments encodes repeated values as XML references, including individual
    # frames. Retain scalar definitions and the leaf of each stack, not whole rows.
    refs = {}
    keep = {"pid", "tid", "thread", "process", "sample-time", "start-time", "duration",
            "weight", "cycle-weight", "syscall", "syscall-arg", "syscall-return"}
    if schema != "syscall":
        keep.update(("frame", "tagged-backtrace", "backtrace"))

    def value(el):
        if "ref" in el.attrib:
            return refs.get(el.get("ref"))
        children = [value(child) for child in el]
        if el.tag not in keep:
            return None
        if el.tag in ("process", "thread", "tagged-backtrace", "backtrace"):
            result = children[0] if children else None
        elif el.tag == "frame":
            result = el.get("name") or el.get("addr") or "[unresolved]"
        elif el.tag == "syscall":
            result = el.get("fmt")
        else:
            result = int(el.text) if el.text else None
        if "id" in el.attrib:
            refs[el.get("id")] = result
        return result

    columns = None
    for _, el in ET.iterparse(path, events=("end",)):
        if el.tag == "schema":
            if el.get("name") != schema:
                raise ValueError("Unexpected Instruments schema " + str(el.get("name")))
            columns = [col.findtext("mnemonic") for col in el.findall("col")]
        elif el.tag == "row":
            if not columns:
                raise ValueError("Instruments omitted the column schema")
            parsed = dict(zip(columns, (value(item) for item in el)))
            el.clear()
            yield parsed


def export(trace, selection, path, log):
    args = ["xcrun", "xctrace", "export", "--input", str(trace)]
    if selection is None:
        args += ["--toc"]
    else:
        args += ["--xpath", f'/trace-toc/run[@number="1"]/data/table[@schema="{selection}"]']
    args += ["--output", str(path)]
    print(shlex.join(args), file=log, flush=True)
    subprocess.run(args, check=True, stdout=log, stderr=subprocess.STDOUT)


def intervals(path, pid, driver_log, first, last):
    descriptor = re.search(r"^M2_MARKER_FD\t(\d+)$", driver_log, re.M)
    if descriptor is None:
        raise ValueError("The process did not report its marker descriptor")
    fd = int(descriptor[1])
    host = {int(i): int(t) for i, t in re.findall(r"^RAW\t(\d+)\t(\d+)\t", driver_log, re.M)}
    events = []
    for call in rows(path, "syscall"):
        if call["process"] != pid or call["call"] not in ("write", "write_nocancel") or call["arg1"] != fd:
            continue
        length = call["arg3"]
        if length in (193, 197) and call["return"] == length and call["errno"] == 0:
            events.append((length, call["start"] + (call["duration"] if length == 193 else 0), call["thread"]))
    trials = list(range(first, last + 1))
    if sorted(host) != trials or [e[0] for e in events] != [193, 197] * len(trials) or len({e[2] for e in events}) != 1:
        raise ValueError("Incomplete or overlapping operation markers")
    windows = []
    for i, trial in enumerate(trials):
        start, end = events[2*i][1], events[2*i+1][1]
        if start >= end or (windows and start <= windows[-1]["end_ns"]):
            raise ValueError("Invalid measurement interval order")
        windows.append(dict(trial=trial, start_ns=start, end_ns=end, host_ns=host[trial], samples=0, weight=0))
    return windows


def inspect(trace, selection, driver_log, first, last, log):
    # The trace bundle is the retained raw record. Stream its XML tables one at
    # a time so that long M2 traces fit on the same volume as the two builds.
    with tempfile.TemporaryDirectory(dir=trace.parent) as xml:
        xml = Path(xml)
        toc = trace.parent / (trace.stem + "-toc.xml")
        export(trace, None, toc, log)
        target = ET.parse(toc).find(".//target/process")
        if target is None or target.get("name") != "m2-measure" or target.get("return-exit-status") != "0":
            raise ValueError("Profiled bench did not exit successfully")
        pid = int(target.get("pid"))
        data = xml / "calls.xml"
        export(trace, "syscall", data, log)
        windows = intervals(data, pid, driver_log, first, last)
        data.unlink()
        starts = [w["start_ns"] for w in windows]
        weights, counts = Counter(), Counter()
        threads = set()
        data = xml / "samples.xml"
        export(trace, selection, data, log)
        for sample in rows(data, selection):
            if sample["process"] != pid:
                continue
            time = sample["time"]
            i = bisect_right(starts, time) - 1
            if i < 0 or time >= windows[i]["end_ns"]:
                continue
            name = sample["stack"] or "[unresolved]"
            weight = sample["weight"]
            counts[name] += 1
            weights[name] += weight
            windows[i]["samples"] += 1
            windows[i]["weight"] += weight
            threads.add(sample["thread"])
        return dict(pid=pid, windows=windows, threads=sorted(threads), weights=weights, counts=counts)


def capture(folder, template, binary, op, n, workers, cache, first, last, args):
    stem = ("cycles" if template == "CPU Profiler" else "time") + f"-{first:06d}-{last:06d}"
    journal = folder / (stem + ".json")
    if journal.exists():
        result = json.loads(journal.read_text())
        if (folder / result["trace"]).exists():
            return result
    out = folder / stem
    out.mkdir(exist_ok=True)
    # An interrupted attempt remains inspectable. Never append duplicate trials.
    prefix = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    trace = out / (prefix + ".trace")
    bench_log = out / (prefix + "-bench.log")
    command = ["xcrun", "xctrace", "record", "--template", template, "--instrument", "System Call Trace",
               "--no-prompt", "--time-limit", "30m", "--output", str(trace), "--target-stdout", str(bench_log),
               "--launch", "--", str(binary), "--op", op, "--n", str(n), "--workers", str(workers),
               "--repeat", str(last), "--first", str(first), "--cache", str(cache), "--sample",
               "--collect-ms", str(args.collect_ms), "--send-ms", str(args.send_ms)]
    with (out / (prefix + "-xctrace.log")).open("w", buffering=1) as log:
        print(shlex.join(command), file=log)
        check_binary(binary)
        recording = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        print(recording.stdout, file=log)
        issues = [line for line in recording.stdout.splitlines() if "[Error]" in line or "[Warning]" in line]
        # Some remote sessions lose only the unified log. Both required tables
        # come from the kernel. Validate the target, all boundaries and samples.
        if recording.returncode and (not issues or any("log archive is corrupt or incomplete" not in s for s in issues)):
            raise RuntimeError("xctrace recording failed: " + str(out))
        selection = "cpu-profile" if template == "CPU Profiler" else "time-profile"
        result = inspect(trace, selection, bench_log.read_text(), first, last, log)
    result.update(trace=str(trace.relative_to(folder)), command=shlex.join(command), template=template,
                  record_exit=recording.returncode, recording_issues=issues)
    save(journal, result)
    return result


def function_rows(folder, template, chunks):
    weights, counts = Counter(), Counter()
    for chunk in chunks:
        weights.update(chunk["weights"])
        counts.update(chunk["counts"])
    total = sum(weights.values())
    if not total:
        raise ValueError("No CPU samples inside the selected intervals")
    symbols = list(weights)
    # Apple's LLVM understands Rust v0 mangling. Keep a symbol unchanged if
    # the installed toolchain leaves it unresolved.
    demangled = subprocess.run(["xcrun", "llvm-cxxfilt"], input="\n".join(symbols)+"\n",
                               text=True, capture_output=True, check=True).stdout.splitlines()
    readable = dict(zip(symbols, demangled))
    unit = "cycles" if template == "CPU Profiler" else "ns"
    manifest = folder / "trace-manifest.json"
    save(manifest, [dict(trace=c["trace"], command=c["command"], sampling_template=template,
                         record_exit=c["record_exit"], issues=c["recording_issues"],
                         pid=c["pid"], threads=c["threads"], windows=c["windows"]) for c in chunks])
    return [dict(kind="function", name=readable.get(s,s), aggregation="self", count=counts[s],
                 scope="function", build_features="experimental cpu_tiers native release debug=1 m2-signposts",
                 value=w, unit=unit, denominator=total, denominator_unit=unit, percentage=100*w/total,
                 tool="Instruments " + template, criterion="sampled CPU cycles" if unit=="cycles" else "time sample weight",
                 trace=str(manifest),command=chunks[0]["command"] if len(chunks)==1 else str(manifest))
            for s,w in weights.most_common()]


def run(args, run_dir, cases, cache, env, build):
    templates = subprocess.check_output(["xcrun","xctrace","list","templates"], text=True)
    (run_dir/"templates.txt").write_text(templates)
    binary = build(env,"m2-signposts",run_dir)
    (run_dir/"sampling-binary.sha256").write_text(hashlib.sha256(binary.read_bytes()).hexdigest()+"\n")
    problems = []
    for op,n,w in cases:
        folder = run_dir / f"{op}-n{n}-w{w}"
        folder.mkdir(exist_ok=True)
        if (folder/"functions.json").exists():
            continue
        ns = [json.loads(p.read_text())["raw"]["host_ns"] for p in folder.glob("trial-*.json")]
        estimate = statistics.median(ns) if ns else {"verify-one":18000, "sign":5000000, "direct":n*18000/w,
                       "prove":max(100000000,n*1800000), "proof-verify":8000000}.get(op,1000000000)
        # Use the same fixed inputs. Short operations need more intervals for sampling.
        if op == "sign":
            trials = args.repeat
        elif op in ("verify-one", "direct"):
            trials = max(50, min(50000, math.ceil(500000000 / estimate)))
        else:
            trials = min(args.repeat, max(3, math.ceil(800000000 / estimate)))
        each = max(1,min(trials,int(50000000000 / (max(1,w)*estimate))))
        errors = []
        for template in ("CPU Profiler","Time Profiler"):
            if template not in templates.splitlines():
                continue
            try:
                chunks = []
                for first in range(1,trials+1,each):
                    last = min(trials,first+each-1)
                    print(f"{template}: {op} N={n} workers={w}, trials {first}-{last}/{trials}",flush=True)
                    chunks.append(capture(folder,template,binary,op,n,w,cache,first,last,args))
                save(folder/"functions.json",function_rows(folder,template,chunks))
                break
            except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError, ET.ParseError) as err:
                errors.append(f"{template}: {err}")
        else:
            problems.append(f"{op} N={n} w={w}: " + ", ".join(errors or ["no CPU profiling template"]))
    return problems
