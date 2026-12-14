"""
BurnMap shared pipeline: the Python twin of engine.js.

Everything here mirrors engine.js step for step (scene discovery, offset rule, grid,
masking, compositing, features, model, water exclusion, 3x3 majority, stats), so a
model trained in Python behaves the same in the browser.

INVARIANT: keep in sync with engine.js. Any change to masking, compositing, features
or model evaluation must go into both files and pass the parity checks.

Scope: native 20 m only (engine.js overview levels 0); all scenes must share one UTM
zone (either hemisphere). Larger or multi-zone AOIs fail with a clear message.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import re
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import mgrs as mgrslib
import numpy as np
import rasterio
from pyproj import Transformer
from rasterio.windows import Window
from scipy import ndimage
from shapely.geometry import shape

# ---- constants: keep in sync with engine.js -----------------------------------------
BUCKET = "https://sentinel-cogs.s3.us-west-2.amazonaws.com"
PREFIX = "sentinel-s2-l2a-cogs"
RES = 20
PIXEL_HA = RES * RES / 10000
MAX_PIXELS = 16_000_000
MIN_REFL, DARK_SUM = 1e-4, 0.02
SCL_NODATA, SCL_SAT, SCL_WATER, SCL_SNOW = 0, 1, 6, 11
SCL_CLOUDY = (3, 8, 9, 10)
FEATURES = ["dNBR", "postNBR", "preNBR", "dNBR2"]
DEFAULTS = dict(window_days=20, max_scenes=4, max_cloud=95, aot_threshold=0.6, cloud_buffer=2, smooth=True)
SCENE_RE = re.compile(r"/(S2[A-D])_(\d{1,2}[C-X][A-Z]{2})_(\d{8})_(\d+)_L2A/$")

# output classes (engine.js C)
OUTSIDE, UNBURNED, BURNED, CLOUD, SMOKE, NODATA, WATER, SNOW = range(8)
CLASS_NAMES = ["outside", "unburned", "burned", "cloud / shadow", "smoke / haze",
               "no usable imagery", "water", "snow / ice"]
# USGS dNBR severity classes for burned pixels (app.js SEV)
SEVERITY = [("high", 0.66, math.inf), ("mod_high", 0.44, 0.66), ("mod_low", 0.27, 0.44),
            ("low", 0.10, 0.27), ("below_0.10", -math.inf, 0.10)]

GDAL_ENV = dict(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif",
                GDAL_HTTP_MULTIRANGE="YES", GDAL_HTTP_MERGE_CONSECUTIVE_RANGES="YES",
                VSI_CACHE="TRUE", GDAL_HTTP_MAX_RETRY="4", GDAL_HTTP_RETRY_DELAY="1")


try:
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def shp_transform(fn, geom):
    """Reproject a shapely geometry with a pyproj transform function."""
    import shapely
    return shapely.transform(geom, lambda xy: np.column_stack(fn(xy[:, 0], xy[:, 1])))


def fetch(url: str) -> bytes:
    last = None
    for _ in range(3):
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                return r.read()
        except Exception as e:  # transient network errors
            last = e
    raise last


import functools


@functools.lru_cache(maxsize=50_000)
def fetch_cached(url: str) -> bytes:
    """Bucket listings and scene JSON don't change within a run; many small AOIs share them."""
    return fetch(url)


def utm_epsg_of(lon, lat):
    zone = min(60, math.floor((lon + 180) / 6) + 1)
    return (32700 if lat < 0 else 32600) + zone


zone_of = lambda epsg: epsg % 100
is_south = lambda epsg: epsg // 100 == 327


def bbox_ring(w, s, e, n):
    """Ring in the order Leaflet's L.rectangle gives it (SW, NW, NE, SE), open."""
    return [[w, s], [w, n], [e, n], [e, s]]


def ring_contains(ring, x, y):
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def bbox_of(ring):
    xs, ys = [p[0] for p in ring], [p[1] for p in ring]
    return min(xs), min(ys), max(xs), max(ys)


