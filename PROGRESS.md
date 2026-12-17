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
- **Phase 3 (training):** 2019 grouped 5-fold CV (30 fires, 219k burned + 2.11M unburned labelled px), probability threshold chosen on pooled out-of-fold smoothed F1. **Selected logistic regression** (C = 0.1, threshold 0.70): pooled CV F1 0.824 / IoU 0.701 vs best dNBR threshold 0.801 / 0.668 (+0.023 F1). RF (25 trees, depth 8) 0.812, XGBoost (50 trees, depth 3) 0.821; the over-budget references (RF 60×d12: 0.810, XGB 300×d6: 0.808) are no better. Extra features preNBR2/postNBR2 gain ≤ 0.001 F1 (`cv_2019_*_extra`): not adopted, engine.js unchanged. CV + selection committed (6de189e) before the 2023 test.
  - **One-shot 2023 test** (15 fires): logreg F1 0.921 / IoU 0.854 (P 0.910, R 0.932); best dNBR threshold 0.895 / 0.810; starter 0.728 / 0.572; dNBR 0.10 0.740 / 0.587; RF 0.915 / 0.843; XGB 0.915 / 0.844. 2023 scores are higher than CV for every model, including the baselines, so the 2023 fires are easier (larger, cleaner scars), not a sign of leakage.
  - **Final model** retrained on 2019 + 2023 → `model.json` / `model.js` / `models/idn-logreg-v1.json` (668 bytes). Export check max |Δp| = 0.
- **Phase 4 (browser parity):** RF/XGB evaluators were built and tested (synthetic fixtures) even though logreg shipped. `node --test tests/*.test.js`: 7/7 pass; shipped model 8,000 vectors, 100% label agreement, max |Δp| 2.2e-16. Benchmark (`report/metrics/benchmark.txt`): shipped model 16M px in 0.9 s; RF 25 trees 15.5 s; XGB 40 trees 9.6 s.

- **Phase 5 (validation, 2026):** all tables in `report/RESULTS.md`.
  - Reference points (`tools/validate_points.py`): 345 YES (8 without a hotspot excluded) + 300 random NO; 293 judged, 346 obscured (54%), 6 errors. Trained weighted OA 0.947, UA 1.000, PA 0.817; starter 0.872 / 0.716 / 0.921; Gaveau 0.942; KLHK 0.849; MCD64A1 0.836. 1 judged point inside a 2019 training-fire AOI; excluding it changes nothing (0.947).
  - MCD64A1 (`tools/run_modis_aois.sh`, `compare_modis.py`, `modis_summary.py`): 3 AOIs 2019 + 2 AOIs 2023 (Sept 2023 missing in MCD64A1) + 2026 test box and 4 AOIs. Trained map closer to Gaveau than MODIS in all 5 (F1 0.71–0.90 vs 0.31–0.63).
  - 2026: test box trained 4,350 ha (starter 12,362); 4 hotspot-cluster AOIs (`report/aois_2026.json`). FIRMS plausibility (`tools/firms_plausibility.py`): trained burned area within 1 km of a hotspot 93–100% (starter 55–79%); clear-pixel hotspots hit 98–100% except Kalimantan Selatan 73% (starter 92%). Side-by-side figure `report/figures/testbox_2026_starter_vs_trained.png`.
  - Outside the training region (`tools/run_outside.sh`): trained model undercounts Eaton (3,681 vs 5,674 ha) and Lahaina (559 vs ~880); close on Palisades and Jasper.
- **Phase 6:** presets grouped (Indonesia 2026 / Indonesia 2019 & 2023 / outside the training region), 4 new 2026 presets; BurnMap in title, header, package.json, download names; README rewritten; `report/RESULTS.md`; `tools/get_data.sh`.
- **Phase 7:** `node --test tests/*.test.js` 7/7; `run_aoi.py --expect-ha` passes for starter (12,362) and trained (4,350); headless Edge (`tools/smoke_app.py`, Playwright installed in `.venv` only) runs the test box preset: 4,349.96 ha, no console errors (`report/figures/app_smoke.png`). AOT/smoke fix confirmed in the browser: South Kalimantan 2026 preset (8.29% smoke-masked) gives 4,795.84 ha, smoke 8.294%, cloud 64.03%, identical to Python (`report/figures/app_smoke_kalsel.png`).

## Version 1.1 (branch `indonesia-model-1.1`, from `indonesia-model`)

