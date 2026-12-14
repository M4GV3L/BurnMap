#!/usr/bin/env python3
"""
BurnMap trainer: Indonesian burned-area labels (Gaveau et al.) -> pixel classifier for the app.

  python train/train.py cv            # grouped CV on 2019 fires (models x hyperparameters x thresholds)
  python train/train.py select        # pick the model from the CV results -> report/metrics/selection.json
  python train/train.py test          # ONE test on 2023 fires (every model family, chosen configs)
  python train/train.py final         # retrain the chosen model on 2019 + 2023, write model.json / model.js
  python train/train.py evaluate --model models/x.json --year 2023     # score any model JSON

Inputs: data/labels/fires_<year>.geojson and the per-fire caches from train/extract.py.

Labels (per fire grid, among pixels the app would classify = clear on both dates, not water):
  burned   = Gaveau value == 1 inside the patch, eroded 60 m
  unburned = AOI (patch bbox + 2 km) minus everything within 60 m of the patch or of ANY pixel
             burned in that year's Gaveau map (value >= 1), minus pixels within 500 m of a VIIRS
             hotspot dated between the fire's before and after dates (likely burns the map missed)
Scoring uses every labelled pixel after the app's 3x3 majority filter.

Models: dNBR >= 0.10 (USGS low severity); best dNBR threshold chosen on the training folds;
the starter model; logistic regression; Random Forest; XGBoost.
Selection: 5-fold GroupKFold by fire on 2019 fires only. Test: 2023 fires, once.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import sys
import time
from pathlib import Path

import numpy as np
from scipy import ndimage

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "train"))
import pipeline as P  # noqa: E402

LABELS = ROOT / "data" / "labels"
CACHE = ROOT / "data" / "cache" / "fires"
METRICS = ROOT / "report" / "metrics"
FEATURES = P.FEATURES
EXTRA = ["preNBR2", "postNBR2"]  # candidate extra features (from bands the app already reads)
EDGE_PX = 3          # 60 m at 20 m
HOT_M = 500
N_PER_CLASS = 5000   # training pixels per class per fire
THRESHOLDS = np.round(np.arange(0.20, 0.801, 0.05), 2)
SEED = 0
FAMILY_ORDER = ["dnbr_0.10", "dnbr_best", "starter", "logreg", "rf", "xgb"]  # simplest/smallest first


def log(*a):
    P.log(*a)


# ---- data ---------------------------------------------------------------------------
def fire_keys(year):
    fc = json.loads((LABELS / f"fires_{year}.geojson").read_text())
    return [(f["properties"]["key"], f["properties"]) for f in fc["features"]]


def load_fire(key, props, extra=False):
    with np.load(CACHE / f"{key}.npz") as z:
        valid, patch, gv, hd = z["valid"], z["patch"], z["gaveau"], z["hot_dist"]
        pre_n, post_n = z["pre_nbr"].astype(np.float64), z["post_nbr"].astype(np.float64)
        pre_n2, post_n2 = z["pre_nbr2"].astype(np.float64), z["post_nbr2"].astype(np.float64)
        res = float(z["grid"][5])
    f = dict(dNBR=pre_n - post_n, postNBR=post_n, preNBR=pre_n, dNBR2=pre_n2 - post_n2,
             preNBR2=pre_n2, postNBR2=post_n2)
    names = FEATURES + (EXTRA if extra else [])
    burned = ndimage.binary_erosion(patch & (gv == 1), iterations=EDGE_PX) & valid
    excl = ndimage.binary_dilation(patch | (gv >= 1), iterations=EDGE_PX)
    unburned = valid & ~excl & (hd > HOT_M)
    idx = np.flatnonzero(valid)
    lab = np.full(idx.size, -1, np.int8)
    lab[burned.ravel()[idx]] = 1
    lab[unburned.ravel()[idx]] = 0
    # float32 = exactly what the tree libraries see (they cast to float32); fine for logreg metrics
    X = np.stack([f[k].ravel()[idx] for k in names], axis=-1).astype(np.float32)
    return dict(key=key, props=props, shape=valid.shape, idx=idx, X=X, lab=lab,
                in_patch=patch.ravel()[idx], patch_ha=float(patch.sum()) * res * res / 1e4,
                pixel_ha=res * res / 1e4, names=names)


def load_year(year, extra=False):
    t = time.time()
    fires = [load_fire(k, p, extra) for k, p in fire_keys(year)]
    nb = sum(int((f["lab"] == 1).sum()) for f in fires)
    nu = sum(int((f["lab"] == 0).sum()) for f in fires)
    log(f"{year}: {len(fires)} fires, {nb:,} burned + {nu:,} unburned labelled px ({time.time() - t:.0f} s)")
    return fires


def sample(fires, rng, n=N_PER_CLASS):
    Xs, ys = [], []
    for f in fires:
        for c in (1, 0):
            ii = np.flatnonzero(f["lab"] == c)
            if ii.size:
                ii = rng.choice(ii, min(n, ii.size), replace=False)
                Xs.append(f["X"][ii])
                ys.append(np.full(ii.size, c, np.int8))
    return np.concatenate(Xs), np.concatenate(ys)


# ---- models -------------------------------------------------------------------------
class DnbrFixed:
    kind, threshold = "dnbr_0.10", 0.10
    def __init__(self, threshold=0.10): self.threshold = threshold
    def fit(self, fires, rng): return self
    def score(self, X): return X[:, 0].astype(np.float64)
    def params(self): return {}


class DnbrBest:
    kind = "dnbr_best"
    def __init__(self, threshold=0.10): self.threshold = threshold
    def fit(self, fires, rng):
        """dNBR threshold maximising F1 over all labelled pixels of the training fires (unsmoothed)."""
        s = np.concatenate([f["X"][f["lab"] >= 0, 0] for f in fires]).astype(np.float64)
        y = np.concatenate([f["lab"][f["lab"] >= 0] for f in fires])
        o = np.argsort(-s)
        s, y = s[o], y[o]
        tp, fp = np.cumsum(y == 1), np.cumsum(y == 0)
        f1 = 2 * tp / (tp + fp + (y == 1).sum())
        last = np.r_[s[1:] != s[:-1], True]  # cut only between distinct values
        self.threshold = float(s[np.argmax(np.where(last, f1, -1))])
        return self
    def score(self, X): return X[:, 0].astype(np.float64)
    def params(self): return {}


class Starter:
    kind = "starter"
    def __init__(self, threshold=None):
        self.m = json.loads((ROOT / "models" / "starter-logreg-v1.json").read_text())
        self.threshold = self.m["threshold"]
    def fit(self, fires, rng): return self
    def score(self, X): return P.predict_proba(self.m, X[:, :4])
    def params(self): return {}


class LogReg:
    kind = "logreg"
    def __init__(self, C=1.0, threshold=0.5):
        self.C, self.threshold = C, threshold
    def fit(self, fires, rng):
        from sklearn.linear_model import LogisticRegression
        X, y = sample(fires, rng)
        X = X.astype(np.float64)
        self.mean, self.std = X.mean(0), X.std(0) + 1e-9
        self.clf = LogisticRegression(alpha=1 / self.C, max_iter=5000).fit((X - self.mean) / self.std, y)
        return self
    def score(self, X): return P.predict_proba(self.to_json(), X)
    def params(self): return dict(C=self.C)
    def to_json(self):
        return dict(type="logistic_regression", features=None, mean=self.mean.tolist(), std=self.std.tolist(),
                    coef=self.clf.coef_[0].tolist(), intercept=float(self.clf.intercept_[0]), threshold=self.threshold)


class Forest:
    kind = "rf"
    def __init__(self, n_estimators=60, max_depth=10, min_samples_leaf=20, threshold=0.5):
        self.p = dict(n_estimators=n_estimators, max_depth=max_depth, min_samples_leaf=min_samples_leaf)
        self.threshold = threshold
    def fit(self, fires, rng):
        from sklearn.ensemble import RandomForestClassifier
        X, y = sample(fires, rng)
        self.clf = RandomForestClassifier(**self.p, max_features=2, n_jobs=-1,
                                          random_state=int(rng.integers(1 << 30))).fit(X, y)
        return self
    def score(self, X): return self.clf.predict_proba(X.astype(np.float32))[:, 1]
    def params(self): return dict(self.p)
    def to_json(self):
        trees = []
        for est in self.clf.estimators_:
            t = est.tree_
            v = t.value[:, 0, :]
            leaf = t.children_left == -1
            pb = np.where(leaf, v[:, 1] / np.maximum(v.sum(1), 1e-300), 0.0)
            trees.append(dict(feature=np.where(leaf, -1, t.feature).tolist(),
                              threshold=np.where(leaf, 0.0, t.threshold).tolist(),
                              left=t.children_left.tolist(), right=t.children_right.tolist(),
                              value=pb.tolist()))
        return dict(type="random_forest", op="le", features=None, threshold=self.threshold, trees=trees)


class Boost:
    kind = "xgb"
    def __init__(self, n_estimators=200, max_depth=4, learning_rate=0.1, threshold=0.5):
        self.p = dict(n_estimators=n_estimators, max_depth=max_depth, learning_rate=learning_rate)
        self.threshold = threshold
    def fit(self, fires, rng):
        import xgboost as xgb
        X, y = sample(fires, rng)
        self.clf = xgb.XGBClassifier(**self.p, subsample=0.8, tree_method="hist",
                                     random_state=int(rng.integers(1 << 30)), n_jobs=-1).fit(X, y)
        return self
    def score(self, X): return self.clf.predict_proba(X.astype(np.float32))[:, 1]
    def params(self): return dict(self.p)
    def to_json(self, X_probe):
        j = json.loads(self.clf.get_booster().save_raw("json"))
        trees = []
        for t in j["learner"]["gradient_booster"]["model"]["trees"]:
            left, right = t["left_children"], t["right_children"]
            leaf = [l == -1 for l in left]
            trees.append(dict(feature=[-1 if lf else f for lf, f in zip(leaf, t["split_indices"])],
                              threshold=[0.0 if lf else c for lf, c in zip(leaf, t["split_conditions"])],
                              left=left, right=right,
                              value=[c if lf else 0.0 for lf, c in zip(leaf, t["split_conditions"])]))
        m = dict(type="gradient_boosted_trees", op="lt", features=None, threshold=self.threshold, trees=trees)
        # base margin: derived from the booster's own margin output, not from its config string
        Xp = np.asarray(X_probe, np.float32)
        margin = self.clf.get_booster().inplace_predict(Xp, predict_type="margin").astype(np.float64)
        diffs = margin - tree_sum(m, Xp)
        m["base_margin"] = float(np.median(diffs))
        if np.abs(diffs - m["base_margin"]).max() > 1e-4:
            raise RuntimeError(f"XGBoost base margin not constant: spread {np.ptp(diffs):.2e}")
        return m


def tree_sum(m, X):
    """Python reference evaluator for exported tree models (same comparison rules as engine.js)."""
    X32 = np.asarray(X, np.float32)
    out = np.zeros(X32.shape[0])
    for t in m["trees"]:
        feat, thr = np.array(t["feature"]), np.array(t["threshold"])
        if m["op"] == "lt":
            thr = thr.astype(np.float32)
        left, right, val = np.array(t["left"]), np.array(t["right"]), np.array(t["value"])
        node = np.zeros(X32.shape[0], int)
        active = feat[node] >= 0
        while active.any():
            rows = np.flatnonzero(active)
            n = node[rows]
            x = X32[rows, feat[n]]
            go_left = (x < thr[n]) if m["op"] == "lt" else (x <= thr[n])
            node[rows] = np.where(go_left, left[n], right[n])
            active = feat[node] >= 0
        out += val[node]
    return out


def model_proba(m, X):
    """P(burned) from a model JSON (all types)."""
    t = m.get("type", "logistic_regression")
    if t == "logistic_regression":
        return P.predict_proba(m, X)
    s = tree_sum(m, X)
    if t == "random_forest":
        return s / len(m["trees"])
    return 1 / (1 + np.exp(-(s + m["base_margin"])))


# ---- scoring ------------------------------------------------------------------------
def smoothed(f, pred):
    """The app's 3x3 majority over a fire's predictions (valid pixels; others don't vote)."""
    cls = np.zeros(f["shape"], np.uint8).ravel()
    cls[f["idx"]] = np.where(pred, P.BURNED, P.UNBURNED)
    return P.majority(cls.reshape(f["shape"])).ravel()[f["idx"]] == P.BURNED


def counts(f, pred):
    lab = f["lab"]
    tp = int(((lab == 1) & pred).sum()); fn = int(((lab == 1) & ~pred).sum())
    fp = int(((lab == 0) & pred).sum()); tn = int(((lab == 0) & ~pred).sum())
    return dict(tp=tp, fp=fp, fn=fn, tn=tn, mapped_patch_ha=float((pred & f["in_patch"]).sum()) * f["pixel_ha"],
                patch_ha=f["patch_ha"], false_alarm_ring_ha=fp * f["pixel_ha"])


def metrics(c):
    tp, fp, fn, tn = c["tp"], c["fp"], c["fn"], c["tn"]
    prec, rec = tp / max(1, tp + fp), tp / max(1, tp + fn)
    return dict(precision=prec, recall=rec, f1=2 * prec * rec / max(1e-12, prec + rec),
                iou=tp / max(1, tp + fp + fn), accuracy=(tp + tn) / max(1, tp + fp + fn + tn))


def pool(cs):
    keys = ("tp", "fp", "fn", "tn", "mapped_patch_ha", "patch_ha", "false_alarm_ring_ha")
    return {k: sum(c[k] for c in cs) for k in keys}


def score_fires(fires, scores, thrs):
    thrs = thrs if isinstance(thrs, list) else [thrs] * len(fires)
    rows = []
    for f, s, t in zip(fires, scores, thrs):
        c = counts(f, smoothed(f, s >= t))
        rows.append(dict(fire=f["key"], province=f["props"]["province"], **c, **metrics(c)))
    tot = pool(rows)
    return rows, dict(**tot, **metrics(tot))


# ---- CV -----------------------------------------------------------------------------
GRID = ([("dnbr_0.10", DnbrFixed, {}), ("dnbr_best", DnbrBest, {}), ("starter", Starter, {})]
        + [("logreg", LogReg, dict(C=c)) for c in (0.1, 1.0, 10.0)]
        + [("rf", Forest, dict(n_estimators=25, max_depth=d, min_samples_leaf=20)) for d in (8, 10)]
        + [("xgb", Boost, dict(n_estimators=n, max_depth=d, learning_rate=0.15)) for n in (50, 80) for d in (3, 4)]
        # larger references, over the browser budget: show what the budget costs, never shipped
        + [("rf", Forest, dict(n_estimators=60, max_depth=12, min_samples_leaf=20)),
           ("xgb", Boost, dict(n_estimators=300, max_depth=6, learning_rate=0.1))])
OVER_BUDGET = [("rf", dict(n_estimators=60, max_depth=12, min_samples_leaf=20)),
               ("xgb", dict(n_estimators=300, max_depth=6, learning_rate=0.1))]


def in_budget(kind, params):
    return (kind, params) not in OVER_BUDGET


FIXED_THR = {"dnbr_0.10", "dnbr_best", "starter"}
PER_FIRE_COLS = ["fire", "province", "f1", "iou", "precision", "recall", "accuracy", "mapped_patch_ha", "patch_ha",
                 "false_alarm_ring_ha", "tp", "fp", "fn", "tn"]


def folds(n, k=5):
    order = np.random.default_rng(SEED).permutation(n)
    return [set(order[i::k].tolist()) for i in range(k)]


def fmt(v):
    return f"{v:.4f}" if isinstance(v, float) else v


def cmd_cv(a):
    fires = load_year(2019, extra=a.extra)
    METRICS.mkdir(parents=True, exist_ok=True)
    F = folds(len(fires))
    results = []
    for kind, cls, params in GRID:
        if a.only and kind not in a.only:
            continue
        t = time.time()
        rng = np.random.default_rng(SEED)
        scores, fold_thr = [None] * len(fires), [None] * len(fires)
        for test_idx in F:
            m = cls(**params).fit([fires[i] for i in range(len(fires)) if i not in test_idx], rng)
            for i in test_idx:
                scores[i], fold_thr[i] = m.score(fires[i]["X"]), m.threshold
        if kind in FIXED_THR:  # fixed, or chosen inside each training fold
            rows, pooled = score_fires(fires, scores, fold_thr)
            best = dict(threshold=float(np.mean(fold_thr)), per_fire=rows, pooled=pooled,
                        fold_thresholds=sorted(set(map(float, fold_thr))))
        else:  # probability threshold chosen on the pooled out-of-fold predictions
            best = None
            for thr in THRESHOLDS:
                rows, pooled = score_fires(fires, scores, float(thr))
                if best is None or pooled["f1"] > best["pooled"]["f1"]:
                    best = dict(threshold=float(thr), per_fire=rows, pooled=pooled)
        mean_f1 = float(np.mean([r["f1"] for r in best["per_fire"]]))
        results.append(dict(kind=kind, params=params, mean_fire_f1=mean_f1, extra=a.extra,
                            in_budget=in_budget(kind, params), **best))
        pl = best["pooled"]
        log(f"{kind:10s} {json.dumps(params):58s} thr {best['threshold']:.3f}  pooled F1 {pl['f1']:.3f} "
            f"IoU {pl['iou']:.3f} P {pl['precision']:.3f} R {pl['recall']:.3f}  mean-fire F1 {mean_f1:.3f} "
            f"({time.time() - t:.0f} s)")
    tag = "_extra" if a.extra else ""
    (METRICS / f"cv_2019_all{tag}.json").write_text(json.dumps(results, indent=1))
    fam = family_best(results)
    with open(METRICS / f"cv_2019_summary{tag}.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["model", "params", "threshold", "f1", "iou", "precision", "recall", "accuracy", "mean_fire_f1",
                    "mapped_patch_ha", "patch_ha", "false_alarm_ring_ha"])
        for r in fam.values():
            p = r["pooled"]
            w.writerow([r["kind"], json.dumps(r["params"])] + [fmt(float(x)) for x in (
                r["threshold"], p["f1"], p["iou"], p["precision"], p["recall"], p["accuracy"], r["mean_fire_f1"],
                p["mapped_patch_ha"], p["patch_ha"], p["false_alarm_ring_ha"])])
    with open(METRICS / f"cv_2019_per_fire{tag}.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["model"] + PER_FIRE_COLS)
        for r in fam.values():
            for row in r["per_fire"]:
                w.writerow([r["kind"]] + [fmt(row[c]) for c in PER_FIRE_COLS])
    log(f"wrote {METRICS}/cv_2019_*{tag}")


def family_best(results):
    fam = {}
    for r in results:
        if not in_budget(r["kind"], r["params"]):
            continue
        if r["kind"] not in fam or r["pooled"]["f1"] > fam[r["kind"]]["pooled"]["f1"]:
            fam[r["kind"]] = r
    return {k: fam[k] for k in FAMILY_ORDER if k in fam}


def cmd_select(a):
    """Best pooled CV F1; a simpler/smaller family wins if within 0.01 F1 and 0.01 IoU of the best."""
    fam = family_best(json.loads((METRICS / "cv_2019_all.json").read_text()))
    trained = [k for k in ("logreg", "rf", "xgb") if k in fam]
    top = max(trained, key=lambda k: fam[k]["pooled"]["f1"])
    pick = next(k for k in trained if fam[top]["pooled"]["f1"] - fam[k]["pooled"]["f1"] <= 0.01
                and fam[top]["pooled"]["iou"] - fam[k]["pooled"]["iou"] <= 0.01)
    base = max(("dnbr_0.10", "dnbr_best"), key=lambda k: fam[k]["pooled"]["f1"])
    sel = dict(kind=pick, params=fam[pick]["params"], threshold=fam[pick]["threshold"],
               rule="best pooled 2019 grouped-CV F1; simpler family preferred within 0.01 F1 and IoU",
               best_by_f1=top, best_baseline=base,
               beats_baseline_by_f1=fam[pick]["pooled"]["f1"] - fam[base]["pooled"]["f1"],
               family_best={k: dict(params=v["params"], threshold=v["threshold"], pooled=v["pooled"],
                                    mean_fire_f1=v["mean_fire_f1"]) for k, v in fam.items()})
    (METRICS / "selection.json").write_text(json.dumps(sel, indent=1))
    log(f"selected {pick} {fam[pick]['params']} thr {fam[pick]['threshold']} "
        f"(best by F1: {top}); beats best dNBR baseline ({base}) by {sel['beats_baseline_by_f1']:+.3f} F1")


def build(kind, params, threshold):
    cls = {k: c for k, c, _ in GRID}[kind]
    m = cls(**params)
    if threshold is not None:
        m.threshold = threshold
    return m


def cmd_test(a):
    sel = json.loads((METRICS / "selection.json").read_text())
    out_json = METRICS / "test_2023.json"
    if out_json.exists() and not a.force:
        sys.exit("test_2023.json exists: the 2023 test is run once (use --force only to regenerate identical output)")
    train, test = load_year(2019), load_year(2023)
    out, rows_all = [], []
    for kind, cfg in sel["family_best"].items():
        rng = np.random.default_rng(SEED)
        m = build(kind, cfg["params"], None if kind == "dnbr_best" else cfg["threshold"]).fit(train, rng)
        rows, pooled = score_fires(test, [m.score(f["X"]) for f in test], m.threshold)
        mean_f1 = float(np.mean([r["f1"] for r in rows]))
        out.append(dict(kind=kind, params=cfg["params"], threshold=m.threshold, pooled=pooled, mean_fire_f1=mean_f1))
        rows_all += [dict(model=kind, **r) for r in rows]
        log(f"TEST 2023 {kind:10s} thr {m.threshold:.3f}  F1 {pooled['f1']:.3f} IoU {pooled['iou']:.3f} "
            f"P {pooled['precision']:.3f} R {pooled['recall']:.3f}  mean-fire F1 {mean_f1:.3f}")
    out_json.write_text(json.dumps(dict(run_at=dt.datetime.now().isoformat(timespec="seconds"),
                                        chosen=sel["kind"], results=out), indent=1))
    with open(METRICS / "test_2023_per_fire.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["model"] + PER_FIRE_COLS)
        for r in rows_all:
            w.writerow([r["model"]] + [fmt(r[c]) for c in PER_FIRE_COLS])
    with open(METRICS / "test_2023_summary.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["model", "threshold", "f1", "iou", "precision", "recall", "accuracy", "mean_fire_f1",
                    "mapped_patch_ha", "patch_ha", "false_alarm_ring_ha"])
        for r in out:
            p = r["pooled"]
            w.writerow([r["kind"]] + [fmt(float(x)) for x in (r["threshold"], p["f1"], p["iou"], p["precision"],
                        p["recall"], p["accuracy"], r["mean_fire_f1"], p["mapped_patch_ha"], p["patch_ha"],
                        p["false_alarm_ring_ha"])])
    log(f"wrote {out_json}")


def export(m, names, probe):
    j = m.to_json(probe) if isinstance(m, Boost) else m.to_json()
    j["features"] = list(names)
    return j


def write_model(j, out: Path):
    txt = json.dumps(j, separators=(",", ":"))
    out.write_text(txt + "\n")
    out.with_suffix(".js").write_text(
        "// Generated from model.json by train/train.py; loaded as a script so the app also works from file://\n"
        f"window.BURNSCAN_MODEL = {txt};\n")


def cmd_final(a):
    sel = json.loads((METRICS / "selection.json").read_text())
    test = next(r for r in json.loads((METRICS / "test_2023.json").read_text())["results"] if r["kind"] == sel["kind"])
    fires = load_year(2019) + load_year(2023)
    m = build(sel["kind"], sel["params"], sel["threshold"]).fit(fires, np.random.default_rng(SEED))
    probe = np.concatenate([f["X"][:: max(1, f["X"].shape[0] // 300)] for f in fires])
    j = export(m, FEATURES, probe)
    cv = sel["family_best"][sel["kind"]]["pooled"]
    name = f"idn-{sel['kind']}-v1"
    j = dict(name=name, provenance=(
        f"Trained on Indonesian burns: {len(fires)} fires from the Gaveau et al. burned-area maps (2019 + 2023, "
        f"CC BY 4.0), dated with NASA FIRMS VIIRS. Grouped CV (2019) F1 {cv['f1']:.2f}, IoU {cv['iou']:.2f}; "
        f"held-out 2023 test F1 {test['pooled']['f1']:.2f}, IoU {test['pooled']['iou']:.2f}. "
        f"Threshold {sel['threshold']:.2f}. Trained {dt.date.today().isoformat()}."), **j)
    dmax = float(np.abs(model_proba(j, probe) - m.score(probe)).max())
    log(f"export check: max |p_json - p_model| = {dmax:.2e} over {len(probe):,} pixels")
    if dmax > 1e-5:
        raise RuntimeError("exported model does not reproduce the trained model")
    rng = np.random.default_rng(SEED + 1)
    base = np.concatenate([f["X"][rng.choice(f["X"].shape[0], min(300, f["X"].shape[0]), replace=False)] for f in fires])
    Xt = np.concatenate([base[rng.choice(len(base), min(8000, len(base)), replace=False)].astype(np.float64),
                         edge_vectors(j, base, rng, 2000)])
    write_fixture("shipped_model", j, m.score, Xt)
    write_model(j, ROOT / "model.json")
    (ROOT / "models" / f"{name}.json").write_text(json.dumps(j, separators=(",", ":")) + "\n")
    log(f"wrote model.json / model.js ({(ROOT / 'model.json').stat().st_size / 1e6:.2f} MB) and models/{name}.json")


FIXTURES = ROOT / "tests" / "fixtures"


def edge_vectors(j, base, rng, n):
    """Feature vectors sitting exactly on, and one float32 step either side of, split thresholds."""
    out = []
    trees = j.get("trees") or []
    for _ in range(n if trees else 0):
        t = trees[rng.integers(len(trees))]
        splits = [k for k, f in enumerate(t["feature"]) if f >= 0]
        if not splits:
            continue
        k = splits[rng.integers(len(splits))]
        f, thr = t["feature"][k], np.float32(t["threshold"][k])
        x = base[rng.integers(len(base))].astype(np.float64).copy()
        x[f] = float([np.nextafter(thr, np.float32(-np.inf)), thr, np.nextafter(thr, np.float32(np.inf))][rng.integers(3)])
        out.append(x)
    return np.array(out).reshape(-1, base.shape[1])


def write_fixture(name, j, lib_proba, X):
    FIXTURES.mkdir(parents=True, exist_ok=True)
    p = lib_proba(X)
    (FIXTURES / f"{name}.json").write_text(json.dumps(dict(
        model=j, X=X.tolist(), p=[float(v) for v in p],
        label=[int(v >= j.get("threshold", 0.5)) for v in p]), separators=(",", ":")))
    log(f"fixture {name}: {len(X):,} vectors, {(FIXTURES / f'{name}.json').stat().st_size / 1e6:.1f} MB")


def cmd_fixtures(a):
    """Synthetic RF / XGBoost / logreg fixtures: test the browser evaluators independently of the data."""
    rng = np.random.default_rng(SEED)
    n = 6000
    X = np.column_stack([rng.normal(0.15, 0.25, n), rng.normal(0.3, 0.25, n), rng.normal(0.45, 0.2, n),
                         rng.normal(0.05, 0.1, n)])
    y = ((X[:, 0] + 0.5 * X[:, 3] - 0.2 * X[:, 1] + rng.normal(0, 0.08, n)) > 0.15).astype(int)
    fake = [dict(X=X.astype(np.float32), lab=y.astype(np.int8))]
    for kind, m in (("rf", Forest(n_estimators=25, max_depth=8, min_samples_leaf=5)),
                    ("xgb", Boost(n_estimators=40, max_depth=4)), ("logreg", LogReg(C=1.0))):
        m.fit(fake, np.random.default_rng(SEED))
        j = export(m, FEATURES, X[:2000])
        Xt = np.concatenate([X[:3000], edge_vectors(j, X, rng, 2000)])
        write_fixture(f"synthetic_{kind}", j, m.score, Xt)


def cmd_evaluate(a):
    m = json.loads(Path(a.model).read_text())
    fires = load_year(a.year)
    k = len(m["features"])
    rows, pooled = score_fires(fires, [model_proba(m, f["X"][:, :k]) for f in fires], m.get("threshold", 0.5))
    log(f"{a.model} on {a.year}: F1 {pooled['f1']:.3f} IoU {pooled['iou']:.3f} "
        f"P {pooled['precision']:.3f} R {pooled['recall']:.3f}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["cv", "select", "test", "final", "evaluate", "fixtures"])
    ap.add_argument("--extra", action="store_true", help="cv: add candidate features " + ", ".join(EXTRA))
    ap.add_argument("--only", nargs="*", help="cv: only these model kinds")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--model")
    ap.add_argument("--year", type=int, default=2023)
    a = ap.parse_args()
    dict(cv=cmd_cv, select=cmd_select, test=cmd_test, final=cmd_final, evaluate=cmd_evaluate,
         fixtures=cmd_fixtures)[a.cmd](a)


if __name__ == "__main__":
    main()
