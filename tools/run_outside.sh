#!/usr/bin/env bash
# Outside the training region: the US/Canada presets that run at 20 m (Park Fire is too large for
# the 20 m Python runner), each with the starter and the trained model.
# Usage: tools/run_outside.sh
set -e
cd "$(dirname "$0")/.."
PY=.venv/Scripts/python; [ -x "$PY" ] || PY=.venv/bin/python
export PYTHONIOENCODING=utf-8
run() {  # slug west south east north before after
  for m in "models/starter-logreg-v1.json starter" "model.json trained"; do
    set -- "$@"; read -r model tag <<< "$m"
    $PY tools/run_aoi.py --bbox $2 $3 $4 $5 --before $6 --after $7 --model $model \
      --out report/runs/outside_$1_$tag --name "$1" --cache data/cache/aoi/outside_$1.npz
  done
}
run eaton     -118.19 34.15 -118.01 34.26 2025-01-06 2025-01-14
run palisades -118.73 34.02 -118.48 34.15 2025-01-06 2025-01-14
run lahaina   -156.70 20.86 -156.63 20.91 2023-08-07 2023-08-12
run jasper    -118.25 52.55 -117.75 52.95 2024-07-21 2024-08-10
