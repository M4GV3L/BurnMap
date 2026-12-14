# BurnMap: results

Mapping burn scars from Indonesia's 2026 fire season with Sentinel-2 and a pixel classifier trained on Indonesian fires. Student project, SDG 13 (Climate Action). All numbers below come from scripts in this repository; the source file is named under each table.

## Summary

- The app's classifier is now **trained on 45 Indonesian fires** (Gaveau et al. burned-area maps, 2019 and 2023), replacing an untrained starter model that over-mapped burning in Kalimantan by roughly 3×.
- On **2023 fires held out from training and model choice**, the trained model scores **F1 0.921 / IoU 0.854**. That compares with 0.728 / 0.572 for the starter and 0.895 / 0.810 for the best single dNBR threshold.
- On **visually interpreted 2019 reference points** it reaches **94.7% overall accuracy** (weighted). Among judged points it raised no false alarms: user's accuracy for *burned* is 1.000. That matches the published Gaveau Sentinel-2 map (94.2%) and beats the official KLHK map (84.9%) and NASA MODIS MCD64A1 (83.6%) on the same points.
- **2026 test box (Central Kalimantan):** the trained model maps **4,350 ha** burned; the starter mapped 12,362 ha. 93% of the trained model's burned area lies within 1 km of a VIIRS active fire, against 55% for the starter's.
- The browser app reproduces the Python model exactly (100% label agreement; max probability difference 2.2 × 10⁻¹⁶) and classifies 16 million pixels in 0.9 s.

## Method

1. **Imagery:**
   - Sentinel-2 Level-2A, 20 m, read directly in the browser from the public AWS archive.
   - For each of the two dates, a clear-sky composite takes each pixel from the nearest pass where it is clear. Clouds, shadow and cirrus are masked with the scene classification (buffered 40 m), and smoke with aerosol optical thickness > 0.6.
2. **Features per pixel:**
   - NBR = (NIR − SWIR2)/(NIR + SWIR2) and NBR2 = (SWIR1 − SWIR2)/(SWIR1 + SWIR2) on both dates.
   - The model uses dNBR (pre − post), post-fire NBR, pre-fire NBR and dNBR2.
3. **Classifier:**
   - Logistic regression, probability threshold 0.70, then a 3×3 majority filter.
   - Water is excluded. Pixels too cloudy or smoky to judge are reported separately, never counted as unburned.
4. **Training labels:**
   - Fire set: 45 burn scars of 100–20,000 ha from the Gaveau et al. annual maps, each dated with VIIRS active fires (before = first hotspot − 3 days, after = last hotspot + 7 days), and kept only if at least 70% clear in the composite.
   - Spread: 30 from 2019 and 15 from 2023, with at most 3 per year from outside the main fire provinces (Kalimantan, Sumatra, South Papua).
   - *Burned* = inside the mapped scar, eroded 60 m.
   - *Unburned* = the surrounding 2 km, excluding anything within 60 m of a burn that year or within 500 m of an active fire in the window.
5. **Model choice:**
   - Grouped 5-fold cross-validation by fire, on 2019 only.
   - Models compared: dNBR ≥ 0.10, the best single dNBR threshold, the starter, logistic regression, Random Forest and XGBoost. Tree models were limited to what runs in a browser (≤ ~3 MB, ~20 s for 16 M pixels).
   - The decision threshold was chosen on pooled out-of-fold F1.
   - Rule: the simplest model within 0.01 F1 and IoU of the best wins.
   - The choice was committed before the 2023 fires were used, once, as the test. The shipped model was then refit on all 45 fires.
6. **Scoring:** pixel precision, recall, F1 and IoU for *burned*, after the 3×3 filter, pooled over fires.

## Data

| Data | Use | Source |
|---|---|---|
| Sentinel-2 L2A (B8A, B11, B12, SCL, AOT) | features | Copernicus / ESA, COGs by Element 84 on AWS |
| Gaveau et al. annual burned area, 2019 and 2023 (~20 m) | training and test labels | Zenodo 19104282, CC BY 4.0 |
| 1,298 visually interpreted 2019 points | independent validation | Gaveau et al. 2021, ESSD 13:5353, Zenodo 4551243 |
| VIIRS 375 m active fires (S-NPP, NOAA-20; NRT after 2026-08-31) | fire dating, 2026 AOIs, plausibility | NASA FIRMS |
| MCD64A1 v6.1 burned area (500 m, monthly) | comparison | NASA LP DAAC via Microsoft Planetary Computer |
| Admin-1 boundaries | province names | Natural Earth |

