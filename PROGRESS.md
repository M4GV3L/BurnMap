# Progress

## Done

- **Phase 0 (setup):** branch `indonesia-model`; `.gitignore` covers `.env`, `data/`, archives, rasters, caches, logs and venvs; Python 3.12 venv in `.venv`; Node v25.7.0 available; `CLAUDE.md` and this file written; `test-pushing.txt` deleted.
- **Pre-Phase 1:** preset "Central Kalimantan test box (2026)" added to `app.js`: bbox [114.79, −2.83, 114.93, −2.67], before 2026-07-31, after 2026-10-01. This bbox is the 2026 test AOI.

- **Phase 1 (headless runner, parity):** `train/pipeline.py` = Python twin of engine.js (tile search, scene listing, offset rule, grid + pixel-centre AOI fill, per-pass compositing with per-tile scene limits and claim/confirm, features, model, water, 3×3 majority, stats + severity). `train/train.py` now imports it. `tools/run_aoi.py` writes classes.tif, dnbr.tif, stats.json, quicklook.png. Starter model kept at `models/starter-logreg-v1.json`.
  - **Parity: PASS, exact.** Python 12,362 ha vs app 12,362 ha (+0.00%); area, water and all five severity classes identical. Output: `report/runs/testbox_2026_starter/stats.json`.
  - **Bug found and fixed in both pipelines:** AOT is a 60 m band, but engine.js (and the old train.py) read it with 20 m pixel coordinates, so the smoke mask looked at the wrong place (≈3× farther from the tile corner; zeros past the band's edge). Now sampled nearest-neighbour at the 20 m pixel centre in `readBand` (engine.js) and `read_band` (pipeline.py). On the test box no pixel exceeds AOT 0.6 under either read (`report/runs/testbox_2026_starter_legacy_aot/` = old read), so the app's 12,362 ha is unaffected.

## Next

- Open check: confirm the engine.js AOT fix in the browser on an AOI that actually has smoke (compare with `tools/run_aoi.py`); and the team can reload the app and rerun the test box (expect 12,362 ha again).
- Phase 2: download Gaveau 2019/2023 rasters + reference points; candidate fires; FIRMS dating.

## Key numbers

| What | Value | Source |
|---|---|---|
| 2026 test box, starter model, app (**Phase 1 parity target**) | **12,362 ha** burned (45.1% of clear area); pass band ±3% = 11,991–12,733 ha | app run by team, 2026-12-14, default settings, screenshot |
| same run: details | area 27,553 ha · judged 27,439 ha · water 114 ha · 0.0% obscured · tiles 50MKB+50MKC · 20 m | same |
| same run: severity of burned px | high 965 · mod-high 1,720 · mod-low 2,249 · low 6,632 · below 0.10: 798 ha | same |

## Decisions

- **2026-12-14:** The earlier ~273 km² test run (12,443 ha) is not used as the parity target, and `report/inputs/test_2026_summary.json` is skipped (team instruction). Its AOI polygon isn't available, so the 2026 test AOI is redefined as the preset bbox above, and the parity target is a fresh app run on it.
- **2026-12-14:** Python 3.12 venv (3.14 is the system default, but 3.12 has the most reliable wheels for rasterio and xgboost).
- **2026-12-14:** The brief (`burnmap-claude-code-prompt.md`) stays untracked in the repo root.
