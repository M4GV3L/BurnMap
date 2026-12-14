#!/usr/bin/env python3
"""
FIRMS plausibility of 2026 burn maps (Phase 5). No ground truth exists for 2026, so this only asks
whether mapped burns and VIIRS active fires line up.

  python tools/firms_plausibility.py report/runs/<run> [...]    # -> <run>/firms_plausibility.json
                                                                 #    + report/firms_plausibility_2026.csv

Hotspots: VIIRS 375 m, nominal/high confidence, inside the AOI and between the run's before and after
dates; SNPP + NOAA-20 standard processing to 2026-08-31, NRT from 2026-09-01.
- hotspot_hit_375m: share of hotspots with a mapped burned pixel within 375 m. Reported over all
  hotspots in the AOI and over those whose own pixel was judged (clear: burned or unburned), since
  burns under cloud can't be mapped.
- burned_within_1km: share of mapped burned area within 1 km of a hotspot.
"""
import csv
import datetime as dt
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import rasterio
from pyproj import Transformer
from scipy import ndimage

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import firms  # noqa: E402

SP_END = dt.date(2026, 8, 31)


def hotspots_2026(bbox, start, end):
    parts = []
    if start <= SP_END:
        parts += [firms.fetch(s, firms.INDONESIA, max(start, dt.date(2026, 6, 1)), min(end, SP_END), quiet=True)
                  for s in firms.SP_SOURCES]
    if end > SP_END:
        parts += [firms.fetch(s, firms.INDONESIA, max(start, SP_END + dt.timedelta(days=1)), min(end, dt.date(2026, 12, 13)),
                              quiet=True) for s in ("VIIRS_NOAA20_NRT", "VIIRS_SNPP_NRT")]
    hs = pd.concat(parts, ignore_index=True)
    w, s, e, n = bbox
    hs = hs[(hs.longitude >= w) & (hs.longitude <= e) & (hs.latitude >= s) & (hs.latitude <= n)
            & (hs.acq_date >= start) & (hs.acq_date <= end)]
    if "confidence" in hs:
        hs = hs[hs.confidence.astype(str).str.lower().str[0] != "l"]
    return hs


def check(run):
    st = json.loads((run / "stats.json").read_text())
    before, after = dt.date.fromisoformat(st["before"]), dt.date.fromisoformat(st["after"])
    ring = st["aoi"]["coordinates"][0]
    bbox = [min(p[0] for p in ring), min(p[1] for p in ring), max(p[0] for p in ring), max(p[1] for p in ring)]
    with rasterio.open(run / "classes.tif") as ds:
        cls, tr, crs = ds.read(1), ds.transform, ds.crs
    res = tr.a
    burned = cls == 2
    judged = (cls == 1) | (cls == 2)
    hs = hotspots_2026(bbox, before, after)
    x, y = Transformer.from_crs("EPSG:4326", crs, always_xy=True).transform(hs.longitude.values, hs.latitude.values)
    r = np.floor((np.asarray(y) - tr.f) / tr.e).astype(int)
    c = np.floor((np.asarray(x) - tr.c) / tr.a).astype(int)
    ok = (r >= 0) & (r < cls.shape[0]) & (c >= 0) & (c < cls.shape[1])
    r, c = r[ok], c[ok]
    inside = cls[r, c] != 0
    r, c = r[inside], c[inside]
    # distance (m) from every pixel to the nearest burned pixel, and to the nearest hotspot pixel
    d_burn = ndimage.distance_transform_edt(~burned) * res
    hot = np.zeros_like(burned)
    hot[r, c] = True
    d_hot = ndimage.distance_transform_edt(~hot) * res if hot.any() else np.full(cls.shape, np.inf)
    hit = d_burn[r, c] <= 375
    on_judged = judged[r, c]
    out = dict(run=run.name, before=st["before"], after=st["after"], burned_ha=st["stats"]["burnedHa"],
               obscured_pct=st["stats"]["obscuredPct"], hotspots_in_aoi=int(len(r)),
               hotspots_on_judged=int(on_judged.sum()),
               hotspot_hit_375m_all=float(hit.mean()) if len(r) else None,
               hotspot_hit_375m_judged=float(hit[on_judged].mean()) if on_judged.any() else None,
               burned_within_1km=float((d_hot[burned] <= 1000).mean()) if burned.any() else None)
    (run / "firms_plausibility.json").write_text(json.dumps(out, indent=1) + "\n")
    return out


def main():
    rows = [check(Path(p)) for p in sys.argv[1:]]
    out = ROOT / "report" / "firms_plausibility_2026.csv"
    with open(out, "w", newline="") as fh:
        w = csv.DictWriter(fh, list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    for r in rows:
        print(f"{r['run']:40s} burned {r['burned_ha']:8,.0f} ha  hotspots {r['hotspots_in_aoi']:6d} "
              f"(judged {r['hotspots_on_judged']:6d})  hit≤375m all {r['hotspot_hit_375m_all']:.2f} "
              f"judged {r['hotspot_hit_375m_judged']:.2f}  burned≤1km of hotspot {r['burned_within_1km']:.2f}")
    print(f"-> {out}")


if __name__ == "__main__":
    main()
