# Progress

## Done

- **Phase 0 (setup):** branch `indonesia-model`; `.gitignore` covers `.env`, `data/`, archives, rasters, caches, logs and venvs; Python 3.12 venv in `.venv`; Node v25.7.0 available; `CLAUDE.md` and this file written; `test-pushing.txt` deleted.
- **Pre-Phase 1:** preset "Central Kalimantan test box (2026)" added to `app.js`: bbox [114.79, −2.83, 114.93, −2.67], before 2026-07-31, after 2026-10-01. This bbox is the 2026 test AOI.

## Next

- Waiting on the team: run the new preset in the app with the starter model (default settings) and report burned ha. That number is the Phase 1 parity target (±3%).
- Phase 1: `train/pipeline.py` + `tools/run_aoi.py`, then the parity run on the test box.

## Key numbers

| What | Value | Source |
|---|---|---|
| 2026 test box, starter model, app | _pending: team to run preset_ | app run |

## Decisions

- **2026-12-14:** The earlier ~273 km² test run (12,443 ha) is not used as the parity target, and `report/inputs/test_2026_summary.json` is skipped (team instruction). Its AOI polygon isn't available, so the 2026 test AOI is redefined as the preset bbox above, and the parity target is a fresh app run on it.
- **2026-12-14:** Python 3.12 venv (3.14 is the system default, but 3.12 has the most reliable wheels for rasterio and xgboost).
- **2026-12-14:** The brief (`burnmap-claude-code-prompt.md`) stays untracked in the repo root.