def aoi_samples(ring, n=15):
    w, s, e, nn = bbox_of(ring)
    pts = []
    for i in range(n):
        for j in range(n):
            x, y = w + (i + 0.5) / n * (e - w), s + (j + 0.5) / n * (nn - s)
            if ring_contains(ring, x, y):
                pts.append((x, y))
    return pts or [((w + e) / 2, (s + nn) / 2)]


# ---- scene discovery ----------------------------------------------------------------
@dataclass
class Scene:
    id: str
    tile_id: str
    date: dt.date
    cloud: float
    epsg: int
    geometry: object
    bands: dict
    offset_flag: bool
    offset_checked: bool = False
    coverage: float = 0.0


def mgrs_tile(lon, lat):
    s = mgrslib.MGRS().toMGRS(lat, lon, MGRSPrecision=0)
    s = s.decode() if isinstance(s, bytes) else s
    m = re.match(r"^(\d{1,2})([C-X])([A-Z]{2})$", s)
    if not m:
        raise ValueError(f"no MGRS tile for {lon},{lat}")
    return dict(zone=int(m[1]), band=m[2], sq=m[3], id=s)


def candidate_tiles(ring):
    """MGRS tiles under a ~0.22 deg lattice inside the AOI plus points along its edge (engine.js run step 1)."""
    w, s, e, n = bbox_of(ring)
    step = 0.22
    pts = []
    x = w
    while x <= e + step:
        y = s
        while y <= n + step:
            px, py = min(x, e), min(y, n)
            if ring_contains(ring, px, py):
                pts.append((px, py))
            y += step
        x += step
    for i in range(len(ring)):
        a, b = ring[i], ring[(i + 1) % len(ring)]
        k = max(1, math.ceil(math.hypot(b[0] - a[0], b[1] - a[1]) / step))
        pts += [(a[0] + (b[0] - a[0]) * t / k, a[1] + (b[1] - a[1]) * t / k) for t in range(k)]
    pts.append(((w + e) / 2, (s + n) / 2))
    out = {}

    def add(x, y):
        try:
            t = mgrs_tile(x, y)
            out.setdefault(t["id"], t)
        except Exception:
            pass

    # within 1 deg of a zone edge, also the neighbour zone's tile (engine.js does the same):
    # the archive may hold only that zone's tiles there (e.g. no 50MJ*; 49MH* covers 114.0-114.3E)
    for x, y in pts:
        add(x, y)
        west = -180 + math.floor((x + 180) / 6) * 6
        if x - west < 1 and west > -180:
            add(west - 0.01, y)
        if west + 6 - x < 1 and west + 6 < 180:
            add(west + 6.01, y)
    return list(out.values())


def list_scenes(tile, start: dt.date, end: dt.date) -> list[Scene]:
    months, d = [], dt.date(start.year, start.month, 1)
    while d <= end:
        months.append((d.year, d.month))
        d = dt.date(d.year + (d.month == 12), d.month % 12 + 1, 1)
    best = {}
    for y, m in months:
        p = f"{PREFIX}/{tile['zone']}/{tile['band']}/{tile['sq']}/{y}/{m}/"
        xml = fetch_cached(f"{BUCKET}/?list-type=2&delimiter=/&prefix={p}").decode()
        for pref in re.findall(r"<Prefix>([^<]+)</Prefix>", xml):
            mm = SCENE_RE.search(pref)
            if not mm:
                continue
            plat, _, ymd, seq = mm.groups()
            date = dt.date(int(ymd[:4]), int(ymd[4:6]), int(ymd[6:]))
            if start <= date <= end and (plat + ymd not in best or best[plat + ymd][1] < int(seq)):
                best[plat + ymd] = (pref, int(seq), date)

    def load(v):
        pref, _, date = v
        sid = pref.rstrip("/").split("/")[-1]
        try:
            j = json.loads(fetch_cached(f"{BUCKET}/{pref}{sid}.json"))
            return _parse_item(j, date)
        except Exception:
            return None  # a broken item shouldn't sink the whole run (engine.js does the same)

    def _parse_item(j, date):
        p = j["properties"]

        def band(k):
            rb = (j["assets"][k].get("raster:bands") or [{}])[0]
            return dict(href=j["assets"][k]["href"], scale=rb.get("scale", 1), offset=rb.get("offset", 0))

        epsg = p.get("proj:epsg") or int(str(p.get("proj:code", ":0")).split(":")[1])
        return Scene(j["id"], j["id"].split("_")[1], date, p.get("eo:cloud_cover", 0) or 0, epsg, shape(j["geometry"]),
                     {"nir": band("nir08"), "swir1": band("swir16"), "swir2": band("swir22"),
                      "scl": band("scl"), "aot": band("aot")},
                     p.get("earthsearch:boa_offset_applied") is True)

    with ThreadPoolExecutor(8) as ex:
        items = [s for s in ex.map(load, best.values()) if s]
    return sorted(items, key=lambda s: s.date)