Fire list: `report/fires_summary.csv`; map: `report/fires_overview.png`.

## 1. Cross-validation on 2019 fires (model choice)

30 fires; 219,129 burned and 2,111,417 unburned labelled pixels. Pooled over fires; best setting of each family.

| Model | Threshold | F1 | IoU | Precision | Recall | Mean per-fire F1 |
|---|---|---|---|---|---|---|
| dNBR ≥ 0.10 | dNBR 0.10 | 0.484 | 0.320 | 0.325 | 0.950 | 0.544 |
| Starter model | p 0.50 | 0.489 | 0.324 | 0.328 | 0.958 | 0.559 |
| Best dNBR threshold | dNBR ≈ 0.36 | 0.801 | 0.668 | 0.873 | 0.740 | 0.793 |
| Random Forest (25 trees, depth 8) | p 0.75 | 0.812 | 0.684 | 0.823 | 0.802 | 0.839 |
| XGBoost (50 trees, depth 3) | p 0.80 | 0.821 | 0.696 | 0.848 | 0.796 | 0.838 |
| **Logistic regression (C = 0.1)** | **p 0.70** | **0.824** | **0.701** | 0.828 | 0.820 | **0.863** |

- Larger tree models outside the browser budget scored no better: RF with 60 trees at depth 12 gave F1 0.810, and XGBoost with 300 trees at depth 6 gave 0.808.
- Adding preNBR2 and postNBR2 as features gained at most 0.001 F1, so they were not adopted.

Source: `report/metrics/cv_2019_summary.csv`, `cv_2019_all.json`, `cv_2019_summary_extra.csv`, `selection.json`.

## 2. Test on 2023 fires (run once)

15 fires; 188,125 burned and 1,231,970 unburned labelled pixels. Models fitted on 2019 with the settings chosen above.

| Model | F1 | IoU | Precision | Recall | Accuracy | Mean per-fire F1 | False-alarm area in 2 km ring |
|---|---|---|---|---|---|---|---|
| dNBR ≥ 0.10 | 0.740 | 0.587 | 0.595 | 0.978 | 0.909 | 0.735 | 5,018 ha |
| Starter model | 0.728 | 0.572 | 0.578 | 0.982 | 0.903 | 0.737 | 5,390 ha |
| Best dNBR threshold | 0.895 | 0.810 | 0.934 | 0.859 | 0.973 | 0.903 | 455 ha |
| Random Forest | 0.915 | 0.843 | 0.920 | 0.909 | 0.978 | 0.921 | 596 ha |
| XGBoost | 0.915 | 0.844 | 0.931 | 0.900 | 0.978 | 0.922 | 499 ha |
| **Logistic regression** | **0.921** | **0.854** | 0.910 | **0.932** | **0.979** | **0.928** | 691 ha |

- **Every model scores higher on 2023 than in 2019 CV**, the baselines included. So the 2023 fires are easier (cleaner, larger scars); this is not a sign that the model leaked test data.
- The ranking is the same in both years.

Source: `report/metrics/test_2023_summary.csv`, `test_2023_per_fire.csv`, `test_2023.json`.

## 3. Independent 2019 reference points

**Sampling:**
- YES points: all 353 that were visually interpreted as burned in 2019, minus 8 with no VIIRS hotspot within 1 km, leaving 345.
- Run window for YES points: first hotspot within 1 km − 3 days to the last + 7 days, at most 60 days.
- NO points: a random 300 of the 945 (seed 0), run 2019-07-31 → 2019-10-31.
- Footprint: each point was mapped with the full pipeline on a ±100 m box.

**Judged points:**
- 293 of the 639 that ran (164 YES, 129 NO).
- **346 (54%) were too cloudy or smoky on one of the dates**. 6 runs failed, for missing imagery or read errors.
- All four products are scored on the same 293 points.
- *Weighted* re-weights the subsampled NO points (× 945/300) to estimate accuracy over the full point set.

