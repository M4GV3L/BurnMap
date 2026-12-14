#!/usr/bin/env python3
"""
NASA FIRMS active-fire downloads (VIIRS 375 m), cached under data/firms/.

  python tools/firms.py --year 2019            # Indonesia, whole year, SNPP + NOAA-20 (SP)
  python tools/firms.py --bbox W S E N --start 2026-07-01 --end 2026-10-31 --sources VIIRS_NOAA20_NRT

The MAP_KEY is read from .env (FIRMS_MAP_KEY) and never written to logs or outputs.
Every 1-5 day response is cached as its own CSV, so reruns are free and resumable.
"""
from __future__ import annotations

import argparse
import datetime as dt
import io
import sys
import time
import urllib.request
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "data" / "firms"
API = "https://firms.modaps.eosdis.nasa.gov/api/area/csv/{key}/{src}/{bbox}/{days}/{date}"
INDONESIA = (94.9, -11.1, 141.1, 6.2)
SP_SOURCES = ("VIIRS_SNPP_SP", "VIIRS_NOAA20_SP")


def map_key():
    for line in (ROOT / ".env").read_text().splitlines():
        if line.startswith("FIRMS_MAP_KEY="):
            k = line.split("=", 1)[1].strip()
            if k:
                return k
    sys.exit("FIRMS_MAP_KEY missing in .env")


def _get(url, tries=5):
    for i in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=180) as r:
                return r.read().decode()
        except Exception as e:
            if i == tries - 1:
                raise RuntimeError(f"FIRMS request failed: {type(e).__name__}") from None
            time.sleep(5 * (i + 1))


def fetch(src, bbox, start: dt.date, end: dt.date, key=None, quiet=False):
    """All detections from src in bbox for start..end (inclusive), as a DataFrame."""
    key = key or map_key()
    CACHE.mkdir(parents=True, exist_ok=True)
    tag = "_".join(f"{v:g}" for v in bbox)
    frames, d = [], start
    while d <= end:
        days = min(5, (end - d).days + 1)
        f = CACHE / f"{src}_{tag}_{d}_{days}.csv"
        if not f.exists():
            txt = _get(API.format(key=key, src=src, bbox=",".join(f"{v:g}" for v in bbox), days=days, date=d))
            if not txt.startswith(("latitude", "country_id")):
                raise RuntimeError(f"unexpected FIRMS response for {src} {d}: {txt[:120]!r}")
            f.write_text(txt)
            if not quiet:
                print(f"  {src} {d} +{days}d: {txt.count(chr(10)) - 1} rows", file=sys.stderr, flush=True)
        df = pd.read_csv(f)
        if len(df):
            df["source"] = src
            frames.append(df)
        d += dt.timedelta(days=days)
    if not frames:
        return pd.DataFrame(columns=["latitude", "longitude", "acq_date", "source"])
    out = pd.concat(frames, ignore_index=True)
    out["acq_date"] = pd.to_datetime(out["acq_date"]).dt.date
    return out


def season(year, bbox=INDONESIA, sources=SP_SOURCES):
    return pd.concat([fetch(s, bbox, dt.date(year, 1, 1), dt.date(year, 12, 31)) for s in sources], ignore_index=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--year", type=int)
    ap.add_argument("--bbox", type=float, nargs=4)
    ap.add_argument("--start")
    ap.add_argument("--end")
    ap.add_argument("--sources", nargs="+", default=list(SP_SOURCES))
    a = ap.parse_args()
    if a.year:
        df = season(a.year, tuple(a.bbox) if a.bbox else INDONESIA, a.sources)
    else:
        df = pd.concat([fetch(s, tuple(a.bbox), dt.date.fromisoformat(a.start), dt.date.fromisoformat(a.end))
                        for s in a.sources], ignore_index=True)
    print(f"{len(df):,} detections", file=sys.stderr)


if __name__ == "__main__":
    main()
