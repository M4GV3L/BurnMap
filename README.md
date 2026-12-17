# BurnMap

Map burn scars from Sentinel-2 imagery, entirely in your browser: no account, API key or server. The shipped classifier is **trained on Indonesian fires** (Gaveau et al. burned-area maps, 2019 and 2023) for mapping Indonesia's 2026 fire season. Student project for SDG 13 (Climate Action).

1. **Pick the area**: draw a box or polygon, or choose a known fire
2. **Enter the before date**
3. **Enter the after date**
4. The app pulls Sentinel-2 L2A scenes near each date from the public AWS archive and **masks clouds, cloud shadow, cirrus, snow and smoke**
5. It computes **NBR** for each date and **dNBR = NBR(before) − NBR(after)**
6. A **trained classifier** labels each 20 m pixel *burned* or *unburned*
7. You get the **burn map**, **hectares burned**, and **how much of the area was too cloudy or smoky to judge**

## Run it

```bash
cd BurnMap
python3 -m http.server 8000
```

Then open http://localhost:8000. You can also just double-click `index.html`; all libraries are bundled in `lib/`, so no CDN is needed.

The map opens centred on Indonesia. Pick a preset (for example *Central Kalimantan test box (2026)*): its **saved result** opens instantly. Press **Run live** to download the imagery again, or draw your own area and press **Map burned area**. Presets are grouped: Indonesia 2026 (no ground truth), Indonesia 2019 & 2023, and fires outside the training region (US / Canada). A live run takes from under a minute to several minutes for large areas; while it runs, the tab title shows the progress, and the app can send a notification when it's done.

**Light and dark mode:** follows your system setting; the button in the header switches it and remembers the choice. The header stays at the top while you scroll.

**Map layers:** the burn map, dNBR, clouds/smoke, and the **Before** and **After** Sentinel-2 images in infrared false colour (green = healthy vegetation, red-brown = freshly burned), so you can check why land was called burned. **Method & results** (`method.html`) explains the method and accuracy for a general reader.

**Saved results** (`presets/`) are produced by the app itself in headless Edge (`python tools/make_saved.py`, needs Playwright), so they equal a live run exactly. The app only offers one while the model and advanced settings match. Rerun the script after changing the model, `engine.js` or a preset.

### Deploy (Vercel, Netlify, GitHub Pages…)

It's a static site: no build step. `vercel.json` tells Vercel to skip install/build and serve the folder as-is; on other hosts, publish the repository root.

## How it works

| Step | Detail |
|---|---|
| Scene discovery | Lists `s3://sentinel-cogs` (Element 84 Earth Search COGs) directly by MGRS tile and month. Needs no STAC API. |
| Search windows | *Before*: scenes from N days before the before-date up to that date. *After*: scenes from the after-date up to N days later. N is 20 by default. This keeps pre-fire imagery strictly pre-fire. |
| Compositing | For each date, scenes are taken closest-first. Each pixel comes from the nearest scene where it is clear, so a cloudy closest scene gets back-filled by the next one (up to 4 scenes per tile). |
| Cloud mask | Sen2Cor SCL classes 3 (shadow), 8/9 (cloud), 10 (cirrus), dilated 2 px (40 m). Class 11 (snow) is also masked. |
| Smoke mask | Aerosol optical thickness (AOT, 550 nm) > 0.6. Dense smoke is usually also caught as cloud by SCL. |
| Bands | B8A (NIR), B11 (SWIR1), B12 (SWIR2) and SCL at native 20 m; AOT (60 m) is sampled at each 20 m pixel centre. |
| Multi-tile | All tiles under the area are mosaicked. Same-zone tiles at 20 m are exact pixel copies. Tiles in another UTM zone or hemisphere (e.g. across the equator in Indonesia) are reprojected (nearest neighbour) into one grid in the UTM zone of the area's centre. |
| Resolution | 20 m up to ~6,400 km². Larger areas run on Sentinel-2's built-in overviews: 40 m (≤ ~25,000 km²), 80 m (≤ ~100,000 km²), 160 m (up to the 200,000 km² cap). This keeps the browser under ~16 M pixels. The cloud-class overviews are nearest-neighbour sampled, so class codes stay valid. |
| Features | `dNBR`, `postNBR`, `preNBR`, `dNBR2` (NBR2 = (B11−B12)/(B11+B12)) |
| Classifier | `model.json`: logistic regression trained on Indonesian fires (the app also runs Random Forest and gradient-boosted-tree JSON models), then an optional 3×3 majority filter |
| Water | Pixels classed water on either date are excluded, not counted as unburned |

