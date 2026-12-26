#!/usr/bin/env python3
"""Read-only audit of the Lighthouse MainnetEthSpec slot-one duty fixture."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re

PK = {"22": 32, "23": 36, "25": 40}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def audit(version, source):
    text = Path(source).read_text()
    require("test result: ok. 1 passed" in text and "test result: FAILED" not in text,
            "the orb_scale test did not pass")

    def rows(marker):
        return [dict(re.findall(r"(\w+)=([^\s]+)", record))
                for record in re.findall(rf"\b{marker} ([^\n]*)", text)]

    summary, = rows("ORB_SCALE")
    expected = dict(validators=16000, core=7168, orbit=1024, duties=256, actual_keys=256,
                    slot=1, committees=2, stake_eth=31379840)
    for field, value in expected.items():
        require(int(summary[field]) == value, f"inconsistent scale header: {field}")
    for field in ("root", "genesis"):
        require(re.fullmatch("0x[0-9a-f]{64}", summary[field]), f"invalid {field}")
        require(int(summary[field], 16) > 0, f"zero {field}")
    require(summary["genesis"] != summary["root"], "state and block roots identical")
    duties = rows("ORB_DUTY")
    require(len(duties) == 256, "wrong duty count")
    indices, keys, assignment = set(), set(), {}
    seats, tiers = Counter(), Counter()
    # First two tiers occupy the best 6,000 spots. The remaining 1,168 spots
    # go to the largest effective balances of the small tier.
    small = sorted([32 + i % 69 for i in range(10000)], reverse=True)
    cutoff = small[1168 - 1]
    for row in duties:
        i, committee = int(row["index"]), int(row["committee"])
        require(i not in indices and 0 <= i < 16000, "duplicate or unknown validator")
        require(row["core"] in {"true", "false"}, "missing role")
        core = row["core"] == "true"
        require(re.fullmatch("0x[0-9a-f]+", row["pk"]), "invalid key format")
        pk = bytes.fromhex(row["pk"][2:])
        require(pk not in keys and len(pk) == PK[version] and any(pk[8:]),
                "duplicated, synthetic or wrong-sized key for a duty")
        indices.add(i)
        keys.add(pk)
        assignment[i] = committee, core
        seats[committee] += 1
        tiers["big" if i < 3000 else "medium" if i < 6000 else "small"] += 1
        if i < 6000:
            require(core, "large or medium validator outside core")
        else:
            balance = 32 + (i - 6000) % 69
            require(balance >= cutoff if core else balance <= cutoff, "stake rank mismatch")
    require(seats == {0: 128, 1: 128}, "incorrect committee split")
    n_core = sum(core for _, core in assignment.values())
    require(int(summary["assigned_core"]) == n_core
            and int(summary["assigned_orbit"]) == 256 - n_core, "role counts disagree")
    return dict(version=version, **summary, tiers=dict(tiers)), assignment


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("logs", nargs="+", metavar="VERSION=FILE",
                        help="e.g. 25=log/scale25.log 23=log/scale23.log")
    args = parser.parse_args()
    first = None
    checked = {}
    for value in args.logs:
        version, path = value.split("=", 1)
        require(version in PK and version not in checked, f"unexpected profile {version}")
        summary, membership = audit(version, path)
        if first is None:
            first = membership
        require(membership == first, "committee assignments changed between versions")
        checked[version] = summary
    print(json.dumps(checked, indent=2))


if __name__ == "__main__":
    main()
