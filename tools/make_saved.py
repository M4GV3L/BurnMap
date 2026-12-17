#!/usr/bin/env python3
"""
Pre-compute the presets' results with the real app, so they open instantly.

Serves the repo, opens index.html in headless Edge/Chromium (Playwright), runs each preset
live with the default settings and the shipped model, and saves what the app shows:

  presets/<slug>/result.js     numbers (stats, severity, histogram, scenes, bounds)
  presets/<slug>/*.png|webp    the five map layers as rendered by engine.renderLayer
  presets/index.js             which presets have a saved result

Because the browser engine produces them, saved results equal a live run exactly. The app
only offers one while the model and the advanced settings match. Rerun this script after
changing the model, engine.js or a preset. Needs the network (Sentinel-2 from AWS).

  python tools/make_saved.py                      # all presets
  python tools/make_saved.py "Central Kalimantan test box (2026)" --expect-ha 4350
"""
import argparse
import base64
import functools
import http.server
import json
import sys
import threading
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "presets"


def js_value(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def write_index():
    entries = {}
    for f in sorted(OUT.glob("*/result.js")):
        txt = f.read_text(encoding="utf-8")
        data = json.loads(txt[txt.index("= {") + 2: txt.rindex(";")])
        entries[f.parent.name] = {"preset": data["preset"], "created": data["created"],
                                  "burnedHa": round(data["stats"]["burnedHa"], 2), "model": data["model"]["name"]}
    (OUT / "index.js").write_text(
        "// Saved preset results, written by tools/make_saved.py: slug -> summary\n"
        f"window.BURNMAP_SAVED = {json.dumps(entries, indent=1, ensure_ascii=False)};\n", encoding="utf-8")
    return entries


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("presets", nargs="*", help="preset names (default: all)")
    ap.add_argument("--expect-ha", type=float, help="fail unless the (single) preset gives this, ±0.5%%")
    ap.add_argument("--timeout", type=float, default=3600, help="seconds per preset")
    ap.add_argument("--attempts", type=int, default=3, help="runs per preset until one has no skipped scenes")
    a = ap.parse_args()

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(ROOT)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/index.html"
    ok = True
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(channel="msedge", headless=True)
        except Exception:
            browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1400, "height": 900})
        page.goto(url)
        page.wait_for_selector("#preset optgroup", state="attached")
        names = a.presets or page.evaluate("() => window.BurnMapApp.presets")
        for name in names:
            errors = []
            handler = lambda m: errors.append(m.text) if m.type == "error" else None  # noqa: E731
            page.on("console", handler)
            clean = False
            for attempt in range(1, a.attempts + 1):
                errors.clear()
                page.goto(url)
                page.wait_for_selector("#preset optgroup", state="attached")
                value = page.eval_on_selector("#preset", "(s, n) => [...s.options].find(o => o.text === n)?.value", name)
                if value is None:
                    break
                page.select_option("#preset", value)
                page.wait_for_function("!document.getElementById('run').disabled")
                page.wait_for_timeout(500)
                t0 = time.time()
                page.click("#run")
                page.wait_for_function("!document.getElementById('run').classList.contains('busy')", timeout=a.timeout * 1000)
                state = page.evaluate("() => { const r = window.__burnscan; return r && !r.saved ? r.skipped : null }")
                if state is None:
                    print(f"  attempt {attempt}: {name} did not finish ({errors[-1:] or page.inner_text('#pStage')})", flush=True)
                elif state["items"] or state["offsetChecks"]:
                    print(f"  attempt {attempt}: {name} skipped {state} after retries; running again", flush=True)
                else:
                    clean = True
                    break
            if not clean:
                print(f"FAIL {name}: no clean run in {a.attempts} attempts (existing saved result kept)", flush=True)
                ok = False; page.remove_listener("console", handler); continue
            snap = page.evaluate("() => { const s = window.BurnMapApp.snapshot();"
                                 " s.data.hist.bu = s.data.hist.bu.map(v => +v.toFixed(4));"
                                 " s.data.hist.un = s.data.hist.un.map(v => +v.toFixed(4)); return s; }")
            slug = page.evaluate("(n) => window.BurnMapApp.slugOf(n)", name)
            d = OUT / slug
            d.mkdir(parents=True, exist_ok=True)
            for old in d.iterdir():
                old.unlink()
            data = snap["data"]
            data["preset"] = name
            (d / "result.js").write_text(
                "window.BURNMAP_SAVED_DATA = window.BURNMAP_SAVED_DATA || {};\n"
                f"window.BURNMAP_SAVED_DATA[{json.dumps(slug)}] = {js_value(data)};\n", encoding="utf-8")
            size = 0
            for fname, url_data in snap["images"].items():
                raw = base64.b64decode(url_data.split(",", 1)[1])
                (d / fname).write_bytes(raw)
                size += len(raw)
            ha = data["stats"]["burnedHa"]
            print(f"saved {name}: {ha:,.2f} ha, obscured {data['stats']['obscuredPct']:.1f}%, "
                  f"{time.time() - t0:.0f} s, images {size / 1e6:.2f} MB -> presets/{slug}/"
                  + (f"  console errors: {errors}" if errors else ""), flush=True)
            if a.expect_ha and len(names) == 1 and abs(ha / a.expect_ha - 1) > 0.005:
                print(f"FAIL: expected {a.expect_ha:,.0f} ha", flush=True); ok = False
            page.remove_listener("console", handler)
        browser.close()
    srv.shutdown()
    entries = write_index()
    print(f"presets/index.js lists {len(entries)} saved results")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
