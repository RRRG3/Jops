#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
export JOBAPPLIER_RUN_DATE="$(TZ=America/Los_Angeles date +%F)"

./run.sh discover --top 30
./.venv/bin/python scripts/prune_location_citizenship_jobs.py --apply
./.venv/bin/python scripts/check_active_jobs.py
./.venv/bin/python scripts/check_manual_sources.py
./run.sh export --out data/current_matches.csv --status queued
./run.sh export --out data/all_tracked_jobs.csv --status all
./run.sh manual --limit 5
./.venv/bin/python scripts/export_clickable_workbooks.py
./.venv/bin/python scripts/build_source_coverage.py
