#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"/..
source env.sh
test ! -e multivc/raw/main
test ! -e multivc/raw/full
python3 -B multivc/run.py main 22 23 25
python3 -B multivc/run.py full 25 23 22
python3 -B multivc/analyze.py
python3 -B multivc/submissions.py
python3 -B multivc/oracle.py
python3 -B multivc/report.py
