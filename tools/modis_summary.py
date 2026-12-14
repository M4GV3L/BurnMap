#!/usr/bin/env python3
"""Collect every report/runs/*/modis_comparison.json into report/validation/modis_comparison.csv."""
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COLS = ["run", "model", "before", "after", "modis_months_missing", "cells_compared", "ours_burned_ha_20m",
        "ours_burned_cells_ha", "modis_burned_cells_ha", "agreement", "iou_burned", "f1_burned",
        "ours_share_of_modis_burned", "modis_share_of_ours_burned", "gaveau_burned_cells_ha",
        "ours_vs_gaveau_f1", "ours_vs_gaveau_iou", "modis_vs_gaveau_f1", "modis_vs_gaveau_iou"]


def main():
    rows = []
    for f in sorted(ROOT.glob("report/runs/*/modis_comparison.json")):
        d = json.loads(f.read_text())
        name = f.parent.name
        if name.endswith("_legacy_aot"):
            continue
        model = name.rsplit("_", 1)[1]
        r = dict(d, run=name.rsplit("_", 1)[0], model=model, modis_months_missing=" ".join(d["modis_months_missing"]))
        r.setdefault("f1_burned", 2 * d["tp"] / max(1, 2 * d["tp"] + d["fp"] + d["fn"]))
        g = d.get("gaveau_annual")
        if g:
            r.update(gaveau_burned_cells_ha=g["burned_cells_ha"],
                     ours_vs_gaveau_f1=g["ours_vs_gaveau"]["f1_burned"], ours_vs_gaveau_iou=g["ours_vs_gaveau"]["iou_burned"],
                     modis_vs_gaveau_f1=g["modis_vs_gaveau"]["f1_burned"], modis_vs_gaveau_iou=g["modis_vs_gaveau"]["iou_burned"])
        rows.append({k: (round(v, 4) if isinstance(v, float) else v) for k, v in r.items() if k in COLS})
    out = ROOT / "report" / "validation" / "modis_comparison.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", newline="") as fh:
        w = csv.DictWriter(fh, COLS)
        w.writeheader()
        w.writerows(rows)
    for r in rows:
        g = (f"  vs Gaveau F1 ours {r['ours_vs_gaveau_f1']:.3f} / MODIS {r['modis_vs_gaveau_f1']:.3f}"
             if "ours_vs_gaveau_f1" in r else "")
        print(f"{r['run']:36s} {r['model']:8s} ours {r['ours_burned_cells_ha']:8,.0f} MODIS {r['modis_burned_cells_ha']:8,.0f} ha "
              f"agree {r['agreement']:.3f} IoU {r['iou_burned']:.3f} missing [{r['modis_months_missing']}]{g}")
    print(f"-> {out}")


if __name__ == "__main__":
    main()
