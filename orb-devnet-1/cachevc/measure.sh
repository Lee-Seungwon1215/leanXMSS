#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"/..
source env.sh
test ! -e cachevc/raw/main
test ! -e cachevc/raw/full
caffeinate -i python3 -B cachevc/run.py main 22 23 25
caffeinate -i python3 -B cachevc/run.py full 25 23 22
python3 -B cachevc/analyze.py
python3 -B cachevc/oracle.py
python3 -B cachevc/report.py