def discover(ring, before: dt.date, after: dt.date, o):
    """Scenes for both periods whose footprint bbox touches the AOI bbox (engine.js run step 2)."""
    W = dt.timedelta(days=o["window_days"])
    w, s, e, n = bbox_of(ring)
    samples = aoi_samples(ring, 30)
    tiles = candidate_tiles(ring)
    log(f"Searching {len(tiles)} tile(s): {', '.join(t['id'] for t in tiles)}")
    pre, post, used_tiles = [], [], []
    for t in tiles:
        ps = [sc for sc in list_scenes(t, before - W, before) if _touches(sc, w, s, e, n)]
        qs = [sc for sc in list_scenes(t, after, after + W) if _touches(sc, w, s, e, n)]
        for sc in ps + qs:
            sc.coverage = sum(sc.geometry.contains(_pt(x, y)) for x, y in samples) / len(samples)
        pre += ps
        post += qs
        if ps or qs:
            used_tiles.append(t["id"])
    if not pre:
        raise RuntimeError(f"No Sentinel-2 scenes in the {o['window_days']} days up to {before}")
    if not post:
        raise RuntimeError(f"No Sentinel-2 scenes in the {o['window_days']} days from {after}")
    log(f"{len(pre)} before-scenes and {len(post)} after-scenes over {len(used_tiles)} tile(s)")
    return pre, post, used_tiles


def _pt(x, y):
    from shapely.geometry import Point
    return Point(x, y)


def _touches(sc, w, s, e, n):
    bw, bs, be, bn = sc.geometry.bounds
    return bw <= e and be >= w and bs <= n and bn >= s