**Outputs:** burned ha and acres, % of the area obscured (split into cloud, smoke and other), a burn map, a dNBR severity map, a cloud/smoke mask layer, GeoTIFF exports (class raster and float dNBR, in the tile's UTM CRS), and a JSON summary with the scenes used.

Class codes in the exported GeoTIFF: `0` outside area · `1` unburned · `2` burned · `3` cloud/shadow · `4` smoke/haze · `5` no usable imagery · `6` water · `7` snow/ice

## The model

`model.json` (`models/idn-logreg-v1.json`) is a **logistic regression on four features** (`dNBR, postNBR, preNBR, dNBR2`) with probability threshold 0.70, trained on Indonesian burns. The original hand-set starter model is kept at `models/starter-logreg-v1.json` and can be loaded under *Advanced → Model*.

**Training data.** 45 fires (100–20,000 ha) taken from the Gaveau et al. annual burned-area maps: 30 from 2019 and 15 from 2023, in Kalimantan, Sumatra, Papua, Java and Sulawesi, each dated with NASA FIRMS VIIRS hotspots (before = first hotspot − 3 days, after = last + 7 days) and at least 70% clear in the Sentinel-2 composite. Labels: *burned* = inside the mapped scar (eroded 60 m); *unburned* = the surrounding 2 km, minus anything within 60 m of any burn that year or within 500 m of a hotspot in the window. Features come from the exact browser pipeline (`train/pipeline.py` is its Python twin, checked to the hectare against the app).

**Model choice.** Grouped 5-fold cross-validation by fire on the 2019 fires only (`train/train.py cv`), comparing dNBR ≥ 0.10, the best single dNBR threshold, the starter, logistic regression, Random Forest and XGBoost. Scores are pixel F1/IoU after the 3×3 majority filter, pooled over fires. The 2023 fires were used once, after the choice was committed.

| Model | 2019 CV F1 | 2019 CV IoU | **2023 test F1** | **2023 test IoU** | 2023 precision | 2023 recall |
|---|---|---|---|---|---|---|
| dNBR ≥ 0.10 (USGS low severity) | 0.484 | 0.320 | 0.740 | 0.587 | 0.595 | 0.978 |
| Starter model (untrained) | 0.489 | 0.324 | 0.728 | 0.572 | 0.578 | 0.982 |
| Best dNBR threshold (≈0.36) | 0.801 | 0.668 | 0.895 | 0.810 | 0.934 | 0.859 |
| Random Forest (25 trees) | 0.812 | 0.684 | 0.915 | 0.843 | 0.920 | 0.909 |
| XGBoost (50 trees) | 0.821 | 0.696 | 0.915 | 0.844 | 0.931 | 0.900 |
| **Logistic regression (shipped)** | **0.824** | **0.701** | **0.921** | **0.854** | 0.910 | 0.932 |

The starter maps nearly every burned pixel but about as many unburned ones (precision 0.33 in CV): in Kalimantan it reads dried peat, canals and cleared land as burned. The tree models were no better than logistic regression, so the smallest and fastest model ships (668 bytes; 16 M pixels in 0.9 s in Node). Full tables, reference-point and MODIS comparisons: [`report/RESULTS.md`](report/RESULTS.md).

**2026.** On the Central Kalimantan test box (2026-07-31 → 2026-10-01) the trained model maps **4,350 ha** burned versus 12,362 ha for the starter; 93% of its burned area lies within 1 km of a VIIRS hotspot (starter: 55%). There is no ground truth for 2026, so these are plausibility checks, not accuracy.

### Outside the training region

The model was never fitted outside Indonesia. On the US/Canada presets (headless runs at 20 m, `tools/run_outside.sh`) it is more conservative than the starter:

| Fire | Starter | Trained (Indonesia) | Official perimeter |
|---|---|---|---|
| Eaton, CA (Jan 2025) | 5,161 ha | 3,681 ha | 5,674 ha |
| Palisades, CA (Jan 2025) | 9,677 ha | 8,980 ha | 9,489 ha |
| Lahaina, HI (Aug 2023) | 985 ha | 559 ha | ~880 ha |
| Jasper, AB (Jul 2024) | 35,991 ha | 32,392 ha | ~32,700 ha |

Official numbers are perimeter areas, which include unburned islands, so this is a sanity check rather than an accuracy score. The trained model undercounts the two urban fires (Eaton, Lahaina), where burned buildings look little like burned peat or forest. For fires outside Indonesia, the starter model may be the better choice.

### Retrain it

```bash
python -m venv .venv && .venv/Scripts/python -m pip install -r train/requirements.txt   # Python 3.12
tools/get_data.sh                                     # Gaveau maps, reference points, admin boundaries
echo FIRMS_MAP_KEY=your_key > .env                    # free key: https://firms.modaps.eosdis.nasa.gov/api/map_key/
python tools/build_fires.py scan --year 2019          # candidate burn patches (and --year 2023)
python tools/build_fires.py date --year 2019 --n 400  # FIRMS dating + ranking (2023: --n 90)
python train/extract.py --year 2019 --target 30       # Sentinel-2 features per fire (2023: --target 15); slow, resumable
python train/train.py cv && python train/train.py select
python train/train.py test                            # once: the 2023 test
python train/train.py final                           # writes model.json, model.js, models/idn-<kind>-v1.json
node --test tests/*.test.js                           # browser evaluator matches Python
```

Score any model JSON on a year's fires: `python train/train.py evaluate --model models/starter-logreg-v1.json --year 2023`. Run any area headlessly: `python tools/run_aoi.py --bbox W S E N --before YYYY-MM-DD --after YYYY-MM-DD --model model.json --out report/runs/<name>`.

## Known limitations

- **Labels come from another satellite map.** The Gaveau et al. maps are themselves made from Sentinel-2/Landsat, so scores measure agreement with that map, not with the ground. The visually interpreted reference points (`report/RESULTS.md`) are the more independent check.
- **Cloud and haze.** Indonesia's fire season is smoky and the wet season follows it: in our 2026 hotspot-cluster runs, 42–78% of the area could not be judged. Obscured area is reported, never counted as unburned.
- **Peat smouldering** burns below the surface and can leave little change in the canopy, so dNBR (and the model) can miss it.
- **Fading scars.** Fast regrowth (ferns, grass) lowers dNBR within weeks; keep the after-date close to the end of the fires.
- **Drying look-alikes.** Drought-browned vegetation, harvests and land clearing between the dates raise dNBR. The trained model cuts most of these false alarms but not all.
- **Coarser resolution on large areas.** Over ~6,400 km² the app runs at 40–160 m, which blurs small burns and edges; the model was trained at 20 m.
- **Area cap** is 200,000 km².
- The **smoke mask** relies on Sen2Cor's AOT retrieval and cloud classes. Thin smoke can slip through, mostly on the *after* date during an active fire.
- **Earth Search metadata quirk**, handled automatically: the archive lists a −0.1 reflectance offset for processing baseline ≥ 04.00, even when it has already removed it. Some early Sentinel-2C scenes are also flagged as *not* removed when it was. BurnMap checks every such scene against its own pixels before applying the offset, and logs when it overrides the metadata.

## Files

```
index.html, style.css, app.js   UI (Leaflet map, presets, drawing, results)
method.html                     method & results page for general readers
theme.js                        light/dark toggle (the page <head> sets the theme before first paint)
presets/                        saved preset results (tools/make_saved.py)
engine.js                       pipeline: discovery, masking, compositing, NBR, model, GeoTIFF export
model.json / model.js           shipped classifier (model.js = same data, loadable from file://)
models/                         model archive (starter + trained)
train/pipeline.py               Python twin of engine.js
train/extract.py, train.py      per-fire features; CV, selection, test, final model
tools/                          fire set (build_fires), FIRMS, headless runs, validation, figures
tests/                          Node parity tests (Python vs browser evaluator) and benchmark
report/                         metrics, validation, figures, RESULTS.md
lib/                            Leaflet, Leaflet.draw, geotiff.js, proj4, mgrs (licenses in lib/LICENSES.md)
```

## Data credits

- **Imagery:** Copernicus Sentinel-2 data (ESA), Level-2A COGs hosted by Element 84 / AWS Open Data (`sentinel-cogs`).
- **Burned-area labels:** Gaveau, D. L. A. et al., annual burned-area maps of Indonesia, Zenodo 10.5281/zenodo.19104282, CC BY 4.0.
- **Reference points:** Gaveau, D. L. A. et al. (2021), *Earth System Science Data* 13:5353–5368, Zenodo 10.5281/zenodo.4551243.
- **Active fires:** NASA FIRMS, VIIRS 375 m (S-NPP, NOAA-20, NOAA-21) active fire products.
- **MODIS burned area:** MCD64A1 v6.1 (Giglio et al.), NASA LP DAAC, accessed via Microsoft Planetary Computer.
- **Province boundaries:** Natural Earth admin-1 (public domain).
