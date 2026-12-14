#!/usr/bin/env python3
"""
Pick 2026 AOIs where VIIRS hotspots cluster (Phase 5).

  python tools/pick_2026_aois.py               # -> report/aois_2026.json
  python tools/pick_2026_aois.py --year 2019   # -> report/aois_2019_modis.json (MCD64A1 comparison AOIs)

Hotspots: 2026-06-01..08-31 standard processing (SNPP, NOAA-20) + 2026-09-01..12-13 NRT
(NOAA-20, SNPP). For each target province, the 0.1-degree cell with the most hotspots in
Jul-Nov seeds a 0.4 x 0.4 degree box (~44 km, ~1,900 km2; well under 6,400 km2, runs at
20 m), kept inside one UTM zone. Dates: before = 10th percentile hotspot date - 3 days,
after = 90th percentile + 7 days (the bulk of the burning, not stray early/late detections).
Past years (--year 2019/2023) use standard-processing hotspots only; the boxes are chosen from
FIRMS alone (never from our maps or the labels).
"""
import datetime as dt
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import firms  # noqa: E402
from build_fires import provinces, province_of, utm_zone  # noqa: E402
from shapely.geometry import Point  # noqa: E402
from shapely.strtree import STRtree  # noqa: E402

TARGETS = ["Kalimantan Tengah", "Kalimantan Barat", "Sumatera Selatan", "Kalimantan Selatan"]
HALF = 0.2


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--year", type=int, default=2026)
    Y = ap.parse_args().year
    bb = firms.INDONESIA
    if Y == 2026:
        hs = pd.concat([firms.fetch(s, bb, dt.date(2026, 6, 1), dt.date(2026, 8, 31), quiet=True) for s in firms.SP_SOURCES]
                       + [firms.fetch(s, bb, dt.date(2026, 9, 1), dt.date(2026, 12, 13), quiet=True)
                          for s in ("VIIRS_NOAA20_NRT", "VIIRS_SNPP_NRT")], ignore_index=True)
    else:
        hs = firms.season(Y)
    hs = hs[(hs.acq_date >= dt.date(Y, 7, 1)) & (hs.acq_date <= dt.date(Y, 11, 30))]
    if "confidence" in hs:
        hs = hs[hs.confidence.astype(str).str.lower().str[0] != "l"]  # drop low-confidence detections
    print(f"{len(hs):,} Jul-Nov {Y} detections (nominal/high confidence)", file=sys.stderr)
    geoms, names = provinces()
    tree = STRtree(geoms)
    hs = hs.assign(ci=np.floor(hs.longitude / 0.1).astype(int), cj=np.floor(hs.latitude / 0.1).astype(int))
    cells = hs.groupby(["ci", "cj"]).size().sort_values(ascending=False)
    out, used = [], set()
    for (ci, cj), n in cells.items():
        lon, lat = (ci + 0.5) * 0.1, (cj + 0.5) * 0.1
        prov = province_of(Point(lon, lat), tree, geoms, names)
        if prov not in TARGETS or prov in used:
            continue
        w, e, s, nn = lon - HALF, lon + HALF, lat - HALF, lat + HALF
        if utm_zone(w) != utm_zone(e):  # shift inside the zone of the centre
            z = utm_zone(lon)
            zw, ze = -180 + (z - 1) * 6, -180 + z * 6
            shift = (zw + 0.01 - w) if w < zw else (ze - 0.01 - e)
            w, e = w + shift, e + shift
        sel = hs[(hs.longitude >= w) & (hs.longitude <= e) & (hs.latitude >= s) & (hs.latitude <= nn)]
        d = np.sort([(x - dt.date(Y, 1, 1)).days for x in sel.acq_date])
        q10, q90 = int(np.percentile(d, 10)), int(np.percentile(d, 90))
        before = dt.date(Y, 1, 1) + dt.timedelta(days=q10 - 3)
        after = dt.date(Y, 1, 1) + dt.timedelta(days=q90 + 7)
        km2 = (e - w) * 111.32 * math.cos(math.radians(lat)) * (nn - s) * 110.57
        out.append(dict(name=f"{prov} {Y} hotspot cluster", province=prov,
                        bbox=[round(w, 3), round(s, 3), round(e, 3), round(nn, 3)], area_km2=round(km2),
                        before=before.isoformat(), after=after.isoformat(), n_hotspots=int(len(sel)),
                        first_hotspot=str(min(sel.acq_date)), last_hotspot=str(max(sel.acq_date)), seed_cell_hotspots=int(n)))
        used.add(prov)
        if len(used) == len(TARGETS):
            break
    (ROOT / "report").mkdir(exist_ok=True)
    (ROOT / "report" / ("aois_2026.json" if Y == 2026 else f"aois_{Y}_modis.json")).write_text(json.dumps(out, indent=1) + "\n")
    for a in out:
        print(a, file=sys.stderr)


if __name__ == "__main__":
    main()
