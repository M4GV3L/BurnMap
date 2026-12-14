#!/usr/bin/env bash
# Phase 5: MCD64A1 comparison AOIs for 2019 and 2023 (report/aois_<year>_modis.json, from
# tools/pick_2026_aois.py --year): the top 3 hotspot clusters of 2019 and the top 2 of 2023,
# each run with the starter and the trained model, then compared with MODIS (and Gaveau).
# Usage: tools/run_modis_aois.sh
set -e
cd "$(dirname "$0")/.."
PY=.venv/Scripts/python; [ -x "$PY" ] || PY=.venv/bin/python
export PYTHONIOENCODING=utf-8
$PY - <<'PY'
import json, subprocess, sys
for year, n in ((2019, 3), (2023, 2)):
    for a in json.load(open(f"report/aois_{year}_modis.json"))[:n]:
        slug = f"modis{year}_" + a["province"].lower().replace(" ", "_")
        for model, tag in (("models/starter-logreg-v1.json", "starter"), ("model.json", "trained")):
            out = f"report/runs/{slug}_{tag}"
            subprocess.run([sys.executable, "tools/run_aoi.py", "--bbox", *map(str, a["bbox"]), "--before", a["before"],
                            "--after", a["after"], "--model", model, "--out", out, "--name", a["name"],
                            "--cache", f"data/cache/aoi/{slug}.npz"], check=True)
            subprocess.run([sys.executable, "tools/compare_modis.py", out], check=True)
PY
