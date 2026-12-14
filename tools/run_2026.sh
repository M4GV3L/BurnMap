#!/usr/bin/env bash
# Phase 5: run every 2026 AOI (report/aois_2026.json) plus the test box with a model.
# Usage: tools/run_2026.sh MODEL_JSON TAG     e.g. tools/run_2026.sh models/starter-logreg-v1.json starter
set -e
cd "$(dirname "$0")/.."
MODEL=$1; TAG=$2
PY=.venv/Scripts/python; [ -x "$PY" ] || PY=.venv/bin/python
export PYTHONIOENCODING=utf-8
$PY tools/run_aoi.py --bbox 114.79 -2.83 114.93 -2.67 --before 2026-07-31 --after 2026-10-01 --model "$MODEL" \
  --out report/runs/testbox_2026_$TAG --name "Central Kalimantan test box (2026)" --cache data/cache/aoi/testbox_2026.npz
$PY - "$MODEL" "$TAG" <<'PY'
import json, subprocess, sys
model, tag = sys.argv[1], sys.argv[2]
for i, a in enumerate(json.load(open("report/aois_2026.json"))):
    slug = a["province"].lower().replace(" ", "_")
    subprocess.run([sys.executable, "tools/run_aoi.py", "--bbox", *map(str, a["bbox"]), "--before", a["before"],
                    "--after", a["after"], "--model", model, "--out", f"report/runs/aoi2026_{slug}_{tag}",
                    "--name", a["name"], "--cache", f"data/cache/aoi/aoi2026_{slug}.npz"], check=True)
PY
