#!/usr/bin/env python3
"""Run disposable Izar BeaconChain + validator-store checks over loopback."""
import argparse
import csv
import json
import os
import re
import signal
import statistics
import subprocess
from pathlib import Path

HOME = Path(__file__).resolve().parent.parent
SIG = {"22": 1556, "23": 1894, "25": 2264}
METRICS = ("sign_ns", "vc_ns", "vc_ipc_local_check_ns", "verify_ns",
           "verify_to_pool_ns", "sign_to_ack_ns")


def check(cond, msg):
    if not cond:
        raise ValueError(msg)


def parse(log, version, backend, transport, gpu_rx=False):
    markers = {}
    for m in re.finditer(r"\bORB_(GENESIS|TX|RX|PEER|BLOCK|RESULT|VC) ([^\n]*)", log):
        kind, line = m.groups()
        fields = dict(re.findall(r"(\w+)=([^\s]+)", line))
        markers.setdefault(kind, []).append(fields)

    def get(kind, n):
        records = markers.get(kind, [])
        check(len(records) == n, f"{kind}: expected {n} records, got {len(records)}")
        return records

    def match(item, **values):
        for field, value in values.items():
            check(item.get(field) == str(value), f"bad {field} in {item}, expected {value}")

    genesis, = get("GENESIS", 1)
    match(genesis, transport=transport, mock_el="true", validators=32, core=16, orbit=16)
    count = int(genesis["duties"])
    check(0 < count <= 32, "no slot-1 votes")
    topic = ""
    if transport == "gossipsub":
        peers = get("PEER", 2)
        check({p["sender"] for p in peers} == {"true", "false"}, "missing peer")
        check(len({p["peer"] for p in peers}) == 2, "duplicate peer IDs")
        check(peers[0]["topic"] == peers[1]["topic"], "incompatible fork topics")
        topic = peers[0]["topic"]
        check(re.fullmatch(r"/eth2/[0-9a-f]{8}/beacon_attestation_0/ssz_snappy", topic),
              "wrong fork or gossip topic")
    else:
        get("PEER", 0)
    size = SIG[version]
    result, = get("RESULT", 1)
    match(result, mock_el="true", imported=2, sig=size, received=count)
    blocks = get("BLOCK", 2)
    match(blocks[0], slot=1, signatures_included_total=0)
    match(blocks[1], slot=2, signatures_included_total=result["included"])
    roots = [genesis["head"], blocks[0]["root"], blocks[1]["root"]]
    check(len(set(roots)) == 3, "duplicate block roots")
    check(all(re.fullmatch(r"0x[0-9a-f]{64}", root) for root in roots), "bad block root")
    check(int(result["included"]) == count, "missing or duplicate signatures in slot 2")
    check(log.count("test result: ok. 1 passed") == 2, "both peer processes must pass")
    check("test result: FAILED" not in log, "peer failure")

    def by_id(kind, field):
        records = {v[field]: v for v in get(kind, count)}
        check(len(records) == count, f"duplicate {kind} validator")
        return records

    tx, rx, vc = by_id("TX", "attester"), by_id("RX", "attester"), by_id("VC", "index")
    check(tx.keys() == rx.keys() == vc.keys(), "duty sets differ")
    rows = []
    for pos, (index, sent) in enumerate(tx.items()):
        received, signed = rx[index], vc[index]
        check(0 <= int(index) < 32, "unknown validator")
        match(sent, sig=size, leaf=17, ssz_bytes=144 + size)
        check(re.fullmatch(r"0x[0-9a-f]{64}", sent["vote_root"]), "bad vote root")
        match(received, sig=size, duplicate_rejected="true", vote_root=sent["vote_root"])
        if backend == "gpu":
            match(signed, bundled="true")
            check(int(signed["submits"]) > 0 and int(signed["gpu_ns"]) > 0, "no Metal activity")
        else:
            match(signed, submits=0, gpu_ns=0)
        rx_backend = backend if gpu_rx else "cpu"
        rx_gpu_ns = int(received["rx_gpu_ns"] if gpu_rx else received.get("rx_gpu_ns", 0))
        check(rx_gpu_ns > 0 if rx_backend == "gpu" else rx_gpu_ns == 0, "bad receiver backend")
        fields = {**sent, **received, **signed}
        check(all(int(fields[m]) > 0 for m in METRICS + ("db_ns",)), "missing timing")
        check(int(fields["sign_to_ack_ns"]) >= int(fields["vc_ipc_local_check_ns"])
              >= int(fields["vc_ns"]) >= int(fields["sign_ns"]), "timing order")
        row = dict(version=version, backend=backend, rx_backend=rx_backend,
                   rx_gpu_ns=rx_gpu_ns, transport=transport, position=pos,
                   head=roots[0], slot1=roots[1], slot2=roots[2], topic=topic,
                   included=int(result["included"]),
                   attester=int(index), vote_root=sent["vote_root"], sig=size,
                   ssz_bytes=int(sent["ssz_bytes"]))
        for field in METRICS + ("db_ns", "gpu_ns", "submits"):
            row[field] = int(fields[field])
        rows.append(row)
    check(len({r["vote_root"] for r in rows}) == count, "duplicate vote roots")
    return rows


