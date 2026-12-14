#!/usr/bin/env python3
"""
Compare a tools/run_aoi.py result with NASA MODIS MCD64A1 v6.1 (monthly burned area, 463 m).

  python tools/compare_modis.py report/runs/<run>        # reads stats.json + classes.tif there

Our 20 m map is aggregated to the MODIS sinusoidal grid: a MODIS cell counts as burned when at
least 50% of its valid (judged: burned or unburned) area is burned; cells with under 50% of
their area inside the AOI or no valid pixels are left out. MCD64A1 counts a cell as burned when
Burn_Date (day of year) falls between the run's before and after dates in any monthly granule
(Planetary Computer collection modis-64A1-061). Writes modis_comparison.json next to the run.

For 2019 and 2023 runs, the Gaveau et al. annual map (our training/test reference) is aggregated
the same way (a cell is Gaveau-burned when >= 50% of its valid pixels are burned at any time in the
year) and both maps are scored against it. It is annual, so burns outside the window count too.
"""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

import numpy as np
import rasterio
from pyproj import Transformer

ROOT = Path(__file__).resolve().parent.parent
GAVEAU = ROOT / "data" / "gaveau" / "IDN_BurnedAreaAnnual_{y}_TTM.tif"
SINU = "+proj=sinu +lon_0=0 +x_0=0 +y_0=0 +R=6371007.181 +units=m +no_defs"


def modis_items(bbox, start, end):
    import pystac_client
    import planetary_computer as pc
    cat = pystac_client.Client.open("https://planetarycomputer.microsoft.com/api/stac/v1")
    m0 = dt.date(start.year, start.month, 1)
    items = list(cat.search(collections=["modis-64A1-061"], bbox=bbox,
                            datetime=f"{m0.isoformat()}/{end.isoformat()}").items())
    return [pc.sign(i) for i in items]


def gaveau_at(year, xs, ys, crs):
    """Gaveau value (0/1/2+) at each pixel centre, nearest neighbour; None if the year isn't available."""
    path = Path(str(GAVEAU).format(y=year))
    if not path.exists():
        return None
    from rasterio.windows import from_bounds
    lon, lat = Transformer.from_crs(crs, "EPSG:4326", always_xy=True).transform(xs, ys)
    lon, lat = np.asarray(lon), np.asarray(lat)
    with rasterio.open(path) as ds:
        win = from_bounds(lon.min() - 0.01, lat.min() - 0.01, lon.max() + 0.01, lat.max() + 0.01, ds.transform)
        win = win.round_offsets().round_lengths()
        a = ds.read(1, window=win)
        t = ds.window_transform(win)
    r = np.clip(np.floor((lat - t.f) / t.e).astype(np.int64), 0, a.shape[0] - 1)
    q = np.clip(np.floor((lon - t.c) / t.a).astype(np.int64), 0, a.shape[1] - 1)
    return a[r, q]


def scores(o, m):
    tp, fp, fn, tn = int((o & m).sum()), int((o & ~m).sum()), int((~o & m).sum()), int((~o & ~m).sum())
    return dict(tp=tp, fp=fp, fn=fn, tn=tn, agreement=(tp + tn) / max(1, tp + fp + fn + tn),
                iou_burned=tp / max(1, tp + fp + fn), f1_burned=2 * tp / max(1, 2 * tp + fp + fn))