def resolve_offset(s: Scene):
    """Same rule as engine.js: trust a true flag, otherwise verify from the smallest B12 overview."""
    if s.offset_checked:
        return
    s.offset_checked = True
    applied = s.offset_flag or s.bands["swir2"]["offset"] == 0
    if not applied:
        try:
            with rasterio.open(s.bands["swir2"]["href"]) as ds:
                ovs = ds.overviews(1)
                f = ovs[-1] if ovs else 1
                d = ds.read(1, out_shape=(max(1, ds.height // f), max(1, ds.width // f)))
            nz = d[d > 0]
            if nz.size and (nz < 900).mean() > 0.02:
                applied = True
                log(f"    note: {s.id}: offset flag false but pixels show it removed, not subtracting")
        except Exception:
            pass
    if applied:
        for b in s.bands.values():
            if b["offset"] < 0:
                b["offset"] = 0


# ---- grid ---------------------------------------------------------------------------
@dataclass
class Grid:
    x0: float
    y0: float
    w: int
    h: int
    epsg: int
    aoi: np.ndarray = field(repr=False)
    aoi_count: int = 0
    area_km2: float = 0.0
    res: float = RES

    @property
    def pixel_ha(self):
        return self.res * self.res / 1e4

    @property
    def transform(self):
        return rasterio.transform.from_origin(self.x0, self.y0, self.res, self.res)


_origin_cache: dict = {}


def tile_origin(href):
    if href not in _origin_cache:
        with rasterio.open(href) as ds:
            _origin_cache[href] = (ds.transform.c, ds.transform.f, ds.width, ds.height, ds.transform.a)
    return _origin_cache[href]


def pick_zone(ring, pre, post):
    """Python grids are single-zone (engine.js reprojects other zones into the AOI-centre zone).
    Use the AOI-centre zone when its scenes alone cover the AOI in both periods (then results
    match engine.js whenever no other-zone scene touches the AOI); otherwise the other zone
    if it alone covers it. Returns (pre, post, note)."""
    w, s, e, n = bbox_of(ring)
    home = zone_of(utm_epsg_of((w + e) / 2, (s + n) / 2))
    samples = aoi_samples(ring, 30)

    def cov(scs):
        return sum(any(sc.geometry.contains(_pt(x, y)) for sc in scs) for x, y in samples) / len(samples)

    zones = [home] + sorted({zone_of(sc.epsg) for sc in pre + post} - {home})
    for z in zones:
        a = [sc for sc in pre if zone_of(sc.epsg) == z]
        b = [sc for sc in post if zone_of(sc.epsg) == z]
        if a and b and cov(a) >= 0.98 and cov(b) >= 0.98:
            dropped = len(pre) + len(post) - len(a) - len(b)
            note = None
            if z != home:
                note = f"Python grid uses UTM zone {z}: the AOI's own zone {home} has no full tile coverage here"
            elif dropped:
                note = f"Python grid is single-zone: ignoring {dropped} scene(s) from other zones (browser would mosaic them)"
            return a, b, note
    raise RuntimeError("no single UTM zone covers the AOI in both periods; the Python runner needs one zone")


def build_grid(ring, scenes, zone=None) -> Grid:
    """engine.js buildGrid at level 0: UTM zone of the AOI centre, snapped to a same-zone tile.
    zone overrides the AOI-centre zone (see pick_zone)."""
    w, s, e, n = bbox_of(ring)
    lon, lat = (w + e) / 2, (s + n) / 2
    epsg = utm_epsg_of(lon, lat)
    if zone is not None and zone != zone_of(epsg):
        epsg = (32700 if lat < 0 else 32600) + zone
    zone = zone_of(epsg)
    tf = Transformer.from_crs(4326, epsg, always_xy=True)
    dense = []
    for i in range(len(ring)):
        a, b = ring[i], ring[(i + 1) % len(ring)]
        dense += [(a[0] + (b[0] - a[0]) * k / 16, a[1] + (b[1] - a[1]) * k / 16) for k in range(16)]
    ux, uy = tf.transform([p[0] for p in dense], [p[1] for p in dense])
    u_ring = list(zip(ux, uy))
    area = 0.0
    j = len(u_ring) - 1
    for i in range(len(u_ring)):
        area += (u_ring[j][0] + u_ring[i][0]) * (u_ring[j][1] - u_ring[i][1])
        j = i
    area_km2 = abs(area / 2) / 1e6
    min_x, min_y, max_x, max_y = min(ux), min(uy), max(ux), max(uy)

    same = [sc for sc in scenes if zone_of(sc.epsg) == zone]
    other = sorted({zone_of(sc.epsg) for sc in scenes} - {zone})
    if other:
        raise RuntimeError(f"AOI needs scenes from UTM zone(s) {other} besides {zone}; "
                           "this Python runner supports one zone only (the browser reprojects).")
    if not same:
        raise RuntimeError("no same-zone scene to snap the grid to")
    same.sort(key=lambda sc: (0 if is_south(sc.epsg) == is_south(epsg) else 1, -sc.coverage))
    ox, oy, _, _, res = tile_origin(same[0].bands["scl"]["href"])
    if abs(res - RES) > 1e-6:
        raise RuntimeError(f"unexpected SCL resolution {res}")
    oy += 0 if is_south(same[0].epsg) == is_south(epsg) else (-1e7 if is_south(same[0].epsg) else 1e7)
    px = math.ceil((max_x - min_x) / res + 1) * math.ceil((max_y - min_y) / res + 1)
    if px > MAX_PIXELS:
        raise RuntimeError(f"AOI needs {px:,} pixels at 20 m (limit {MAX_PIXELS:,}, about 6,400 km2). "
                           "The browser would switch to a coarser overview; this runner supports 20 m only.")
    x0 = ox + math.floor((min_x - ox) / res) * res
    y0 = oy - math.floor((oy - max_y) / res) * res
    gw, gh = math.ceil((max_x - x0) / res), math.ceil((y0 - min_y) / res)

    # AOI membership per pixel centre (scanline fill, as engine.js)
    aoi = np.zeros((gh, gw), bool)
    for r in range(gh):
        y = y0 - (r + 0.5) * res
        xs = []
        j = len(u_ring) - 1
        for i in range(len(u_ring)):
            (xi, yi), (xj, yj) = u_ring[i], u_ring[j]
            if (yi > y) != (yj > y):
                xs.append(xi + (y - yi) * (xj - xi) / (yj - yi))
            j = i
        xs.sort()
        for k in range(0, len(xs) - 1, 2):
            c0 = max(0, math.ceil((xs[k] - x0) / res - 0.5))
            c1 = min(gw - 1, math.floor((xs[k + 1] - x0) / res - 0.5))
            if c1 >= c0:
                aoi[r, c0:c1 + 1] = True
    return Grid(x0, y0, gw, gh, epsg, aoi, int(aoi.sum()), area_km2, res)


def scene_patch(sc: Scene, g: Grid):
    """Integer-shift patch of a same-zone scene in the grid (engine.js scenePatch 'shift' mode)."""
    ox, oy, w, h, res = tile_origin(sc.bands["scl"]["href"])
    if zone_of(sc.epsg) != zone_of(g.epsg):
        raise RuntimeError(f"scene {sc.id} is in another UTM zone")
    oy += 0 if is_south(sc.epsg) == is_south(g.epsg) else (-1e7 if is_south(sc.epsg) else 1e7)
    fx, fy = (g.x0 - ox) / res, (oy - g.y0) / res
    if abs(res - g.res) > 1e-6 or abs(fx - round(fx)) > 1e-3 or abs(fy - round(fy)) > 1e-3:
        raise RuntimeError(f"scene {sc.id} is not aligned with the grid")
    gx, gy = round(fx), round(fy)
    sx0, sy0 = max(0, gx), max(0, gy)
    sx1, sy1 = min(w, gx + g.w), min(h, gy + g.h)
    if sx1 <= sx0 or sy1 <= sy0:
        return None
    return dict(c0=sx0 - gx, r0=sy0 - gy, cw=sx1 - sx0, rh=sy1 - sy0, win=Window(sx0, sy0, sx1 - sx0, sy1 - sy0))


def read_band(sc: Scene, key, patch, dtype, aot_mode="nearest"):
    """Band values for every patch pixel. Bands coarser than SCL (AOT is 60 m) are sampled
    nearest-neighbour at the pixel centre; all bands of a tile share its origin.
    aot_mode="legacy" reproduces the pre-fix engine.js read (20 m window coordinates
    applied to the 60 m image, zeros outside it); diagnostics only."""
    with rasterio.open(sc.bands[key]["href"]) as ds:
        ratio = ds.transform.a / RES
        win = patch["win"]
        if abs(ratio - 1) < 1e-9:
            return ds.read(1, window=win).astype(dtype, copy=False)
        if aot_mode == "legacy":
            return ds.read(1, window=win, boundless=True, fill_value=0).astype(dtype, copy=False)
        cols = np.floor((np.arange(win.col_off, win.col_off + win.width) + 0.5) / ratio).astype(int)
        rows = np.floor((np.arange(win.row_off, win.row_off + win.height) + 0.5) / ratio).astype(int)
        sub = ds.read(1, window=Window(cols[0], rows[0], cols[-1] - cols[0] + 1, rows[-1] - rows[0] + 1))
        return sub[np.ix_(rows - rows[0], cols - cols[0])].astype(dtype, copy=False)


# ---- compositing --------------------------------------------------------------------
def composite(scenes, target: dt.date, g: Grid, o, pool: ThreadPoolExecutor | None = None):
    """engine.js composite: passes visited closest-first, scenes of one pass in parallel,
    each AOI pixel filled from the first scene where it is clear (claim, then confirm)."""
    nbr = np.zeros((g.h, g.w), np.float32)
    nbr2 = np.zeros((g.h, g.w), np.float32)
    scl = np.zeros((g.h, g.w), np.uint8)
    filled = np.zeros((g.h, g.w), np.uint8)
    reason = np.full((g.h, g.w), NODATA, np.uint8)
    filled_count = 0
    buffer_px = round(o["cloud_buffer"] * RES / g.res)
    tnum = lambda d: (d - target).days
    ordered = sorted((s for s in scenes if s.cloud <= o["max_cloud"]), key=lambda s: (abs(tnum(s.date)), s.id))
    groups = []
    for s in ordered:
        if groups and groups[-1][0].date == s.date:
            groups[-1].append(s)
        else:
            groups.append([s])
    per_tile, used = {}, []
    smoke_px = [0]
    own_pool = pool is None
    pool = pool or ThreadPoolExecutor(8)
    try:
        for group in groups:
            if filled_count >= g.aoi_count * 0.998:
                break
            todo = [s for s in group if per_tile.get(s.tile_id, 0) < o["max_scenes"]]
            if not todo:
                continue
            log(f"  {group[0].date} · {len(todo)} scene(s) ({', '.join(s.tile_id for s in todo)})")

            def load_mask(s):
                resolve_offset(s)
                patch = scene_patch(s, g)
                if patch is None:
                    return None
                return s, patch, read_band(s, "scl", patch, np.uint8), read_band(s, "aot", patch, np.uint16, o.get("aot_mode", "nearest"))

            masks = list(pool.map(load_mask, todo))
            contrib = []
            for m in masks:  # sequential, in pass order: earlier scenes win
                if m is None:
                    continue
                s, patch, sclw, aotw = m
                reg = (slice(patch["r0"], patch["r0"] + patch["rh"]), slice(patch["c0"], patch["c0"] + patch["cw"]))
                cloudy = np.isin(sclw, SCL_CLOUDY)
                if buffer_px > 0:
                    cloudy = ndimage.maximum_filter(cloudy.astype(np.uint8), size=2 * buffer_px + 1,
                                                    mode="constant", cval=0) > 0
                cand = g.aoi[reg] & (filled[reg] == 0) & (sclw != SCL_NODATA) & (sclw != SCL_SAT)
                a = s.bands["aot"]
                smoke = (aotw > 0) & (aotw * a["scale"] + a["offset"] > o["aot_threshold"])
                why = np.where(cloudy, CLOUD, np.where(sclw == SCL_SNOW, SNOW, np.where(smoke, SMOKE, 0))).astype(np.uint8)
                smoke_px[0] += int((cand & smoke & ~cloudy & (sclw != SCL_SNOW)).sum())
                rs = reason[reg]
                blocked = cand & (why > 0) & (rs == NODATA)
                rs[blocked] = why[blocked]
                take = cand & (why == 0)
                if not take.any():
                    continue
                filled[reg][take] = 2
                contrib.append((s, patch, sclw, take, reg))
            if not contrib:
                log("    no new clear pixels")
                continue

            def load_refl(c):
                s, patch = c[0], c[1]
                return [read_band(s, k, patch, np.uint16) for k in ("nir", "swir1", "swir2")]

            refl = list(pool.map(load_refl, contrib))
            for (s, patch, sclw, take, reg), (bn, b1, b2) in zip(contrib, refl):
                fr = filled[reg]
                fr[take] = 0  # release the claim unless the pixel proves usable
                B = s.bands
                rn = np.maximum(MIN_REFL, bn * B["nir"]["scale"] + B["nir"]["offset"])
                r2 = np.maximum(MIN_REFL, b2 * B["swir2"]["scale"] + B["swir2"]["offset"])
                r1 = np.maximum(MIN_REFL, b1 * B["swir1"]["scale"] + B["swir1"]["offset"])
                ok = take & (bn > 0) & (b1 > 0) & (b2 > 0) & (rn + r2 >= DARK_SUM)
                nbr[reg][ok] = _nd(rn[ok], r2[ok]).astype(np.float32)
                nbr2[reg][ok] = _nd(r1[ok], r2[ok]).astype(np.float32)
                scl[reg][ok] = sclw[ok]
                fr[ok] = 1
                added = int(ok.sum())
                filled_count += added
                per_tile[s.tile_id] = per_tile.get(s.tile_id, 0) + 1
                used.append(dict(id=s.id, date=s.date.isoformat(), cloud=s.cloud, pixels=added))
            log(f"    filled {100 * filled_count / g.aoi_count:.1f}% of area so far")
    finally:
        if own_pool:
            pool.shutdown()
    log(f"    candidate pixels masked as smoke: {smoke_px[0]:,}")
    return dict(nbr=nbr, nbr2=nbr2, scl=scl, filled=filled == 1, reason=reason, filled_count=filled_count, used=used,
                smoke_px=smoke_px[0])


def _nd(a, b):
    s = a + b
    return np.where(s == 0, 0.0, (a - b) / np.where(s == 0, 1.0, s))


# ---- features & model ---------------------------------------------------------------
def feature_dict(pre, post):
    """Float64 features from the float32 NBR rasters, as engine.js computeFeatures."""
    pn, qn = pre["nbr"].astype(np.float64), post["nbr"].astype(np.float64)
    return dict(dNBR=pn - qn, postNBR=qn, preNBR=pn,
                dNBR2=pre["nbr2"].astype(np.float64) - post["nbr2"].astype(np.float64))


def feature_matrix(pre, post, names=FEATURES):
    f = feature_dict(pre, post)
    return np.stack([f[k] for k in names], axis=-1)


def predict_proba(model, X):
    """P(burned) for rows of X (columns = model['features']), all model types; mirrors engine.js predictProba."""
    t = model.get("type", "logistic_regression")
    X = np.asarray(X, np.float64)
    if t == "logistic_regression":
        z = np.full(X.shape[0], float(model["intercept"]))
        for i in range(X.shape[1]):  # same accumulation order as the JS loop
            z = z + model["coef"][i] * ((X[:, i] - model["mean"][i]) / model["std"][i])
        return 1 / (1 + np.exp(-z))
    s = tree_sum(model, X)
    if t == "random_forest":
        return s / len(model["trees"])
    if t == "gradient_boosted_trees":
        return 1 / (1 + np.exp(-(s + model["base_margin"])))
    raise ValueError(f"unsupported model type {t!r}")


def tree_sum(m, X):
    """Sum of leaf values over the trees, comparing float32 features (<= for 'le', < with float32
    thresholds for 'lt'), exactly as engine.js does."""
    X32 = np.asarray(X, np.float32)
    out = np.zeros(X32.shape[0])
    for t in m["trees"]:
        feat, thr = np.array(t["feature"]), np.array(t["threshold"], np.float64)
        if m.get("op", "le") == "lt":
            thr = thr.astype(np.float32)
        left, right, val = np.array(t["left"]), np.array(t["right"]), np.array(t["value"])
        node = np.zeros(X32.shape[0], int)
        active = feat[node] >= 0
        while active.any():
            rows = np.flatnonzero(active)
            n = node[rows]
            x = X32[rows, feat[n]]
            go_left = (x < thr[n]) if m.get("op", "le") == "lt" else (x <= thr[n])
            node[rows] = np.where(go_left, left[n], right[n])
            active = feat[node] >= 0
        out += val[node]
    return out


def majority(cls):
    """3x3 majority between BURNED and UNBURNED; other classes untouched (engine.js majority)."""
    b = (cls == BURNED).astype(np.int16)
    v = b + (cls == UNBURNED)
    pb, pv = np.pad(b, 1), np.pad(v, 1)
    h, w = cls.shape
    sb = sum(pb[dy:dy + h, dx:dx + w] for dy in range(3) for dx in range(3))
    sv = sum(pv[dy:dy + h, dx:dx + w] for dy in range(3) for dx in range(3))
    out = cls.copy()
    m = (cls == BURNED) | (cls == UNBURNED)
    out[m & (2 * sb > sv)] = BURNED
    out[m & (2 * sb < sv)] = UNBURNED
    return out


def classify(g: Grid, pre, post, model, smooth=True):
    cls = np.zeros((g.h, g.w), np.uint8)
    dnbr = np.full((g.h, g.w), np.nan, np.float32)
    both = g.aoi & pre["filled"] & post["filled"]
    miss = g.aoi & ~both
    cls[miss] = np.where(~post["filled"][miss], post["reason"][miss], pre["reason"][miss])
    f = feature_dict(pre, post)
    dnbr[both] = f["dNBR"][both].astype(np.float32)
    water = both & ((pre["scl"] == SCL_WATER) | (post["scl"] == SCL_WATER))
    cls[water] = WATER
    land = both & ~water
    X = np.stack([f[k][land] for k in model["features"]], axis=-1)
    p = predict_proba(model, X)
    cls[land] = np.where(p >= model.get("threshold", 0.5), BURNED, UNBURNED)
    if smooth:
        cls = majority(cls)
    return cls, dnbr


def summarize(g: Grid, cls, dnbr=None):
    counts = np.bincount(cls[g.aoi], minlength=len(CLASS_NAMES)).tolist()
    total, ha = g.aoi_count, g.pixel_ha
    obscured = counts[CLOUD] + counts[SMOKE] + counts[NODATA] + counts[SNOW]
    judged = counts[BURNED] + counts[UNBURNED]
    pct = lambda x: 100 * x / total if total else 0
    st = dict(counts=counts, resolution=g.res, aoiHa=total * ha, burnedHa=counts[BURNED] * ha,
              burnedAcres=counts[BURNED] * ha * 2.4710538, judgedHa=judged * ha, waterHa=counts[WATER] * ha,
              obscuredHa=obscured * ha, obscuredPct=pct(obscured), cloudPct=pct(counts[CLOUD]),
              smokePct=pct(counts[SMOKE]), nodataPct=pct(counts[NODATA] + counts[SNOW]),
              burnedPctOfJudged=100 * counts[BURNED] / judged if judged else 0)
    if dnbr is not None:
        v = dnbr[(cls == BURNED) & ~np.isnan(dnbr)]
        st["severityHa"] = {name: float(((v >= lo) & (v < hi)).sum() * ha) for name, lo, hi in SEVERITY}
    return st


# ---- one-call run -------------------------------------------------------------------
def prepare(ring, before, after, o=None):
    """Discovery, grid and both composites for an AOI ring [[lon, lat], ...]."""
    o = {**DEFAULTS, **(o or {})}
    before = before if isinstance(before, dt.date) else dt.date.fromisoformat(before)
    after = after if isinstance(after, dt.date) else dt.date.fromisoformat(after)
    if not before < after:
        raise ValueError("before must be earlier than after")
    with rasterio.Env(**GDAL_ENV):
        pre_s, post_s, tiles = discover(ring, before, after, o)
        pre_s, post_s, zone_note = pick_zone(ring, pre_s, post_s)
        if zone_note:
            log(zone_note)
        g = build_grid(ring, pre_s + post_s, zone=zone_of(pre_s[0].epsg))
        log(f"Area: {g.area_km2:,.0f} km2 · {g.w}x{g.h} px at {g.res:.0f} m · EPSG:{g.epsg}")
        with ThreadPoolExecutor(8) as pool:
            log(f"Before composite (target {before}):")
            pre = composite(pre_s, before, g, o, pool)
            log(f"After composite (target {after}):")
            post = composite(post_s, after, g, o, pool)
    return dict(grid=g, pre=pre, post=post, tiles=tiles, options=o, before=before, after=after)


def run(ring, before, after, model, o=None):
    r = prepare(ring, before, after, o)
    cls, dnbr = classify(r["grid"], r["pre"], r["post"], model, r["options"]["smooth"])
    r.update(cls=cls, dnbr=dnbr, stats=summarize(r["grid"], cls, dnbr))
    return r