| Product | Overall accuracy | Weighted OA | User's accuracy (burned) | Weighted UA | Producer's accuracy (burned) |
|---|---|---|---|---|---|
| **BurnMap, trained model** | 0.898 | **0.947** | **1.000** | **1.000** | 0.817 |
| BurnMap, starter model | 0.891 | 0.872 | 0.888 | 0.716 | 0.921 |
| Gaveau et al. Sentinel-2 map | 0.901 | 0.942 | 0.986 | 0.956 | 0.835 |
| Official KLHK map | 0.720 | 0.849 | 0.977 | 0.930 | 0.512 |
| MODIS MCD64A1 | 0.703 | 0.836 | 0.964 | 0.894 | 0.488 |

- Only 1 judged point lies inside a 2019 training-fire area. Without it, the trained model scores the same: weighted OA 0.947, producer's accuracy 0.816.
- The starter's high producer's accuracy comes with many false alarms (weighted user's accuracy 0.716).

Source: `report/validation/reference_points_model.json` and `.csv`, `reference_points_starter-logreg-v1.json` and `.csv`.

## 4. Comparison with NASA MODIS MCD64A1

**Method:**
- Our 20 m map is aggregated to the 463 m MODIS grid: a cell is burned if ≥ 50% of its clear pixels are.
- MCD64A1 counts a cell as burned when its burn date falls between the run's dates.
- For 2019 and 2023 the Gaveau annual map is aggregated the same way, and both maps are scored against it.
- AOIs: the densest VIIRS hotspot cluster per province (0.4° × 0.4°, ~1,950 km²), chosen from FIRMS alone.
- **MCD64A1 has no September 2023 granules for Indonesia**, so the 2023 MODIS figures miss September burns.

| AOI (window) | Model | Ours, cells (ha) | MODIS (ha) | Agreement | IoU ours vs MODIS | F1 vs Gaveau: ours | F1 vs Gaveau: MODIS |
|---|---|---|---|---|---|---|---|
| Kalimantan Tengah 2019 (08-31 → 11-15) | starter | 55,425 | 18,289 | 0.777 | 0.274 | 0.537 | 0.625 |
| | **trained** | 24,857 | 18,289 | 0.890 | 0.352 | **0.708** | 0.625 |
| Sumatera Selatan 2019 (08-15 → 10-20) | starter | 29,279 | 12,665 | 0.855 | 0.396 | 0.800 | 0.624 |
| | **trained** | 22,325 | 12,665 | 0.889 | 0.434 | **0.897** | 0.624 |
| Kalimantan Barat 2019 (08-10 → 09-27) | starter | 47,225 | 24,922 | 0.801 | 0.411 | 0.612 | 0.631 |
| | **trained** | 23,097 | 24,922 | 0.884 | 0.463 | **0.835** | 0.631 |
| Sumatera Selatan 2023 (09-02 → 11-05)\* | starter | 70,408 | 11,076 | 0.650 | 0.141 | 0.494 | 0.311 |
| | **trained** | 35,483 | 11,076 | 0.818 | 0.186 | **0.713** | 0.311 |
| Kalimantan Tengah 2023 (08-26 → 10-17)\* | starter | 38,746 | 11,205 | 0.838 | 0.242 | 0.727 | 0.380 |
| | **trained** | 22,518 | 11,205 | 0.900 | 0.286 | **0.762** | 0.380 |

\* September 2023 missing from MCD64A1.

- In all five AOIs the trained model is closer to the Gaveau reference than MODIS is, and agrees better with MODIS than the starter does.
- MODIS maps less burned area than both 20 m maps. Its 500 m cells miss small and fragmented peat burns, as the reference-point producer's accuracy of 0.488 also shows.
- **Caveat:** these AOIs may contain some training fires, and Gaveau is the label source, so the "vs Gaveau" columns are not fully independent. They are agreement with that map, not accuracy.

**2026** (MCD64A1 runs through October 2026; no reference map):

| AOI | Model | Ours, cells (ha) | MODIS (ha) | Agreement | IoU |
|---|---|---|---|---|---|
| Central Kalimantan test box | starter / **trained** | 10,862 / 3,950 | 2,061 | 0.675 / 0.895 | 0.185 / 0.353 |
| Kalimantan Barat | starter / **trained** | 71,395 / 38,402 | 15,906 | 0.562 / 0.789 | 0.205 / 0.324 |
| Kalimantan Selatan | starter / **trained** | 34,517 / 6,762 | 3,542 | 0.686 / 0.944 | 0.094 / 0.294 |
| Kalimantan Tengah | starter / **trained** | 13,244 / 5,667 | 43 | 0.849 / 0.935 | 0.003 / 0.000 |
| Sumatera Selatan | starter / **trained** | 52,849 / 25,587 | 17,387 | 0.722 / 0.876 | 0.309 / 0.446 |

In the Kalimantan Tengah AOI, MCD64A1 marks almost nothing burned (43 ha). Yet 99% of the VIIRS hotspots on clear pixels there fall within 375 m of our mapped burns (section 5), so MODIS appears to miss these burns rather than our map inventing them.

Source: `report/validation/modis_comparison.csv` (from `report/runs/*/modis_comparison.json`), AOIs in `report/aois_2019_modis.json`, `report/aois_2023_modis.json`.

## 5. 2026 fire season

No ground truth exists for 2026, so these are qualitative and plausibility checks. Hotspots are VIIRS nominal/high confidence within the AOI and date window.
- *Hotspots hit* = the share of hotspots on clear pixels with a mapped burn within 375 m.
- *Burned near a hotspot* = the share of mapped burned area within 1 km of a hotspot.

| AOI (dates) | Area judged | Starter burned | **Trained burned** | Hotspots (on clear pixels) | Hotspots hit: starter / trained | Burned near a hotspot: starter / trained |
|---|---|---|---|---|---|---|
| Central Kalimantan test box (07-31 → 10-01) | 100% | 12,362 ha | **4,350 ha** | 473 (470) | 1.00 / 1.00 | 0.55 / **0.93** |
| Kalimantan Barat (08-29 → 10-29) | 58% | 47,102 ha | **24,781 ha** | 14,810 (6,733) | 1.00 / 0.98 | 0.77 / **0.97** |
| Kalimantan Selatan (07-23 → 10-24) | 28% | 20,152 ha | **4,796 ha** | 6,245 (2,168) | 0.92 / 0.73 | 0.70 / **0.93** |
| Kalimantan Tengah (08-17 → 10-12) | 22% | 5,853 ha | **2,640 ha** | 19,077 (2,640) | 1.00 / 0.99 | 0.79 / **1.00** |
| Sumatera Selatan (09-11 → 10-27) | 33% | 23,786 ha | **10,534 ha** | 15,384 (3,452) | 1.00 / 0.99 | 0.72 / **0.93** |

- The 2026 AOIs are boxes of ~1,970 km² where 2026 VIIRS hotspots cluster most densely in each province. Dates run from the 10th-percentile hotspot date − 3 days to the 90th percentile + 7 days.
- *Area judged* = 100% − obscured. In Kalimantan Tengah, 21.6% had no usable imagery at all.
- **Hectares are for the clear part only.** With 42–78% of these AOIs obscured by cloud or haze, the true burned area is larger.
- The trained model keeps almost all of the burns that coincide with active fires, and drops most of the starter's burned area far from any fire. The exception is **Kalimantan Selatan**: there the trained model hits 73% of clear-pixel hotspots against the starter's 92%, so it probably misses some low-severity burns.

Source: `report/firms_plausibility_2026.csv`, `report/runs/{testbox_2026,aoi2026_*}_{starter,trained}/`, AOIs in `report/aois_2026.json`.

**Figure:** `report/figures/testbox_2026_starter_vs_trained.png` shows the starter burn map, the trained burn map and dNBR for the test box. The starter marks the former Mega Rice Project canal grid and lightly dried peat as burned; the trained model follows the high-dNBR scars.

## 6. Outside the training region

The model was never fitted outside Indonesia. Results from headless runs at 20 m (`tools/run_outside.sh`):

| Fire | Starter | Trained | Official perimeter |
|---|---|---|---|
| Eaton, CA (Jan 2025) | 5,161 ha | 3,681 ha | 5,674 ha |
| Palisades, CA (Jan 2025) | 9,677 ha | 8,980 ha | 9,489 ha |
| Lahaina, HI (Aug 2023) | 985 ha | 559 ha | ~880 ha |
| Jasper, AB (Jul 2024) | 35,991 ha | 32,392 ha | ~32,700 ha |

- The trained model undercounts the urban fires (Eaton, Lahaina). It is close to the official figure for Palisades and Jasper.
- Official perimeters include unburned islands, so these are sanity checks only.

Source: `report/runs/outside_*/stats.json`.

## 7. In the browser

| Check | Result |
|---|---|
| Python ↔ browser parity, shipped model (8,000 feature vectors incl. threshold edge cases) | 100% label agreement, max \|Δp\| 2.2 × 10⁻¹⁶ |
| Same for synthetic Random Forest / XGBoost / logistic models | 100% labels; max \|Δp\| 3.3 × 10⁻¹⁶ / 1.2 × 10⁻⁷ / 2.2 × 10⁻¹⁶ |
| Full pipeline parity, 2026 test box, starter model | app 12,362 ha = Python 12,362 ha (area, water, severity classes identical) |
| Full app in headless Edge, trained model, test box | 4,349.96 ha = Python; no console errors |
| Same, South Kalimantan 2026 preset (8.3% smoke-masked, 64% cloud) | 4,795.84 ha = Python; smoke and cloud shares identical |
| Speed, 16 M pixels (Node v25) | trained model 0.9 s (budget ~20 s); RF 25 trees 15.5 s; XGBoost 40 trees 9.6 s |
| Model size | 668 bytes |

Source: `node --test tests/*.test.js`, `report/metrics/benchmark.txt`, `report/runs/testbox_2026_*`, `tools/smoke_app.py`.

## Figures

| File | Shows |
|---|---|
| `report/fires_overview.png` | the 45 labelled fires (2019 orange, 2023 green) |
| `report/figures/testbox_2026_starter_vs_trained.png` | 2026 test box: starter vs trained vs dNBR |
| `report/figures/app_smoke.png` | the app after running the test box with the trained model |
| `report/runs/*/quicklook.png` | burn map and dNBR for every run above |

## Limitations

- **Label circularity.** The Gaveau maps are themselves made from Sentinel-2 and Landsat, so the 2019 CV and 2023 test measure agreement with that map. The reference points are the more independent check, but they cover only 2019 and only the 46% of points that were clear.
- **Cloud and haze.** Indonesia's fire season is smoky and is followed by the wet season. 54% of reference points and 42–78% of the 2026 AOIs could not be judged. Obscured area is reported, not guessed.
- **Peat smouldering.** Below-ground peat fires can leave the surface vegetation little changed, so dNBR and the model can miss them (producer's accuracy 0.82 on the reference points).
- **Fading scars.** Ferns and grass regrow within weeks and lower dNBR, so late after-dates undercount.
- **Drying look-alikes.** Drought-browned vegetation, harvests and land clearing raise dNBR. The trained model removes most of these false alarms, but not all.
- **Coarser resolution on large areas.** Above ~6,400 km² the app runs at 40–160 m, which blurs small burns. The model was trained and validated at 20 m only.
- **2026 has no ground truth.** The 2026 numbers are plausibility checks against active fires and MODIS, not accuracy.
- **Outside Indonesia** the model undercounts some fires (section 6).

## Credits

- **Sentinel-2:** Copernicus Sentinel-2 data (ESA), Level-2A COGs hosted by Element 84 / AWS Open Data.
- **Gaveau et al. maps:** annual burned-area maps of Indonesia, Zenodo 10.5281/zenodo.19104282, CC BY 4.0.
- **Reference points:** Gaveau et al. (2021), *Earth System Science Data* 13:5353–5368, Zenodo 10.5281/zenodo.4551243.
- **Active fires:** NASA FIRMS VIIRS 375 m active fires.
- **MODIS:** MCD64A1 v6.1 (Giglio et al.), NASA LP DAAC, via Microsoft Planetary Computer.
- **Boundaries:** Natural Earth admin-1.
