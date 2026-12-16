#!/usr/bin/env bash
# Pilot collection on the user's machine (macOS/Linux). Run from the repository root.
#   1. data/candidates.csv — output of sampling/candidates.sql (BigQuery export)
#   2. draws the pilot sample (seed 20261212), collects 3 runs per site, computes indicators
set -euo pipefail
python3 -m venv .venv
source .venv/bin/activate
pip install -q -r requirements.txt
python -m playwright install chromium
python -m validation.demo_eval --demo "${DEMO_DIR:-../mfe-interference}" --runs 3
# --pilot 40 = 20 + 20 by remoteEntry evidence; the 2026-11 frame has no detector-only sites,
# so the draw gives 20 sites, all with remoteEntry (this reproduces data/pilot_sample.csv exactly)
python -m sampling.sample --candidates data/candidates.csv --pilot 40 --out data/pilot_sample.csv
python -m collector.collect --urls data/pilot_sample.csv --out data/pilot --runs 3
python -m collector.analyze --data data/pilot --sample data/pilot_sample.csv
