# Progress

## Done

- **Phase 0 (setup):** branch `indonesia-model`; `.gitignore` covers `.env`, `data/`, archives, rasters, caches, logs and venvs; Python 3.12 venv in `.venv`; Node v25.7.0 available; `CLAUDE.md` and this file written; `test-pushing.txt` deleted.
- **Pre-Phase 1:** preset "Central Kalimantan test box (2026)" added to `app.js`: bbox [114.79, −2.83, 114.93, −2.67], before 2026-07-31, after 2026-10-01. This bbox is the 2026 test AOI.

- **Phase 1 (headless runner, parity):** `train/pipeline.py` = Python twin of engine.js (tile search, scene listing, offset rule, grid + pixel-centre AOI fill, per-pass compositing with per-tile scene limits and claim/confirm, features, model, water, 3×3 majority, stats + severity). `train/train.py` now imports it. `tools/run_aoi.py` writes classes.tif, dnbr.tif, stats.json, quicklook.png. Starter model kept at `models/starter-logreg-v1.json`.
  - **Parity: PASS, exact.** Python 12,362 ha vs app 12,362 ha (+0.00%); area, water and all five severity classes identical. Output: `report/runs/testbox_2026_starter/stats.json`.
  - **Bug found and fixed in both pipelines:** AOT is a 60 m band, but engine.js (and the old train.py) read it with 20 m pixel coordinates, so the smoke mask looked at the wrong place (≈3× farther from the tile corner; zeros past the band's edge). Now sampled nearest-neighbour at the 20 m pixel centre in `readBand` (engine.js) and `read_band` (pipeline.py). On the test box no pixel exceeds AOT 0.6 under either read (`report/runs/testbox_2026_starter_legacy_aot/` = old read), so the app's 12,362 ha is unaffected.

- **Phase 2 (labelled fires):** 30 fires for 2019 (CV/selection, 17.8k ha) and 15 for 2023 (one-shot test, 13.6k ha), each ≥70% clear in the pre composite and FIRMS-dated. List: `report/fires_summary.csv`; map: `report/fires_overview.png` (`tools/fires_report.py`). Per-fire features cached in `data/cache/fires/`.
  - 2019: Kalimantan Selatan 8, Kalimantan Tengah 5, Kalimantan Barat 5, Riau 4, Jambi 3, Jawa Timur 3, Kalimantan Timur 1, Sumatera Selatan 1. Cloud/haze drops: 164; pipeline errors: 2.
  - 2023: Kalimantan Tengah 3, Kalimantan Selatan 3, Kalimantan Barat 2, one each in Kalimantan Timur, Sumatera Selatan, Riau, Papua Selatan, Sulawesi Tengah, Jawa Timur, Lampung. Cloud/haze drops: 10.

## Next

- Open check: confirm the engine.js AOT fix in the browser on an AOI that actually has smoke (compare with `tools/run_aoi.py`); and the team can reload the app and rerun the test box (expect 12,362 ha again).
- Phase 3: `train/train.py cv` → `select` → `test` (once) → `final`.

## Phase 2 data facts

- **Gaveau et al. annual maps** (Zenodo 19104282, CC BY 4.0), `IDN_BurnedAreaAnnual_{2019,2023}_TTM.tif`: EPSG:4326, 256,375 × 95,395 px, pixel 0.00017966° (~20 m), uint8, no nodata value set, values 0 (unburned), 1, 2+ (months detected burned), overviews 2–512, bounds 94.99–141.05°E, 11.03°S–6.10°N.
- **Reference points** (Zenodo 4551243): shapefile, EPSG:4326 (GCS WGS84), 1,298 points; fields `ID, Reference, C_SENTINEL, C_OFFICIAL, C_MCD64A1` (YES/NO, Yes/No) + numeric `SENTINEL, OFFICIAL, MCD64A1`. Note the field is `Reference`, not `REFERENCE`.
- **FIRMS availability** (checked 2026-12-14): VIIRS_SNPP_SP and VIIRS_NOAA20_SP to 2026-08-31; NRT from 2026-09-01 (SNPP_NRT to 2026-11-02, NOAA20/21_NRT to 2026-12-13). `BA_VIIRS` listed to 2026-09-01 (check for the 2026 NASA comparison).
- **FIRMS downloads**: Indonesia bbox, whole calendar year, SNPP + NOAA-20 SP: 943,365 detections (2019), 541,601 (2023). Cached in `data/firms/`.
- **Candidates** (`tools/build_fires.py scan`): 3,183 (2019), 2,345 (2023) value==1 patches of 100–20,000 ha with AOI ≤ 30×30 km in one UTM zone. **Dated**: 1,156 (2019; dropped 24 no hotspot, 2,003 span > 45 d), 877 (2023; 24 / 1,444).

- **MODIS MCD64A1 v6.1** (Planetary Computer `modis-64A1-061`, checked 2026-12-14): items exist through **2026-10** (so 2026 *is* covered, contrary to the brief's expectation), 463 m sinusoidal, assets `Burn_Date`, `First_Day`, `Last_Day`, `QA`. Collection-level signing returns 404 but item signing works. **September 2023 is missing for all of Indonesia** (no items), which limits the 2023 comparison.
- **FIRMS `BA_VIIRS`** returns the active-fire CSV header with no rows for a test query; not used.
- **Reference points used**: 345 of 353 YES (8 have no 2019 hotspot within 1 km) + random 300 of 945 NO (seed 0).

## Bugs found

- **AOT read (fixed, Phase 1)**: see above.
- **Zone-edge tile gap (fixed in engine.js and pipeline.py)**: the archive has no tiles for some partial MGRS columns at UTM zone edges (e.g. zone 50 has no "J" column), so AOIs in 114.0–114.3°E found no scenes ("No Sentinel-2 scenes…") in both pipelines. Now, within 1° of a zone edge, the neighbour zone's tile at the same latitude is also a candidate. engine.js reprojects it as before; Python uses one zone per AOI (`pick_zone`).

- **Malaysian fires labelled as Kalimantan (fixed, Phase 2)**: the Gaveau rasters also cover Sarawak/Sabah, and `province_of` fell back to the *nearest* Indonesian province with no distance limit, so 31 candidates in Malaysia (2019) were labelled "Kalimantan Timur/Barat". One (2019-007, Sarawak, April 2019) had been accepted. Now the fallback only applies within 0.2° (coastal points outside the generalised outline); anything farther is "Outside Indonesia" and skipped. `build_fires.py relabel` fixed the files in place, keeping ranks (cache keys use them). 2023 had none in its ranked list.

## Key numbers

| What | Value | Source |
|---|---|---|
| 2026 test box, starter model, app (**Phase 1 parity target**) | **12,362 ha** burned (45.1% of clear area); pass band ±3% = 11,991–12,733 ha | app run by team, 2026-12-14, default settings, screenshot |
| same run: details | area 27,553 ha · judged 27,439 ha · water 114 ha · 0.0% obscured · tiles 50MKB+50MKC · 20 m | same |
| same run: severity of burned px | high 965 · mod-high 1,720 · mod-low 2,249 · low 6,632 · below 0.10: 798 ha | same |

## Decisions

- **2026-12-14:** The earlier ~273 km² test run (12,443 ha) is not used as the parity target, and `report/inputs/test_2026_summary.json` is skipped (team instruction). Its AOI polygon isn't available, so the 2026 test AOI is redefined as the preset bbox above, and the parity target is a fresh app run on it.
- **2026-12-14:** Python 3.12 venv (3.14 is the system default, but 3.12 has the most reliable wheels for rasterio and xgboost).
- **2026-12-14:** The brief (`burnmap-claude-code-prompt.md`) stays untracked in the repo root (listed in `.git/info/exclude`).
- **2026-12-14:** Provinces from Natural Earth admin-1 (public domain, pre-2022 boundaries): "Papua Selatan (approx.)" = Papua south of 6°S; North Kalimantan is inside "Kalimantan Timur".
- **2026-12-14:** FIRMS hotspots fetched for whole calendar years (not just the season), so an early-year burn can't be dated by late-season hotspots.
- **2026-12-14:** Fire ranking = round-robin over (province × size class 100–500 / 500–2,000 / 2,000–20,000 ha), highest hotspot density first; extraction walks the ranking until 30 (2019) / 15 (2023) fires pass the 70%-clear check. Cloud/haze drops are recorded per fire in `data/cache/fires/*.drop.json`.
- **2026-12-14:** At most 3 fires per year from provinces outside the target list (Java, Lampung, Sulawesi…). Without the cap, East Java's clear skies let 7 of the first 19 accepted 2019 fires come from Java. 2019 ranking extended to 400 candidates (first 150 unchanged). 2023 list already had exactly 3.
- **2026-12-14 (team instruction):** when a step needs the team's input, push everything committed so far to `origin/indonesia-model` first, then ask.
- **2026-12-14:** Python runner is single-zone: if other-zone scenes touch an AOI that its own zone already covers, Python ignores them (the browser would mosaic them). Parity on the test box is unaffected (no other-zone scene touches it).
