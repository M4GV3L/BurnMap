#!/usr/bin/env python3
"""
Side-by-side figure for a 2026 AOI: starter burn map | trained burn map | dNBR (Phase 5).

  python tools/figure_testbox.py [STARTER_RUN TRAINED_RUN OUT_PNG]
  (default: the 2026 test box -> report/figures/testbox_2026_starter_vs_trained.png)
"""
import json
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import rasterio
from matplotlib.patches import Patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "train"))
import pipeline as P  # noqa: E402
from run_aoi import CLASS_RGBA, DNBR_STOPS, class_rgb, dnbr_rgb  # noqa: E402


def main():
    a = sys.argv[1:] or ["report/runs/testbox_2026_starter", "report/runs/testbox_2026_trained",
                         "report/figures/testbox_2026_starter_vs_trained.png"]
    s_run, t_run, out = ROOT / a[0], ROOT / a[1], ROOT / a[2]
    read = lambda p: rasterio.open(p).read(1)  # noqa: E731
    cs, ct, dn = read(s_run / "classes.tif"), read(t_run / "classes.tif"), read(t_run / "dnbr.tif")
    ss, ts = (json.loads((r / "stats.json").read_text()) for r in (s_run, t_run))
    if cs.shape != ct.shape or not np.array_equal(cs == P.OUTSIDE, ct == P.OUTSIDE):
        sys.exit("runs are on different grids")
    fig, ax = plt.subplots(1, 3, figsize=(15, 6.2), constrained_layout=True)
    ax[0].imshow(class_rgb(cs), interpolation="nearest")
    ax[0].set_title(f"Starter model: {ss['stats']['burnedHa']:,.0f} ha burned")
    ax[1].imshow(class_rgb(ct), interpolation="nearest")
    ax[1].set_title(f"Trained model (idn-logreg-v1): {ts['stats']['burnedHa']:,.0f} ha burned")
    ax[2].imshow(dnbr_rgb(dn, ct), interpolation="nearest")
    ax[2].set_title("dNBR (pre − post NBR)")
    from matplotlib.colors import LinearSegmentedColormap, Normalize
    lo, hi = DNBR_STOPS[0][0], DNBR_STOPS[-1][0]
    cmap = LinearSegmentedColormap.from_list("dnbr", [((v - lo) / (hi - lo), np.array(c) / 255) for v, c in DNBR_STOPS])
    cb = fig.colorbar(plt.cm.ScalarMappable(Normalize(lo, hi), cmap), ax=ax[2], orientation="horizontal",
                      fraction=0.05, pad=0.02)
    cb.set_ticks([-0.5, -0.1, 0.1, 0.27, 0.44, 0.66, 1.0])
    cb.ax.tick_params(labelsize=8)
    for x in ax:
        x.set_axis_off()
    names = {P.BURNED: "burned", P.UNBURNED: "unburned", P.CLOUD: "cloud/shadow", P.WATER: "water"}
    ax[0].legend(handles=[Patch(color=np.array(CLASS_RGBA[c][:3]) / 255, label=n) for c, n in names.items()],
                 loc="lower left", fontsize=9, framealpha=0.85)
    fig.suptitle(f"{ts['name']}: before {ts['before']}, after {ts['after']}; Sentinel-2 L2A, 20 m", fontsize=12)
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=120)
    print(f"-> {out}")


if __name__ == "__main__":
    main()
