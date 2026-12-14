#!/usr/bin/env python3
"""
Phase 2: build the labelled fire set from the Gaveau et al. annual burned-area maps.

  python tools/build_fires.py scan --year 2019    # all candidate patches -> data/labels/candidates_2019.geojson
  python tools/build_fires.py date --year 2019    # FIRMS dating + ranked selection -> data/labels/dated_2019.geojson

scan: connected patches (8-connectivity) of pixels burned exactly once (value == 1),
      100-20,000 ha, whose AOI (bbox + 2 km) is at most 30 x 30 km and inside one UTM zone.
      The 24-Gpx map is processed in overlapping windows (core 6000 px + 1500 px margin);
      a patch belongs to the window whose core holds its top-left pixel, and patches that
      touch a window edge are too big anyway. Windows with nothing burned in the 1:16
      overview are skipped.
date: VIIRS hotspots inside the patch buffered 375 m; before = first - 3 d, after = last + 7 d.
      Drops patches with no hotspot or a hotspot span > 45 days, then ranks the rest so that
      provinces and size classes are spread (round-robin over province x size).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import sys
from pathlib import Path

import numpy as np
import rasterio
from rasterio.features import shapes
from rasterio.windows import Window
from scipy import ndimage
from shapely.geometry import Point, mapping, shape
from shapely.ops import unary_union
from shapely.strtree import STRtree

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
LABELS = ROOT / "data" / "labels"
GAVEAU = ROOT / "data" / "gaveau" / "IDN_BurnedAreaAnnual_{y}_TTM.tif"
CORE, MARGIN = 6000, 1500
MIN_HA, MAX_HA, MAX_AOI_KM, BUF_KM = 100, 20_000, 30.0, 2.0
TARGET_PROVINCES = ["Kalimantan Tengah", "Kalimantan Barat", "Kalimantan Selatan", "Kalimantan Timur",
                    "Sumatera Selatan", "Riau", "Jambi", "Papua Selatan (approx.)"]
SIZE_CLASSES = [(100, 500), (500, 2000), (2000, 20000)]


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def utm_zone(lon):
    return min(60, math.floor((lon + 180) / 6) + 1)


def provinces():
    import shapefile
    r = shapefile.Reader(str(ROOT / "data" / "admin" / "ne_10m_admin_1_states_provinces"))
    f = [x[0] for x in r.fields[1:]]
    ia, iname = f.index("adm0_a3"), f.index("name")
    geoms, names = [], []
    for sr in r.iterShapeRecords():
        if sr.record[ia] == "IDN":
            geoms.append(shape(sr.shape.__geo_interface__))
            names.append(sr.record[iname])
    return geoms, names


OUTSIDE = "Outside Indonesia"
NEAREST_MAX_DEG = 0.2


def province_of(pt, tree, geoms, names):
    for i in tree.query(pt):
        if geoms[i].contains(pt):
            n = names[i]
            if n == "Papua" and pt.y < -6.0:
                return "Papua Selatan (approx.)"
            return n
    # nearest province for coastal points just outside the generalised outline; the Gaveau rasters also
    # cover Malaysian Borneo (Sarawak/Sabah), which must not be pulled into Kalimantan
    i = tree.nearest(pt)
    return names[i] if geoms[i].distance(pt) <= NEAREST_MAX_DEG else OUTSIDE


def scan(year):
    path = str(GAVEAU).format(y=year)
    out = LABELS / f"candidates_{year}.geojson"
    LABELS.mkdir(parents=True, exist_ok=True)
    geoms, names = provinces()
    tree = STRtree(geoms)
    feats = []
    with rasterio.open(path) as ds:
        W, H, T = ds.width, ds.height, ds.transform
        res = T.a
        f = 16
        ov = ds.read(1, out_shape=(math.ceil(H / f), math.ceil(W / f)))
        cores = [(r0, c0) for r0 in range(0, H, CORE) for c0 in range(0, W, CORE)
                 if ov[r0 // f:(r0 + CORE) // f + 1, c0 // f:(c0 + CORE) // f + 1].any()]
        log(f"{year}: {len(cores)} of {math.ceil(H / CORE) * math.ceil(W / CORE)} windows have burned pixels")
        for k, (r0, c0) in enumerate(cores):
            wr0, wc0 = max(0, r0 - MARGIN), max(0, c0 - MARGIN)
            wr1, wc1 = min(H, r0 + CORE + MARGIN), min(W, c0 + CORE + MARGIN)
            a = ds.read(1, window=Window(wc0, wr0, wc1 - wc0, wr1 - wr0))
            lab, n = ndimage.label(a == 1, structure=np.ones((3, 3), bool))
            if not n:
                continue
            sizes = np.bincount(lab.ravel())
            for i, sl in enumerate(ndimage.find_objects(lab), start=1):
                rs, cs = sl
                gr, gc = wr0 + rs.start, wc0 + cs.start  # global top-left
                if not (r0 <= gr < r0 + CORE and c0 <= gc < c0 + CORE):
                    continue
                touches = (rs.start == 0 and wr0 > 0) or (cs.start == 0 and wc0 > 0) or \
                          (rs.stop == a.shape[0] and wr1 < H) or (cs.stop == a.shape[1] and wc1 < W)
                if touches:
                    continue
                lat = T.f + (gr + (rs.stop - rs.start) / 2) * T.e
                dx, dy = res * 111_320 * math.cos(math.radians(lat)), res * 110_574
                ha = sizes[i] * dx * dy / 1e4
                if not MIN_HA <= ha <= MAX_HA:
                    continue
                w_km = ((cs.stop - cs.start) * dx) / 1000 + 2 * BUF_KM
                h_km = ((rs.stop - rs.start) * dy) / 1000 + 2 * BUF_KM
                if w_km > MAX_AOI_KM or h_km > MAX_AOI_KM:
                    continue
                west, east = T.c + gc * res, T.c + (wc0 + cs.stop) * res
                if utm_zone(west - 0.02) != utm_zone(east + 0.02):
                    continue
                m = (lab[sl] == i)
                tr = rasterio.transform.from_origin(T.c + gc * res, T.f + gr * T.e, res, -T.e)
                polys = [shape(g) for g, v in shapes(m.astype(np.uint8), mask=m, connectivity=8, transform=tr) if v == 1]
                geom = unary_union(polys).simplify(res / 2, preserve_topology=True)
                c = geom.representative_point()
                feats.append(dict(type="Feature", geometry=mapping(geom), properties=dict(
                    year=year, area_ha=round(ha, 1), n_px=int(sizes[i]), aoi_w_km=round(w_km, 2),
                    aoi_h_km=round(h_km, 2), lon=round(c.x, 5), lat=round(c.y, 5),
                    province=province_of(c, tree, geoms, names), utm_zone=utm_zone(c.x))))
            if (k + 1) % 20 == 0:
                log(f"  {k + 1}/{len(cores)} windows, {len(feats)} candidates")
    out.write_text(json.dumps(dict(type="FeatureCollection", features=feats)))
    log(f"{year}: {len(feats)} candidates -> {out}")


def date(year, per_year):
    import pandas as pd
    import firms
    fc = json.loads((LABELS / f"candidates_{year}.geojson").read_text())
    hs = pd.concat([firms.fetch(s, firms.INDONESIA, dt.date(year, 1, 1), dt.date(year, 12, 31), quiet=True)
                    for s in firms.SP_SOURCES], ignore_index=True)
    log(f"{year}: {len(hs):,} VIIRS detections, {len(fc['features'])} candidate patches")
    pts = np.column_stack([hs.longitude.values, hs.latitude.values])
    days = np.array([(d - dt.date(year, 1, 1)).days for d in hs.acq_date])
    from shapely import points
    ptree = STRtree(points(pts))
    kept, why = [], dict(outside_indonesia=0, no_hotspot=0, span_gt_45d=0)
    for ft in fc["features"]:
        p = ft["properties"]
        if p["province"] == OUTSIDE:
            why["outside_indonesia"] += 1
            continue
        g = shape(ft["geometry"])
        dlat = 375 / 110_574
        dlon = 375 / (111_320 * math.cos(math.radians(p["lat"])))
        # buffer in degrees, scaled so it is ~375 m in both directions
        gb = shapely_scale_buffer(g, dlon, dlat)
        idx = ptree.query(gb, predicate="contains")
        if not len(idx):
            why["no_hotspot"] += 1
            continue
        d = np.sort(days[idx])
        span = int(d[-1] - d[0])
        if span > 45:
            why["span_gt_45d"] += 1
            continue
        first = dt.date(year, 1, 1) + dt.timedelta(days=int(d[0]))
        last = dt.date(year, 1, 1) + dt.timedelta(days=int(d[-1]))
        p.update(n_hotspots=int(len(idx)), first_hotspot=first.isoformat(), last_hotspot=last.isoformat(),
                 hotspot_span_d=span, before=(first - dt.timedelta(days=3)).isoformat(),
                 after=(last + dt.timedelta(days=7)).isoformat())
        kept.append(ft)
    log(f"{year}: {len(kept)} dated; dropped {why}")
    # ranked, spread selection: round-robin over (province, size class), largest hotspot support first
    def size_class(ha):
        return next(i for i, (lo, hi) in enumerate(SIZE_CLASSES) if lo <= ha <= hi)
    buckets = {}
    for ft in sorted(kept, key=lambda f: -f["properties"]["n_hotspots"] / max(1, f["properties"]["area_ha"]) ** 0.5):
        p = ft["properties"]
        prov = p["province"] if p["province"] in TARGET_PROVINCES else "other"
        buckets.setdefault((prov, size_class(p["area_ha"])), []).append(ft)
    order = sorted(buckets, key=lambda k: (TARGET_PROVINCES.index(k[0]) if k[0] in TARGET_PROVINCES else 99, k[1]))
    ranked = []
    while any(buckets[k] for k in order) and len(ranked) < per_year:
        for k in order:
            if buckets[k] and len(ranked) < per_year:
                ranked.append(buckets[k].pop(0))
    for i, ft in enumerate(ranked):
        p = ft["properties"]
        p["rank"] = i
        p["name"] = f"{year}-{i:03d} {p['province']} {p['area_ha']:,.0f} ha"
    out = LABELS / f"dated_{year}.geojson"
    out.write_text(json.dumps(dict(type="FeatureCollection", features=ranked,
                                   drop_counts=why, n_candidates=len(fc["features"]), n_dated=len(kept))))
    log(f"{year}: {len(ranked)} ranked candidates -> {out}")


def relabel(year):
    """Recompute provinces in candidates_/dated_<year>.geojson in place, keeping ranks (cache keys use them)."""
    from shapely.geometry import Point
    geoms, names = provinces()
    tree = STRtree(geoms)
    for stem in (f"candidates_{year}", f"dated_{year}"):
        path = LABELS / f"{stem}.geojson"
        if not path.exists():
            continue
        fc = json.loads(path.read_text())
        changed = []
        for ft in fc["features"]:
            p = ft["properties"]
            new = province_of(Point(p["lon"], p["lat"]), tree, geoms, names)
            if new != p["province"]:
                changed.append((p.get("rank"), p["province"], new))
                p["province"] = new
                if "rank" in p:
                    p["name"] = f"{year}-{p['rank']:03d} {new} {p['area_ha']:,.0f} ha"
        path.write_text(json.dumps(fc))
        log(f"{stem}: {len(changed)} relabelled {changed[:10]}")


def shapely_scale_buffer(g, dlon, dlat):
    """Buffer a lon/lat geometry by ~dlon x dlat degrees (an ellipse in degree space)."""
    from shapely import affinity
    k = dlat / dlon
    return affinity.scale(affinity.scale(g, yfact=1 / k, origin=(0, 0)).buffer(dlon, 8), yfact=k, origin=(0, 0))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["scan", "date", "relabel"])
    ap.add_argument("--year", type=int, required=True)
    ap.add_argument("--n", type=int, default=120, help="date: how many ranked candidates to keep")
    a = ap.parse_args()
    if a.cmd == "scan":
        scan(a.year)
    elif a.cmd == "relabel":
        relabel(a.year)
    else:
        date(a.year, a.n)


if __name__ == "__main__":
    main()
