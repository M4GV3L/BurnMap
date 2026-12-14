"""Phase 2 outputs: report/fires_summary.csv and report/fires_overview.png from data/labels/fires_<year>.geojson.

Usage: .venv/Scripts/python tools/fires_report.py
"""
import csv
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import shapefile

ROOT = Path(__file__).resolve().parents[1]
YEARS = {2019: ("CV / model selection", "#d95f02"), 2023: ("one-shot test", "#1b9e77")}
COLS = ["key", "year", "split", "province", "area_ha", "before", "after", "n_hotspots", "hotspot_span_d",
        "clear_frac", "tiles", "lon", "lat"]


def centre(geom):
    pts = [p for ring in (geom["coordinates"] if geom["type"] == "Polygon" else
                          [r for poly in geom["coordinates"] for r in poly]) for p in ring]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2


def main():
    rows = []
    for year, (split, _) in YEARS.items():
        for f in json.loads((ROOT / "data" / "labels" / f"fires_{year}.geojson").read_text())["features"]:
            p = f["properties"]
            lon, lat = centre(f["geometry"])
            rows.append(dict(key=p["key"], year=year, split=split, province=p["province"], area_ha=p["area_ha"],
                             before=p["before"], after=p["after"], n_hotspots=p["n_hotspots"],
                             hotspot_span_d=p["hotspot_span_d"], clear_frac=round(p["clear_frac"], 3),
                             tiles=" ".join(p["tiles"]), lon=round(lon, 4), lat=round(lat, 4)))
    out = ROOT / "report"
    with open(out / "fires_summary.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, COLS)
        w.writeheader()
        w.writerows(rows)

    fig, ax = plt.subplots(figsize=(12, 5.2), dpi=150)
    r = shapefile.Reader(str(ROOT / "data" / "admin" / "ne_10m_admin_1_states_provinces"))
    names = [f[0] for f in r.fields[1:]]
    for sr in r.iterShapeRecords():
        rec = dict(zip(names, sr.record))
        if rec.get("adm0_a3") != "IDN":
            continue
        pts, parts = sr.shape.points, list(sr.shape.parts) + [len(sr.shape.points)]
        for a, b in zip(parts[:-1], parts[1:]):
            xs, ys = zip(*pts[a:b])
            ax.fill(xs, ys, facecolor="#f2f2f2", edgecolor="#9a9a9a", linewidth=0.3)
    for year, (split, colour) in YEARS.items():
        sel = [x for x in rows if x["year"] == year]
        ax.scatter([x["lon"] for x in sel], [x["lat"] for x in sel], s=[12 + x["area_ha"] / 60 for x in sel],
                   c=colour, alpha=0.8, edgecolors="white", linewidths=0.5,
                   label=f"{year} ({split}): {len(sel)} fires, {sum(x['area_ha'] for x in sel):,.0f} ha")
    ax.set_xlim(94.5, 141.5)
    ax.set_ylim(-11.5, 6.5)
    ax.set_aspect("equal")
    ax.set_xlabel("Longitude (°E)")
    ax.set_ylabel("Latitude (°)")
    ax.set_title("Labelled fires (Gaveau et al. burned area, FIRMS-dated); marker size ∝ burned area")
    ax.legend(loc="lower left", frameon=False)
    fig.tight_layout()
    fig.savefig(out / "fires_overview.png")
    print(f"{len(rows)} fires -> report/fires_summary.csv, report/fires_overview.png")


if __name__ == "__main__":
    main()
