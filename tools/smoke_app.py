#!/usr/bin/env python3
"""
Headless smoke test of the web app (Phase 7): serve the repo, open it in Edge/Chromium via
Playwright, pick a preset, run it, and report burned hectares, the model badge, the preset
groups and any console errors. Downloads imagery from AWS, so it needs the network.

  python tools/smoke_app.py ["Central Kalimantan test box (2026)"] [--expect-ha 4350]

Playwright is a dev-only dependency: pip install playwright (uses installed Edge, else Chromium).
"""
import argparse
import functools
import http.server
import json
import sys
import threading
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("preset", nargs="?", default="Central Kalimantan test box (2026)")
    ap.add_argument("--expect-ha", type=float)
    ap.add_argument("--tol", type=float, default=0.03)
    ap.add_argument("--timeout", type=float, default=600)
    ap.add_argument("--shot", default="app_smoke.png", help="screenshot name under report/figures/")
    a = ap.parse_args()
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass
    handler = functools.partial(Quiet, directory=str(ROOT))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/index.html"
    errors, out = [], {}
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(channel="msedge", headless=True)
        except Exception:
            browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1400, "height": 900})
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        page.goto(url)
        page.wait_for_selector("#preset optgroup", state="attached")
        out["title"] = page.title()
        out["badge"] = page.inner_text("#modelBadge")
        out["groups"] = page.eval_on_selector_all("#preset optgroup", "gs => gs.map(g => [g.label, g.children.length])")
        value = page.eval_on_selector("#preset", "(s, n) => [...s.options].find(o => o.text === n)?.value", a.preset)
        if value is None:
            sys.exit(f"preset not found: {a.preset}")
        page.select_option("#preset", value)
        page.wait_for_function("!document.getElementById('run').disabled")
        t0 = time.time()
        page.click("#run")
        page.wait_for_function("document.getElementById('run').querySelector('.label').textContent === 'Map burned area'"
                               " && !document.getElementById('run').classList.contains('busy')",
                               timeout=a.timeout * 1000)
        out["runtime_s"] = round(time.time() - t0, 1)
        res = page.evaluate("() => { const r = window.__burnscan; return r ? {burnedHa: r.stats.burnedHa,"
                            " obscuredPct: r.stats.obscuredPct, smokePct: r.stats.smokePct, cloudPct: r.stats.cloudPct, tile: r.tile,"
                            " model: r.model?.name} : null }")
        out["result"] = res
        page.wait_for_timeout(2500)  # the headline number counts up
        out["kBurned"] = page.inner_text("#kBurned")
        out["console_errors"] = errors
        page.screenshot(path=str(ROOT / "report" / "figures" / a.shot))
        browser.close()
    srv.shutdown()
    print(json.dumps(out, indent=1, ensure_ascii=False))
    ok = res is not None and not errors
    if ok and a.expect_ha:
        d = res["burnedHa"] / a.expect_ha - 1
        print(f"burned {res['burnedHa']:,.0f} ha vs expected {a.expect_ha:,.0f} ha ({d:+.2%})")
        ok = abs(d) <= a.tol
    print("SMOKE TEST", "PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
