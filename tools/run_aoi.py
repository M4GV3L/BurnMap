#!/usr/bin/env python3
"""
Headless BurnMap run: the browser pipeline (train/pipeline.py) on one AOI.

  python tools/run_aoi.py --bbox 114.79 -2.83 114.93 -2.67 --before 2026-07-31 --after 2026-10-01 \
      --model models/starter-logreg-v1.json --out report/runs/testbox_2026_starter

  python tools/run_aoi.py --aoi area.geojson --before ... --after ... [--expect-ha 12362 --tol 0.03]

Writes to --out: classes.tif (class codes as the app's export), dnbr.tif (float32, NaN =
nodata), stats.json (burned ha, % obscured, severity split, scenes used) and quicklook.png.
Uses the app's default 3x3 majority filter unless --no-smooth. 20 m, one UTM zone only.
With --expect-ha, exits 1 if burned ha is outside expect*(1 +/- tol).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import rasterio

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "train"))
import pipeline as P  # noqa: E402

CLASS_RGBA = {P.UNBURNED: (230, 230, 230, 255), P.BURNED: (231, 102, 36, 255), P.CLOUD: (152, 135, 239, 255),
              P.SMOKE: (210, 142, 5, 255), P.NODATA: (74, 81, 96, 255), P.WATER: (51, 140, 237, 255),
              P.SNOW: (235, 245, 255, 255)}
DNBR_STOPS = [(-0.5, (26, 152, 80)), (-0.25, (145, 207, 96)), (-0.1, (217, 239, 139)), (0.1, (245, 245, 220)),
              (0.27, (254, 224, 139)), (0.44, (252, 141, 89)), (0.66, (215, 48, 39)), (1.0, (122, 1, 119))]


def read_ring(a):
    if a.bbox:
        return P.bbox_ring(*a.bbox)
    gj = json.loads(Path(a.aoi).read_text())
    if gj.get("type") == "FeatureCollection":
        gj = gj["features"][0]
    geom = gj.get("geometry", gj)
    if geom["type"] == "MultiPolygon":
        if len(geom["coordinates"]) != 1:
            sys.exit("MultiPolygon AOIs with several parts aren't supported")
        return geom["coordinates"][0][0]
    if geom["type"] != "Polygon":
        sys.exit(f"AOI must be a Polygon, got {geom['type']}")
    return geom["coordinates"][0]


def class_rgb(cls):
    img = np.zeros(cls.shape + (4,), np.uint8)
    for c, rgba in CLASS_RGBA.items():
        img[cls == c] = rgba
    return img


def dnbr_rgb(dnbr, cls):
    xs = np.array([s[0] for s in DNBR_STOPS])
    cols = np.array([s[1] for s in DNBR_STOPS], float)
    v = np.nan_to_num(dnbr, nan=0.0)
    img = np.zeros(dnbr.shape + (4,), np.uint8)
    for ch in range(3):
        img[..., ch] = np.round(np.interp(v, xs, cols[:, ch]))
    img[..., 3] = 255
    nan = np.isnan(dnbr)
    img[nan] = class_rgb(cls)[nan]
    img[cls == P.OUTSIDE] = 0
    return img


def quicklook(path, cls, dnbr, title):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Patch
    fig, ax = plt.subplots(1, 2, figsize=(12, 6.4), constrained_layout=True)
    ax[0].imshow(class_rgb(cls), interpolation="nearest")
    ax[0].set_title("Burn map")
    ax[1].imshow(dnbr_rgb(dnbr, cls), interpolation="nearest")
    ax[1].set_title("dNBR (USGS ramp)")
    for a in ax:
        a.set_axis_off()
    names = {P.BURNED: "burned", P.UNBURNED: "unburned", P.CLOUD: "cloud/shadow", P.SMOKE: "smoke",
             P.NODATA: "no data", P.WATER: "water"}
    ax[0].legend(handles=[Patch(color=np.array(CLASS_RGBA[c][:3]) / 255, label=n) for c, n in names.items()],
                 loc="lower left", fontsize=8, framealpha=0.85)
    fig.suptitle(title, fontsize=11)
    fig.savefig(path, dpi=110)
    plt.close(fig)


def write_tif(path, arr, g, nodata):
    with rasterio.open(path, "w", driver="GTiff", width=g.w, height=g.h, count=1, dtype=arr.dtype,
                       crs=f"EPSG:{g.epsg}", transform=g.transform, nodata=nodata, compress="deflate") as ds:
        ds.write(arr, 1)


KEYS = ("nbr", "nbr2", "scl", "filled", "reason")


def load_or_prepare(ring, a, o):
    """Composites are model-independent: cache them (--cache) so other models rerun instantly."""
    if a.cache and Path(a.cache).exists():
        z = np.load(a.cache, allow_pickle=False)
        x0, y0, w, h, epsg, res, area = z["grid"]
        g = P.Grid(x0, y0, int(w), int(h), int(epsg), z["aoi"], int(z["aoi"].sum()), float(area), res)
        meta = json.loads(str(z["meta"]))
        P.log(f"loaded composites from {a.cache}")
        return dict(grid=g, pre={k: z[f"pre_{k}"] for k in KEYS} | dict(used=meta["pre_used"]),
                    post={k: z[f"post_{k}"] for k in KEYS} | dict(used=meta["post_used"]),
                    tiles=meta["tiles"], options={**P.DEFAULTS, **o})
    r = P.prepare(ring, a.before, a.after, o)
    if a.cache:
        g = r["grid"]
        Path(a.cache).parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(a.cache, grid=np.array([g.x0, g.y0, g.w, g.h, g.epsg, g.res, g.area_km2]), aoi=g.aoi,
                            meta=np.array(json.dumps(dict(pre_used=r["pre"]["used"], post_used=r["post"]["used"],
                                                          tiles=r["tiles"], before=a.before, after=a.after))),
                            **{f"pre_{k}": r["pre"][k] for k in KEYS}, **{f"post_{k}": r["post"][k] for k in KEYS})
    return r


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--aoi", help="GeoJSON Polygon / Feature / FeatureCollection (EPSG:4326)")
    src.add_argument("--bbox", type=float, nargs=4, metavar=("W", "S", "E", "N"))
    ap.add_argument("--before", required=True)
    ap.add_argument("--after", required=True)
    ap.add_argument("--model", default=str(ROOT / "model.json"))
    ap.add_argument("--out", required=True, help="output folder")
    ap.add_argument("--name", default=None, help="label for the stats and quicklook")
    ap.add_argument("--no-smooth", action="store_true", help="skip the 3x3 majority filter")
    ap.add_argument("--window-days", type=int, default=P.DEFAULTS["window_days"])
    ap.add_argument("--max-scenes", type=int, default=P.DEFAULTS["max_scenes"])
    ap.add_argument("--aot-mode", choices=["nearest", "legacy"], default="nearest",
                    help="legacy = reproduce the pre-fix browser AOT read (diagnostics only)")
    ap.add_argument("--cache", help="npz for the composites (reused if present; must match AOI and dates)")
    ap.add_argument("--expect-ha", type=float, help="parity check: expected burned ha")
    ap.add_argument("--tol", type=float, default=0.03, help="relative tolerance for --expect-ha")
    a = ap.parse_args()

    ring = read_ring(a)
    model = json.loads(Path(a.model).read_text())
    o = dict(window_days=a.window_days, max_scenes=a.max_scenes, smooth=not a.no_smooth, aot_mode=a.aot_mode)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    r = load_or_prepare(ring, a, o)
    cls, dnbr = P.classify(r["grid"], r["pre"], r["post"], model, o["smooth"])
    r.update(cls=cls, dnbr=dnbr, stats=P.summarize(r["grid"], cls, dnbr))
    g, st = r["grid"], r["stats"]
    name = a.name or out.name
    summary = dict(
        name=name, before=a.before, after=a.after,
        aoi=dict(type="Polygon", coordinates=[ring]),
        tiles=r["tiles"], grid=dict(epsg=g.epsg, x0=g.x0, y0=g.y0, w=g.w, h=g.h, res=g.res, aoiPixels=g.aoi_count),
        stats=st, classes=P.CLASS_NAMES,
        scenes=dict(pre=r["pre"]["used"], post=r["post"]["used"]),
        options=r["options"], model=dict(name=model.get("name"), provenance=model.get("provenance")),
        runtime_s=round(time.time() - t0, 1),
    )
    if a.expect_ha:
        diff = float(st["burnedHa"]) / a.expect_ha - 1
        summary["parity"] = dict(expected_ha=a.expect_ha, got_ha=float(st["burnedHa"]), rel_diff=diff, tol=a.tol,
                                 passed=bool(abs(diff) <= a.tol))
    (out / "stats.json").write_text(json.dumps(summary, indent=2) + "\n")
    write_tif(out / "classes.tif", r["cls"], g, None)
    write_tif(out / "dnbr.tif", r["dnbr"], g, float("nan"))
    quicklook(out / "quicklook.png", r["cls"], r["dnbr"],
              f"{name}: {a.before} → {a.after} · {model.get('name')} · {st['burnedHa']:,.0f} ha burned · "
              f"{st['obscuredPct']:.1f}% obscured")
    sev = " · ".join(f"{k} {v:,.0f}" for k, v in st["severityHa"].items())
    P.log(f"\nBurned {st['burnedHa']:,.0f} ha ({st['burnedPctOfJudged']:.1f}% of clear) · area {st['aoiHa']:,.0f} ha · "
          f"judged {st['judgedHa']:,.0f} ha · water {st['waterHa']:,.0f} ha · obscured {st['obscuredPct']:.1f}%")
    P.log(f"Severity (ha): {sev}")
    P.log(f"Wrote {out}/stats.json, classes.tif, dnbr.tif, quicklook.png in {summary['runtime_s']} s")
    if "parity" in summary:
        p = summary["parity"]
        P.log(f"Parity: {p['got_ha']:,.0f} vs {p['expected_ha']:,.0f} ha ({100 * p['rel_diff']:+.2f}%) "
              f"-> {'PASS' if p['passed'] else 'FAIL'} (tol ±{100 * a.tol:.0f}%)")
        sys.exit(0 if p["passed"] else 1)


if __name__ == "__main__":
    main()
