# BurnMap: notes for Claude Code

Student project (Mata Kuliah AI, SDG 13). Maps burn scars from Indonesia's 2026 fire season with Sentinel-2 and a trained pixel classifier, validated against Gaveau et al. burned-area maps, reference points, NASA FIRMS and MODIS MCD64A1.

- **The brief** is `burnmap-claude-code-prompt.md` (untracked, in the repo root). Re-read it when resuming.
- **Progress, key numbers and decisions** live in `PROGRESS.md`. Keep it current.
- **Branch:** `indonesia-model`. Commit after each phase. Never push or open a PR without asking.

## Architecture

| File | Role |
|---|---|
| `index.html`, `style.css`, `app.js` | Static Leaflet UI: presets, drawing, model loader, results, exports |
| `engine.js` | Browser pipeline: AOI → MGRS tiles → scene listing from `sentinel-cogs` → clear-sky composite → NBR/NBR2 → features → model → water exclusion → 3×3 majority → stats/exports |
| `model.json` / `model.js` | Shipped model (`model.js` = `window.BURNSCAN_MODEL = …`, so `file://` works) |
| `train/pipeline.py` | Python twin of engine.js (discovery, grid, compositing, features, model, majority, stats). 20 m, one UTM zone |
| `train/train.py` | Training/evaluation; imports `pipeline.py` |
| `tools/run_aoi.py` | Headless run: AOI + dates + model → classes.tif, dnbr.tif, stats.json, quicklook.png; `--expect-ha` parity check |
| `models/` | Model archive (`starter-logreg-v1.json` = the original starter) |
| `lib/` | Bundled Leaflet, Leaflet.draw, geotiff.js, proj4, mgrs. No CDN, no build step |

Features (order matters): `dNBR, postNBR, preNBR, dNBR2`. NBR = (B8A−B12)/(B8A+B12), NBR2 = (B11−B12)/(B11+B12), d* = pre − post.

## Invariants

1. **engine.js and train.py stay in sync.** Masking (SCL 3/8/9/10 + 2 px buffer, snow 11, AOT > 0.6, nodata 0/saturated 1), compositing (nearest clear date, ≤ 4 scenes/tile, 20-day windows), reflectance offset rule, features, model evaluation and the 3×3 majority filter must match. Any change goes into both and is covered by a parity test.
2. **Static site.** No server, no API keys in client code, must work from `file://`, GitHub Pages and Vercel.
3. **No secrets or bulk data in git.** `.env` holds `FIRMS_MAP_KEY`. Raw downloads and caches go in `data/` (gitignored); small results (CSV/JSON/PNG) go in `report/` and are committed.
4. **Never invent numbers.** Every reported number comes from a script whose output is saved under `report/`.
5. **No tuning on test data.** 2019 fires = CV/selection; 2023 fires = one-shot test; 2026 = qualitative + FIRMS plausibility only.

## How to run

```bash
# web app
python -m http.server 8000          # then open http://localhost:8000 (or double-click index.html)

# Python env (Windows, Python 3.12 venv in .venv)
py -3.12 -m venv .venv
.venv/Scripts/python -m pip install -r train/requirements.txt
.venv/Scripts/python train/train.py perimeters.geojson

# headless run / parity check on the 2026 test box (app: 12,362 ha with the starter model)
.venv/Scripts/python tools/run_aoi.py --bbox 114.79 -2.83 114.93 -2.67 --before 2026-07-31 --after 2026-10-01 \
    --model models/starter-logreg-v1.json --out report/runs/testbox_2026_starter --expect-ha 12362
```

Gotcha: AOT is 60 m while SCL/B8A/B11/B12 are 20 m. Both pipelines sample coarser bands at the 20 m pixel centre.

Node (v25 here) is used only for tests (`node --test`), with no npm dependencies.

## Long jobs

Run downloads, extraction and CV in the background with a log under `data/` (or `*.log`, gitignored). Make them resumable (per-item caches).