Team request (2026-12-17): less "AI-looking" UI in the style of JACC / Harvard Health pages, plus before/after imagery layers, saved preset results and tab-title progress. No change to the model or to any reported number.
- **Redesign:** light publication style: navy masthead with Map / Method & results / Data & credits, serif headings, crimson kickers, square buttons, results written as a lead paragraph with Figure/Table captions. Google Fonts dropped (system fonts), so the site has no third-party font requests.
- **`method.html`:** method, accuracy tables and limitations for general readers; numbers copied from `report/RESULTS.md`.
- **Before/After layers:** `engine.js` `composite()` keeps a display-only false-colour RGB (R = B12, G = B8A, B = B12 soft stretch); `renderLayer` draws `pre`/`post`. Classification untouched: node tests 7/7, live test box still 4,349.96 ha.
- **Saved results:** `tools/make_saved.py` runs every preset in headless Edge and stores numbers + rendered layers in `presets/`. Picking a preset shows its saved result instantly (0.06 s, also from `file://`) when model and settings match; GeoTIFF downloads need a live run.
- **Network retries (bug found while saving presets):** engine.js had no retries. A timed-out scene description was silently skipped (the run went on with one scene fewer), and a failed image read failed the whole run (West Kalimantan preset: geotiff.js `TypeError … 'offset'`). Now `fetchText`, `readBand` and the offset check retry 3 times with backoff (as `pipeline.py` already did: 3 tries plus GDAL's 4). Anything still skipped is counted in `result.skipped`, logged, and shown as a warning under the result. `make_saved.py` only saves runs with nothing skipped (up to 3 attempts).
- **geotiff.js 2.1.3 bug (patched in `lib/geotiff.js`, noted in `lib/LICENSES.md`):** `BlockedSource.readSliceData` asked for one block too many when a byte range ended exactly on a 64 KB boundary, failing the read with `Cannot read properties of undefined (reading 'offset')`. Deterministic for particular files: it broke the West Kalimantan 2026 preset (2026-08-18 scenes) in every attempt. One-character fix (`floor((r-1)/blockSize)`); a run that succeeded before can't change. After the fix the browser gives 24,781 ha there, equal to Python (`report/runs/aoi2026_kalimantan_barat_trained`).
- **Saved results (all 12 presets, 24 MB in `presets/`):** test box 4,349.96 · Central Kalimantan 2026 2,640.12 · West Kalimantan 2026 24,781.48 · South Kalimantan 2026 4,795.84 · South Sumatra 2026 10,533.52 · Ogan Komering Ilir 2023 19,198.40 · Central Kalimantan 2019 (160 m) 351,369.80 · Eaton 3,681.08 · Palisades 8,980.00 · Lahaina 559.32 · Jasper 32,391.60 · Park Fire 149,213.40 ha. Every preset that has a Python run matches it.
- **Checks:** node tests 7/7; `tools/smoke_app.py` (saved result shown, then a live run) 4,349.96 ha, no console errors (`report/figures/app_smoke.png`, new look).
- **Dark mode + sticky header (team request 2026-12-17):** `[data-theme="dark"]` token overrides in style.css; an inline snippet in each page's `<head>` picks the theme before first paint (saved choice, else system setting), and `theme.js` wires the header toggle. The masthead is sticky on the Method page and on phones (on the desktop map page it never scrolls anyway). Checked in headless Edge: system dark → dark, toggle → light and saved, no console errors; smoke test still 4,349.96 ha.
- **Phone layout fixes (checked at 390×844, touch, headless Edge):** the result zoom used the desktop padding (370 px for the layer panel) and zoomed in to "map data not available"; phones now get a small margin. The layer panel sits as a block under the map instead of covering it. Method-page tables scroll sideways instead of squashing columns. No horizontal page overflow, no console errors. Drawing a box with a finger is not tested on a real phone.
- **Tab title / notification:** progress % in the title while running; "Done: N ha" if the tab is in the background; optional browser notification (https/localhost only).

## Next

- Push `indonesia-model` and open a PR when the team says so; then `indonesia-model-1.1`.
- Optional (brief): precomputed FIRMS hotspot GeoJSON layer for the presets.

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

- **`run_aoi.py --expect-ha` crashed writing stats.json** (numpy bool not JSON serialisable) once `burnedHa` became a numpy float; fixed with explicit casts.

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
