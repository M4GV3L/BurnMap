#!/usr/bin/env python3
"""
Phase 5: independent test on the visually interpreted 2019 reference points
(Gaveau et al. 2021, Zenodo 4551243).

  python tools/validate_points.py extract [--workers 6]     # pipeline at each point (cached, resumable)
  python tools/validate_points.py score --model model.json  # our map vs Gaveau / official / MCD64A1

Sampling: every YES point that has a 2019 VIIRS hotspot within 1 km (window = first hotspot
- 3 d to last + 7 d, at most 60 d), plus a random 300 of the NO points (window 2019-07-31 ->
2019-10-31). YES points without a hotspot are excluded and counted.
Each point runs the app pipeline on a ~200 m box around it (3x3 majority included); the
class of the pixel holding the point is compared with the reference label.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from pyproj import Transformer

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "train"))
sys.path.insert(0, str(ROOT / "tools"))
import pipeline as P  # noqa: E402

REF = ROOT / "data" / "reference" / "Reference_dataset"
CACHE = ROOT / "data" / "cache" / "points"
OUT = ROOT / "report" / "validation"
N_NO, SEED, HALF_M = 300, 0, 100


def load_points():
    import shapefile
    r = shapefile.Reader(str(REF))
    out = []
    for sr in r.iterShapeRecords():
        d = sr.record.as_dict()
        x, y = sr.shape.points[0]
        out.append(dict(id=int(d["ID"]), lon=x, lat=y, ref=d["Reference"].upper() == "YES",
                        gaveau=d["C_SENTINEL"].lower() == "yes", official=d["C_OFFICIAL"].lower() == "yes",
                        mcd64a1=d["C_MCD64A1"].lower() == "yes"))
    return out


def plan():
    import firms
    pts = load_points()
    hs = firms.season(2019)
    lon, lat = hs.longitude.values, hs.latitude.values
    days = np.array([(d - dt.date(2019, 1, 1)).days for d in hs.acq_date])
    yes, no, no_hot = [], [], 0
    for p in pts:
        if p["ref"]:
            dx = (lon - p["lon"]) * 111_320 * np.cos(np.radians(p["lat"]))
            dy = (lat - p["lat"]) * 110_574
            m = dx * dx + dy * dy <= 1000 ** 2
            if not m.any():
                no_hot += 1
                continue
            d = np.sort(days[m])
            before = dt.date(2019, 1, 1) + dt.timedelta(days=int(d[0]) - 3)
            after = min(dt.date(2019, 1, 1) + dt.timedelta(days=int(d[-1]) + 7), before + dt.timedelta(days=60))
            yes.append(dict(p, before=before.isoformat(), after=after.isoformat()))
        else:
            no.append(dict(p, before="2019-07-31", after="2019-10-31"))
    rng = np.random.default_rng(SEED)
    no_s = [no[i] for i in sorted(rng.choice(len(no), min(N_NO, len(no)), replace=False))]
    meta = dict(n_points=len(pts), n_yes=sum(p["ref"] for p in pts), n_no=len(no), yes_without_hotspot=no_hot,
                yes_used=len(yes), no_used=len(no_s), no_sampling_fraction=len(no_s) / len(no))
    return yes + no_s, meta


def extract_one(p):
    f = CACHE / f"{p['id']}.npz"
    e = CACHE / f"{p['id']}.err.json"
    if f.exists() or e.exists():
        return
    dlat, dlon = HALF_M / 110_574, HALF_M / (111_320 * np.cos(np.radians(p["lat"])))
    ring = P.bbox_ring(p["lon"] - dlon, p["lat"] - dlat, p["lon"] + dlon, p["lat"] + dlat)
    try:
        r = P.prepare(ring, p["before"], p["after"])
    except Exception as ex:
        e.write_text(json.dumps(dict(error=str(ex)[:300])))
        return
    g, pre, post = r["grid"], r["pre"], r["post"]
    x, y = Transformer.from_crs(4326, g.epsg, always_xy=True).transform(p["lon"], p["lat"])
    col, row = int((x - g.x0) // g.res), int((g.y0 - y) // g.res)
    np.savez_compressed(f, **{f"pre_{k}": pre[k] for k in ("nbr", "nbr2", "scl", "filled", "reason")},
                        **{f"post_{k}": post[k] for k in ("nbr", "nbr2", "scl", "filled", "reason")},
                        aoi=g.aoi, rc=np.array([row, col]),
                        grid=np.array([g.x0, g.y0, g.w, g.h, g.epsg, g.res]))


def cmd_extract(a):
    CACHE.mkdir(parents=True, exist_ok=True)
    pts, meta = plan()
    (CACHE / "plan.json").write_text(json.dumps(dict(meta=meta, points=pts)))
    P.log(f"plan: {meta}")
    done = 0
    with ThreadPoolExecutor(a.workers) as ex:
        for _ in ex.map(extract_one, pts):
            done += 1
            if done % 25 == 0:
                P.log(f"points: {done}/{len(pts)}")
    P.log("extract done")


def ua_pa(pred, ref):
    pred, ref = np.asarray(pred, bool), np.asarray(ref, bool)
    tp = int((pred & ref).sum()); fp = int((pred & ~ref).sum()); fn = int((~pred & ref).sum()); tn = int((~pred & ~ref).sum())
    n = tp + fp + fn + tn
    return dict(n=n, overall_accuracy=(tp + tn) / max(1, n), users_accuracy_burned=tp / max(1, tp + fp),
                producers_accuracy_burned=tp / max(1, tp + fn), tp=tp, fp=fp, fn=fn, tn=tn)


def training_aoi_flags(pts):
    """True for points inside a 2019 training-fire AOI (patch bbox + 2 km): possible label leakage."""
    import math
    from shapely.geometry import Point, box, shape
    path = ROOT / "data" / "labels" / "fires_2019.geojson"
    if not path.exists():
        return [False] * len(pts)
    aois = []
    for f in json.loads(path.read_text())["features"]:
        w, s_, e, n = shape(f["geometry"]).bounds
        dx = 2000 / (111_320 * math.cos(math.radians((s_ + n) / 2)))
        dy = 2000 / 110_574
        aois.append(box(w - dx, s_ - dy, e + dx, n + dy))
    return [any(a.contains(Point(p["lon"], p["lat"])) for a in aois) for p in pts]


def cmd_score(a):
    model = json.loads(Path(a.model).read_text())
    plan_ = json.loads((CACHE / "plan.json").read_text())
    pts, meta = plan_["points"], plan_["meta"]
    rows = []
    for p in pts:
        f = CACHE / f"{p['id']}.npz"
        if not f.exists():
            rows.append(dict(p, ours="error"))
            continue
        z = np.load(f)
        gx0, gy0, gw, gh, epsg, res = z["grid"]
        g = P.Grid(gx0, gy0, int(gw), int(gh), int(epsg), z["aoi"], int(z["aoi"].sum()), 0.0, res)
        pre = {k: z[f"pre_{k}"] for k in ("nbr", "nbr2", "scl", "filled", "reason")}
        post = {k: z[f"post_{k}"] for k in ("nbr", "nbr2", "scl", "filled", "reason")}
        cls, _ = P.classify(g, pre, post, model, smooth=True)
        r, c = z["rc"]
        v = cls[r, c] if 0 <= r < g.h and 0 <= c < g.w else P.OUTSIDE
        ours = {P.BURNED: "burned", P.UNBURNED: "unburned", P.WATER: "water"}.get(int(v), "obscured")
        rows.append(dict(p, ours=ours))
    for r, flag in zip(rows, training_aoi_flags(rows)):
        r["in_training_aoi"] = flag
    judged = [r for r in rows if r["ours"] in ("burned", "unburned", "water")]
    obscured = sum(r["ours"] == "obscured" for r in rows)
    errors = sum(r["ours"] == "error" for r in rows)
    ref = [r["ref"] for r in judged]
    # NO points were subsampled: weight them by 1 / sampling fraction for population estimates
    w = np.array([1.0 if r["ref"] else 1 / meta["no_sampling_fraction"] for r in judged])

    def weighted(pred):
        pred, rf = np.asarray(pred, bool), np.asarray(ref, bool)
        tp = w[pred & rf].sum(); fp = w[pred & ~rf].sum(); fn = w[~pred & rf].sum(); tn = w[~pred & ~rf].sum()
        return dict(overall_accuracy=(tp + tn) / w.sum(), users_accuracy_burned=tp / max(1e-9, tp + fp),
                    producers_accuracy_burned=tp / max(1e-9, tp + fn))

    res = {}
    for name, pred in (("ours", [r["ours"] == "burned" for r in judged]),
                       ("gaveau_sentinel2", [r["gaveau"] for r in judged]),
                       ("official_klhk", [r["official"] for r in judged]),
                       ("mcd64a1", [r["mcd64a1"] for r in judged])):
        res[name] = dict(sample=ua_pa(pred, ref), weighted=weighted(pred))
    # same, without the points inside a 2019 training-fire AOI
    keep = np.array([not r["in_training_aoi"] for r in judged])
    full_ref, full_w = ref, w
    ref, w = [x for x, k in zip(full_ref, keep) if k], full_w[keep]
    pred = [r["ours"] == "burned" for r, k in zip(judged, keep) if k]
    res["ours_excluding_training_aois"] = dict(sample=ua_pa(pred, ref), weighted=weighted(pred), n=int(keep.sum()))
    ref, w = full_ref, full_w
    tag = Path(a.model).stem
    OUT.mkdir(parents=True, exist_ok=True)
    summary = dict(model=model.get("name"), meta=meta, points_planned=len(rows), judged=len(judged),
                   obscured=obscured, obscured_share=obscured / max(1, len(rows) - errors), errors=errors,
                   judged_in_training_aoi=int(sum(r["in_training_aoi"] for r in judged)),
                   judged_yes=sum(ref), judged_no=len(ref) - sum(ref), results=res,
                   note="Accuracy over judged points (clear on both dates). 'weighted' re-weights the subsampled NO "
                        "points by 1/sampling fraction. Burned = YES.")
    (OUT / f"reference_points_{tag}.json").write_text(json.dumps(summary, indent=1))
    with open(OUT / f"reference_points_{tag}.csv", "w", newline="") as fh:
        wr = csv.DictWriter(fh, ["id", "lon", "lat", "ref", "before", "after", "ours", "gaveau", "official", "mcd64a1",
                                 "in_training_aoi"],
                            extrasaction="ignore")
        wr.writeheader()
        wr.writerows(rows)
    P.log(f"{tag}: judged {len(judged)} of {len(rows)} (obscured {obscured}, errors {errors})")
    for k, v in res.items():
        s, wt = v["sample"], v["weighted"]
        P.log(f"  {k:17s} OA {s['overall_accuracy']:.3f} (weighted {wt['overall_accuracy']:.3f})  "
              f"UA {s['users_accuracy_burned']:.3f}  PA {s['producers_accuracy_burned']:.3f} "
              f"(weighted UA {wt['users_accuracy_burned']:.3f})")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["extract", "score"])
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--model", default=str(ROOT / "model.json"))
    a = ap.parse_args()
    cmd_extract(a) if a.cmd == "extract" else cmd_score(a)


if __name__ == "__main__":
    main()