def main():
    run = Path(sys.argv[1])
    st = json.loads((run / "stats.json").read_text())
    before, after = dt.date.fromisoformat(st["before"]), dt.date.fromisoformat(st["after"])
    with rasterio.open(run / "classes.tif") as ds:
        cls = ds.read(1)
        tr, crs = ds.transform, ds.crs
    h, w = cls.shape
    rows, cols = np.mgrid[0:h, 0:w]
    xs, ys = tr * (cols + 0.5, rows + 0.5)
    to_sinu = Transformer.from_crs(crs, SINU, always_xy=True)
    sx, sy = to_sinu.transform(xs.ravel(), ys.ravel())
    ring = st["aoi"]["coordinates"][0]
    lons, lats = [p[0] for p in ring], [p[1] for p in ring]
    bbox = [min(lons), min(lats), max(lons), max(lats)]
    items = modis_items(bbox, before, after)
    months = sorted({(i.properties.get("start_datetime") or str(i.datetime))[:7] for i in items})
    need = sorted({f"{d.year}-{d.month:02d}" for d in (before + dt.timedelta(days=k) for k in range((after - before).days + 1))})
    missing = [m for m in need if m not in months]
    # MODIS cell index of every 20 m pixel, on the global sinusoidal grid
    cell = 463.31271652791656
    ci = np.floor(np.asarray(sx) / cell).astype(np.int64)
    cj = np.floor(-np.asarray(sy) / cell).astype(np.int64)
    key = (cj - cj.min()) * (ci.max() - ci.min() + 1) + (ci - ci.min())
    c = cls.ravel()
    inside = c != 0
    valid = (c == 1) | (c == 2)
    nk = int(key.max()) + 1
    n_in = np.bincount(key, weights=inside, minlength=nk)
    n_valid = np.bincount(key, weights=valid, minlength=nk)
    n_burn = np.bincount(key, weights=(c == 2), minlength=nk)
    px_per_cell = cell * cell / (tr.a * -tr.e)
    use = (n_in >= 0.5 * px_per_cell) & (n_valid > 0)
    ours = use & (n_burn >= 0.5 * n_valid)
    # MODIS burned per cell
    lo, hi = before.timetuple().tm_yday, after.timetuple().tm_yday
    modis = np.zeros(nk, bool)
    modis_valid = np.zeros(nk, bool)
    uk = np.flatnonzero(use)
    cj0, ci0, ncol = cj.min(), ci.min(), ci.max() - ci.min() + 1
    cx = (uk % ncol + ci0 + 0.5) * cell
    cy = -((uk // ncol + cj0 + 0.5) * cell)
    for it in items:
        with rasterio.open(it.assets["Burn_Date"].href) as ds:
            r, q = rasterio.transform.rowcol(ds.transform, cx, cy)
            r, q = np.asarray(r), np.asarray(q)
            ok = (r >= 0) & (r < ds.height) & (q >= 0) & (q < ds.width)
            if not ok.any():
                continue
            a = ds.read(1)
            v = np.full(uk.size, -9, np.int32)
            v[ok] = a[r[ok], q[ok]]
            modis_valid[uk[ok & (v >= 0)]] = True
            yr = int((it.properties.get("start_datetime") or str(it.datetime))[:4])
            inwin = (v > 0) & (v >= lo if yr == before.year else True) & (v <= hi if yr == after.year else True)
            modis[uk[inwin]] = True
    both = use & modis_valid
    o, m = ours[both], modis[both]
    sc = scores(o, m)
    tp, fp, fn = sc["tp"], sc["fp"], sc["fn"]
    cell_ha = cell * cell / 1e4
    out = dict(run=run.name, before=st["before"], after=st["after"], modis_months_found=months,
               modis_months_missing=missing, cells_compared=int(both.sum()), cell_ha=cell_ha,
               ours_burned_ha_20m=st["stats"]["burnedHa"], ours_burned_cells_ha=float(o.sum() * cell_ha),
               modis_burned_cells_ha=float(m.sum() * cell_ha), **sc,
               ours_share_of_modis_burned=tp / max(1, tp + fn), modis_share_of_ours_burned=tp / max(1, tp + fp))
    g = gaveau_at(before.year, xs.ravel(), ys.ravel(), crs) if before.year == after.year else None
    if g is not None:
        n_g = np.bincount(key, weights=valid & (g >= 1), minlength=nk)
        gav = (use & (n_g >= 0.5 * n_valid))[both]
        out["gaveau_annual"] = dict(burned_cells_ha=float(gav.sum() * cell_ha),
                                    ours_vs_gaveau=scores(o, gav), modis_vs_gaveau=scores(m, gav))
    (run / "modis_comparison.json").write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps({k: v for k, v in out.items() if k not in ("modis_months_found",)}, indent=1))


if __name__ == "__main__":
    main()
