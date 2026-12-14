#!/usr/bin/env python3
"""
Per-fire extraction (end of Phase 2, cache for Phase 3).

  python train/extract.py --year 2019 --target 30 [--workers 3]

Walks data/labels/dated_<year>.geojson in rank order. For each fire: AOI = patch bbox + 2 km,
runs the browser pipeline (train/pipeline.py), and measures how much of the patch is clear
on both dates. Fires under 70% clear are dropped. Accepted fires get a cache file
data/cache/fires/<year>-<rank>.npz with everything training needs:

  pre_nbr, post_nbr, pre_nbr2, post_nbr2 (float32)   features are derived exactly from these
  valid      AOI & clear on both dates & not water (what the app classifies)
  patch      the patch polygon rasterized on the grid (pixel centres)
  gaveau     the year's Gaveau map resampled to the grid (nearest; 0 = unburned)
  hot_dist   distance (m) to the nearest VIIRS hotspot dated before..after (capped at 5 km)

Resumable: a fire with a cache file or a recorded drop is skipped. Stops once --target
fires are accepted. Finally writes data/labels/fires_<year>.geojson.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import sys
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import rasterio
from pyproj import Transformer
from rasterio.features import rasterize
from rasterio.warp import Resampling, reproject
from scipy import ndimage
from shapely.geometry import mapping, shape

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "train"))
sys.path.insert(0, str(ROOT / "tools"))
import pipeline as P  # noqa: E402

LABELS = ROOT / "data" / "labels"
CACHE = ROOT / "data" / "cache" / "fires"
GAVEAU = ROOT / "data" / "gaveau" / "IDN_BurnedAreaAnnual_{y}_TTM.tif"
MIN_CLEAR = 0.70
BUF_M = 2000
HOT_CAP_M = 5000


def aoi_ring(geom, lat):
    dlat, dlon = BUF_M / 110_574, BUF_M / (111_320 * math.cos(math.radians(lat)))
    w, s, e, n = geom.bounds
    return P.bbox_ring(w - dlon, s - dlat, e + dlon, n + dlat)


def gaveau_on_grid(year, g: P.Grid):
    dst = np.zeros((g.h, g.w), np.uint8)
    with rasterio.open(str(GAVEAU).format(y=year)) as src:
        # read only the source window around the grid
        to_ll = Transformer.from_crs(g.epsg, 4326, always_xy=True)
        xs = [g.x0, g.x0 + g.w * g.res]
        ys = [g.y0, g.y0 - g.h * g.res]
        lon, lat = to_ll.transform([xs[0], xs[1], xs[0], xs[1]], [ys[0], ys[0], ys[1], ys[1]])
        win = rasterio.windows.from_bounds(min(lon) - 0.01, min(lat) - 0.01, max(lon) + 0.01, max(lat) + 0.01,
                                           src.transform).round_offsets().round_lengths()
        a = src.read(1, window=win)
        reproject(a, dst, src_transform=src.window_transform(win), src_crs=src.crs,
                  dst_transform=g.transform, dst_crs=f"EPSG:{g.epsg}", resampling=Resampling.nearest)
    return dst


def hotspot_distance(hs, g: P.Grid, before, after):
    sel = hs[(hs.acq_date >= before) & (hs.acq_date <= after)]
    to_utm = Transformer.from_crs(4326, g.epsg, always_xy=True)
    x, y = to_utm.transform(sel.longitude.values, sel.latitude.values)
    c = np.floor((np.asarray(x) - g.x0) / g.res).astype(int)
    r = np.floor((g.y0 - np.asarray(y)) / g.res).astype(int)
    pad = int(HOT_CAP_M / g.res)
    ok = (c >= -pad) & (c < g.w + pad) & (r >= -pad) & (r < g.h + pad)
    big = np.ones((g.h + 2 * pad, g.w + 2 * pad), bool)
    big[r[ok] + pad, c[ok] + pad] = False
    if big.all():
        return np.full((g.h, g.w), HOT_CAP_M, np.float32), 0
    d = ndimage.distance_transform_edt(big) * g.res
    return np.minimum(d[pad:pad + g.h, pad:pad + g.w], HOT_CAP_M).astype(np.float32), int(ok.sum())


def process(ft, year, hs):
    p = ft["properties"]
    key = f"{year}-{p['rank']:03d}"
    npz, drop = CACHE / f"{key}.npz", CACHE / f"{key}.drop.json"
    if npz.exists() or drop.exists():
        return key
    geom = shape(ft["geometry"])
    ring = aoi_ring(geom, p["lat"])
    before, after = dt.date.fromisoformat(p["before"]), dt.date.fromisoformat(p["after"])
    o = dict(P.DEFAULTS)
    try:
        # same steps as pipeline.prepare, but stop after the before-composite if the patch
        # can no longer reach MIN_CLEAR (saves half the work on hazy fires)
        with rasterio.Env(**P.GDAL_ENV), ThreadPoolExecutor(8) as pool:
            pre_s, post_s, tiles = P.discover(ring, before, after, o)
            pre_s, post_s, note = P.pick_zone(ring, pre_s, post_s)
            if note:
                P.log(f"[{key}] {note}")
            g = P.build_grid(ring, pre_s + post_s, zone=P.zone_of(pre_s[0].epsg))
            to_utm = Transformer.from_crs(4326, g.epsg, always_xy=True).transform
            patch = rasterize([mapping(P.shp_transform(to_utm, geom))], out_shape=(g.h, g.w),
                              transform=g.transform, fill=0, default_value=1).astype(bool)
            pre = P.composite(pre_s, before, g, o, pool)
            pre_clear = float(pre["filled"][patch].mean()) if patch.any() else 0.0
            if pre_clear < MIN_CLEAR:
                drop.write_text(json.dumps(dict(reason="cloudy", stage="before", key=key, clear_frac=round(pre_clear, 4),
                                                tiles=tiles, scenes=dict(pre=pre["used"]))))
                P.log(f"[{key}] dropped: {pre_clear:.0%} of patch clear on the before date")
                return key
            post = P.composite(post_s, after, g, o, pool)
    except Exception as e:
        drop.write_text(json.dumps(dict(reason="pipeline_error", error=str(e)[:300])))
        P.log(f"[{key}] dropped: {e}")
        return key
    both = pre["filled"] & post["filled"]
    clear = float(both[patch].mean()) if patch.any() else 0.0
    info = dict(key=key, clear_frac=round(clear, 4), tiles=tiles,
                scenes=dict(pre=pre["used"], post=post["used"]))
    if clear < MIN_CLEAR:
        drop.write_text(json.dumps(dict(reason="cloudy", **info)))
        P.log(f"[{key}] dropped: {clear:.0%} of patch clear on both dates")
        return key
    water = (pre["scl"] == P.SCL_WATER) | (post["scl"] == P.SCL_WATER)
    gv = gaveau_on_grid(year, g)
    hd, nh = hotspot_distance(hs, g, before, after)
    np.savez_compressed(
        npz, pre_nbr=pre["nbr"], post_nbr=post["nbr"], pre_nbr2=pre["nbr2"], post_nbr2=post["nbr2"],
        valid=g.aoi & both & ~water, aoi=g.aoi, patch=patch, gaveau=gv, hot_dist=hd,
        grid=np.array([g.x0, g.y0, g.w, g.h, g.epsg, g.res]),
        info=np.array(json.dumps(dict(**info, n_hotspots_in_window=nh, props=p))))
    P.log(f"[{key}] cached: {clear:.0%} clear, {p['area_ha']:,.0f} ha, {g.w}x{g.h} px")
    return key


MAX_OTHER = 3  # fires from provinces outside build_fires.TARGET_PROVINCES (e.g. Java) per year


def outside(props):
    from build_fires import OUTSIDE
    return props["province"] == OUTSIDE


def is_target(props):
    from build_fires import TARGET_PROVINCES
    return props["province"] in TARGET_PROVINCES


def status(year, fc=None):
    """Accepted keys in rank order, honouring the per-year cap on non-target provinces."""
    acc, drops = [], []
    prov = {f"{year}-{ft['properties']['rank']:03d}": ft["properties"] for ft in (fc or {}).get("features", [])}
    n_other = 0
    for f in sorted(CACHE.glob(f"{year}-*.npz")):
        p = prov.get(f.stem)
        if p is not None and outside(p):
            continue
        if p is not None and not is_target(p):
            if n_other >= MAX_OTHER:
                continue
            n_other += 1
        acc.append(f.stem)
    for f in sorted(CACHE.glob(f"{year}-*.drop.json")):
        drops.append((f.name.split(".")[0], json.loads(f.read_text())))
    return acc, drops


def write_fires(year, fc, target):
    acc, drops = status(year, fc)
    acc = acc[:target]
    keep = {k: None for k in acc}
    feats = []
    for ft in fc["features"]:
        key = f"{year}-{ft['properties']['rank']:03d}"
        if key in keep:
            with np.load(CACHE / f"{key}.npz") as z:
                info = json.loads(str(z["info"]))
            p = ft["properties"]
            props = dict(key=key, name=p["name"], province=p["province"], year=year, before=p["before"],
                         after=p["after"], area_ha=p["area_ha"], n_hotspots=p["n_hotspots"],
                         hotspot_span_d=p["hotspot_span_d"], clear_frac=info["clear_frac"], tiles=info["tiles"])
            feats.append(dict(type="Feature", geometry=ft["geometry"], properties=props))
    out = LABELS / f"fires_{year}.geojson"
    out.write_text(json.dumps(dict(type="FeatureCollection", features=feats)))
    P.log(f"{year}: {len(feats)} fires -> {out}; drops so far: "
          f"{sum(d[1]['reason'] == 'cloudy' for d in drops)} cloudy, "
          f"{sum(d[1]['reason'] == 'pipeline_error' for d in drops)} errors")


def main():
    import firms
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--year", type=int, required=True)
    ap.add_argument("--target", type=int, required=True)
    ap.add_argument("--workers", type=int, default=3)
    a = ap.parse_args()
    CACHE.mkdir(parents=True, exist_ok=True)
    fc = json.loads((LABELS / f"dated_{a.year}.geojson").read_text())
    hs = firms.season(a.year)
    def other_full():
        acc = status(a.year, fc)[0]
        prov = {f"{a.year}-{ft['properties']['rank']:03d}": ft["properties"] for ft in fc["features"]}
        return sum(not is_target(prov[k]) for k in acc) >= MAX_OTHER

    feats = fc["features"]
    i = 0
    with ThreadPoolExecutor(a.workers) as ex:
        while i < len(feats) and len(status(a.year, fc)[0]) < a.target:
            need = a.target - len(status(a.year, fc)[0])
            skip_other = other_full()
            batch = [ft for ft in feats[i:i + max(need, a.workers)] 
                     if not outside(ft["properties"]) and not (skip_other and not is_target(ft["properties"]))]
            i += max(need, a.workers)
            if not batch:
                continue
            for fut in [ex.submit(process, ft, a.year, hs) for ft in batch]:
                try:
                    fut.result()
                except Exception:
                    traceback.print_exc()
    write_fires(a.year, fc, a.target)


if __name__ == "__main__":
    main()