def execute(args, version, backend, log_path):
    bn = (args.bin_dir / f"bn{version}").resolve(strict=True)
    vc = (args.bin_dir / f"vc{version}").resolve(strict=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("ORB_")}
    env.update(ORB_BACKEND="cpu", ORB_VC_BACKEND=backend,
               ORB_RX_BACKEND=backend if args.gpu_rx else "cpu",
               ORB_VC_BIN=str(vc), ORB_TRANSPORT=args.transport)
    cmd = [str(bn), "orb_pair", "--ignored", "--nocapture", "--test-threads=1"]
    with log_path.open("x") as stream:
        process = subprocess.Popen(cmd, env=env, stdout=stream, stderr=subprocess.STDOUT,
                                   start_new_session=True)
        result = None
        try:
            result = process.wait(timeout=args.timeout)
        finally:
            if result != 0:
                # Sender/VC may still be waiting if the receiver exited early.
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()
    check(result == 0, f"test failed with exit {result}, see {log_path}")


def write_csv(path, rows):
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def summarize(rows):
    report = []
    for version in sorted({r["version"] for r in rows}):
        data = [r for r in rows if r["version"] == version]
        paired = {}
        for r in data:
            key = r["pair"], r["position"], r["head"], r["attester"]
            paired.setdefault(key, {})[r["backend"]] = r
        check(len(data) == 2 * len(paired), "unmatched test inputs")
        for pair in paired.values():
            for field in ("topic", "vote_root", "slot1", "slot2"):
                check(pair["cpu"][field] == pair["gpu"][field],
                      f"different CPU and GPU {field} for the same duty")
            check(pair["cpu"]["included"] == pair["gpu"]["included"],
                  "different block inclusion counts")
        for metric in METRICS:
            cpu, gpu = (statistics.median(p[b][metric] for p in paired.values())
                        for b in ("cpu", "gpu"))
            report.append(dict(version=version, metric=metric, pairs=len(paired),
                               gpu_arm_rx=next(iter(paired.values()))["gpu"]["rx_backend"],
                               cpu_median_us=cpu/1000, gpu_median_us=gpu/1000,
                               cpu_over_gpu=round(cpu/gpu, 6),
                               reduction_pct=round((1-gpu/cpu)*100, 4)))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--versions", nargs="+", choices=SIG, default=list(SIG))
    parser.add_argument("--out", type=Path, default=HOME / "data/pair")
    parser.add_argument("--bin-dir", type=Path, default=HOME / "bin")
    parser.add_argument("--pairs", type=int, default=2)
    parser.add_argument("--timeout", type=int, default=420)
    parser.add_argument("--transport", choices=("gossipsub", "ssz"), default="gossipsub")
    parser.add_argument("--gpu-rx", action="store_true",
                        help="match the receiver backend to the signer and audit rx_gpu_ns")
    parser.add_argument("--parse-only", action="store_true", help="recheck existing logs")
    args = parser.parse_args()
    check(args.pairs >= 1 and len(set(args.versions)) == len(args.versions), "bad run plan")
    args.out.mkdir(parents=True, exist_ok=True)
    all_rows = []
    for version in args.versions:
        out = args.out / version
        out.mkdir(exist_ok=True)
        rows = []
        for k in range(args.pairs):
            order = ("cpu", "gpu") if k % 2 == 0 else ("gpu", "cpu")
            for pos, backend in enumerate(order):
                path = out / f"{k+1:02}-{pos+1}-{backend}.log"
                print(path, flush=True)
                if not args.parse_only:
                    execute(args, version, backend, path)
                group = parse(path.read_text(), version, backend, args.transport, args.gpu_rx)
                rows.extend(dict(pair=k+1, run=k*2+pos+1, **r) for r in group)
        summary = summarize(rows)
        write_csv(out / "votes.csv", rows)
        write_csv(out / "summary.csv", summary)
        all_rows.extend(rows)
        print(json.dumps(summary), flush=True)
    if len(args.versions) > 1:
        write_csv(args.out / "votes.csv", all_rows)
        write_csv(args.out / "summary.csv", summarize(all_rows))


if __name__ == "__main__":
    main()
