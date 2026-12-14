#!/usr/bin/env python3
"""
BurnScan model trainer.

Fits the burned / unburned pixel classifier used by the BurnScan web app from real
fire perimeters, using exactly the same Sentinel-2 pipeline as the browser
(same bucket, scene choice, cloud / smoke masking, offset handling and features).

Input: a GeoJSON FeatureCollection of fire perimeters (EPSG:4326). Each feature needs
  properties.before  'YYYY-MM-DD'  a date shortly before ignition
  properties.after   'YYYY-MM-DD'  a date after containment
  properties.name    optional label
Good sources: NIFC WFIGS / InterAgency Fire Perimeter History (US), MTBS (US),
CWFIS / NBAC (Canada), EFFIS (Europe).

Labels: pixels well inside a perimeter = burned, pixels in a ring outside it =
unburned; a band either side of the line is ignored (perimeters are imprecise,
and unburned islands inside them are real).

Usage
  python train.py perimeters.geojson                 # train, write ../model.json + ../model.js
  python train.py perimeters.geojson --evaluate ../model.json   # score an existing model only
  python train.py perimeters.geojson --cache features.npz      # reuse extracted pixels on reruns
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

import numpy as np
import rasterio
from pyproj import Transformer
from rasterio.features import rasterize
from scipy import ndimage
from shapely.geometry import box, mapping, shape

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pipeline as P  # noqa: E402  shared with tools/run_aoi.py; mirrors engine.js
from pipeline import FEATURES, PIXEL_HA, SCL_WATER, log, shp_transform  # noqa: E402

DEFAULTS = {k: v for k, v in P.DEFAULTS.items() if k != "smooth"}


def process_fire(feat, o, buffer_m, edge_m):
    props = feat["properties"]
    name = props.get("name") or props.get("NAME") or props.get("IncidentName") or "fire"
    before = dt.date.fromisoformat(props["before"])
    after = dt.date.fromisoformat(props["after"])
    perim = shape(feat["geometry"])
    log(f"\n== {name}  ({before} -> {after})")

    # AOI = perimeter bbox + buffer (in degrees, approximately)
    lat = perim.centroid.y
    dlat, dlon = buffer_m / 111_320, buffer_m / (111_320 * np.cos(np.radians(lat)))
    minx, miny, maxx, maxy = perim.bounds
    ring = P.bbox_ring(minx - dlon, miny - dlat, maxx + dlon, maxy + dlat)
    try:
        r = P.prepare(ring, before, after, o)
    except RuntimeError as e:
        log(f"   {e}: skipped")
        return None
    g, pre, post = r["grid"], r["pre"], r["post"]
    X = P.feature_matrix(pre, post)

    # labels from the perimeter
    to_utm = Transformer.from_crs(4326, g.epsg, always_xy=True).transform
    pu = shp_transform(to_utm, perim)
    inside = rasterize([mapping(pu)], out_shape=(g.h, g.w), transform=g.transform, fill=0, default_value=1).astype(bool)
    e = max(1, int(round(edge_m / P.RES)))
    core_in = ndimage.binary_erosion(inside, iterations=e)
    core_out = ~ndimage.binary_dilation(inside, iterations=e)
    valid = (g.aoi & pre["filled"] & post["filled"]
             & (pre["scl"] != SCL_WATER) & (post["scl"] != SCL_WATER))
    clear_frac = (pre["filled"] & post["filled"])[inside].mean() if inside.any() else 0
    log(f"   perimeter {inside.sum() * PIXEL_HA:,.0f} ha, {clear_frac:.0%} clear on both dates")
    return dict(name=name, X=X, valid=valid, burned=core_in & valid, unburned=core_out & valid,
                inside=inside, perim_ha=float(inside.sum() * PIXEL_HA), clear_inside=float(clear_frac))


# ---- model ----------------------------------------------------------------------------
def predict(model, X):
    return P.predict_proba(model, X)


def fit(Xs, ys, C=1.0):
    from sklearn.linear_model import LogisticRegression
    X, y = np.concatenate(Xs), np.concatenate(ys)
    mean, std = X.mean(0), X.std(0) + 1e-9
    clf = LogisticRegression(C=C, max_iter=2000).fit((X - mean) / std, y)
    return dict(mean=mean.tolist(), std=std.tolist(), coef=clf.coef_[0].tolist(), intercept=float(clf.intercept_[0]))


def scores(y, p):
    tp, fp = int(((p == 1) & (y == 1)).sum()), int(((p == 1) & (y == 0)).sum())
    fn, tn = int(((p == 0) & (y == 1)).sum()), int(((p == 0) & (y == 0)).sum())
    prec, rec = tp / max(1, tp + fp), tp / max(1, tp + fn)
    return dict(accuracy=(tp + tn) / max(1, len(y)), precision=prec, recall=rec,
                f1=2 * prec * rec / max(1e-9, prec + rec))


def sample(fire, n, rng):
    out_X, out_y = [], []
    for lab, mask in ((1, fire["burned"]), (0, fire["unburned"])):
        idx = np.flatnonzero(mask)
        if idx.size:
            idx = rng.choice(idx, min(n, idx.size), replace=False)
            out_X.append(fire["X"].reshape(-1, len(FEATURES))[idx])
            out_y.append(np.full(idx.size, lab))
    return np.concatenate(out_X), np.concatenate(out_y)


def evaluate(model, fires, label):
    log(f"\n{label}")
    log(f"  {'fire':28s} {'perimeter ha':>12s} {'mapped ha*':>11s} {'acc':>6s} {'prec':>6s} {'rec':>6s}")
    allY, allP = [], []
    for f in fires:
        X = f["X"].reshape(-1, len(FEATURES))
        lab = (f["burned"] | f["unburned"]).ravel()
        p = (predict(model, X) >= model.get("threshold", 0.5)).astype(int)
        y = f["burned"].ravel()[lab].astype(int)
        s = scores(y, p[lab])
        mapped = (p.reshape(f["valid"].shape) & f["valid"]).sum() * PIXEL_HA
        log(f"  {f['name'][:28]:28s} {f['perim_ha']:12,.0f} {mapped:11,.0f} {s['accuracy']:6.3f} {s['precision']:6.3f} {s['recall']:6.3f}")
        allY.append(y); allP.append(p[lab])
    tot = scores(np.concatenate(allY), np.concatenate(allP))
    log(f"  overall accuracy {tot['accuracy']:.3f}  precision {tot['precision']:.3f}  recall {tot['recall']:.3f}  F1 {tot['f1']:.3f}")
    log("  *mapped ha = all clear pixels in the AOI classed burned (no smoothing); perimeters include unburned islands")
    return tot


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("perimeters", help="GeoJSON FeatureCollection with before/after properties")
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent.parent / "model.json"))
    ap.add_argument("--evaluate", metavar="MODEL_JSON", help="only score an existing model")
    ap.add_argument("--cache", metavar="NPZ", help="cache extracted pixels here (reused if present)")
    ap.add_argument("--samples", type=int, default=20000, help="max pixels per class per fire")
    ap.add_argument("--buffer-m", type=float, default=2000, help="unburned ring width around each perimeter")
    ap.add_argument("--edge-m", type=float, default=60, help="ignore this band either side of the perimeter line")
    ap.add_argument("--C", type=float, default=1.0, help="inverse L2 regularisation strength")
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    o = dict(DEFAULTS)
    rng = np.random.default_rng(a.seed)

    fires = None
    if a.cache and Path(a.cache).exists():
        z = np.load(a.cache, allow_pickle=True)
        fires = list(z["fires"])
        log(f"loaded {len(fires)} fires from {a.cache}")
    if fires is None:
        fc = json.loads(Path(a.perimeters).read_text())
        fires = [f for f in (process_fire(ft, o, a.buffer_m, a.edge_m) for ft in fc["features"]) if f]
        if a.cache:
            np.savez_compressed(a.cache, fires=np.array(fires, dtype=object))
    if not fires:
        sys.exit("no usable fires")

    if a.evaluate:
        evaluate(json.loads(Path(a.evaluate).read_text()), fires, f"Evaluating {a.evaluate}")
        return

    # leave-one-fire-out cross-validation (honest estimate of performance on a new fire)
    if len(fires) >= 2:
        cv = []
        for i, held in enumerate(fires):
            tr = [sample(f, a.samples, rng) for j, f in enumerate(fires) if j != i]
            m = fit([t[0] for t in tr], [t[1] for t in tr], a.C) | {"features": FEATURES, "threshold": 0.5}
            cv.append(evaluate(m, [held], f"Fold {i + 1}/{len(fires)}: held out {held['name']}"))
        log(f"\nLeave-one-fire-out mean F1 {np.mean([c['f1'] for c in cv]):.3f}, "
            f"accuracy {np.mean([c['accuracy'] for c in cv]):.3f}")

    tr = [sample(f, a.samples, rng) for f in fires]
    m = fit([t[0] for t in tr], [t[1] for t in tr], a.C)
    model = {
        "name": f"logreg-{dt.date.today().isoformat()}",
        "type": "logistic_regression",
        "provenance": f"Trained by train/train.py on {len(fires)} fire perimeter(s): "
                      + ", ".join(f["name"] for f in fires)[:400],
        "features": FEATURES, **m, "threshold": 0.5,
    }
    evaluate(model, fires, "Final model on training fires (optimistic)")
    out = Path(a.out)
    out.write_text(json.dumps(model, indent=2) + "\n")
    out.with_suffix(".js").write_text(
        "// Generated from model.json — loaded as a script so the app also works from file://\n"
        f"window.BURNSCAN_MODEL = {json.dumps(model, indent=2)};\n")
    log(f"\nwrote {out} and {out.with_suffix('.js')}")


if __name__ == "__main__":
    main()
