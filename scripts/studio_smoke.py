"""Headless smoke test of the scenario studio: drop Sheik just off Battlefield's left ledge
and Fox onto the stage, check snapping and the ledge-grab choice, analyze (when the Analyze
extension is there), save, and screenshot. --engine also sends the scenario to a hidden engine,
steps it ten frames and closes it. Local only; starts its own studio server unless --url is given.
SSBM_STUDIO_EXT=0 tests the studio without its extensions.

Usage: python scripts/studio_smoke.py [--url http://127.0.0.1:8740/] [--out data/studio_smoke.png] [--engine]
Exits non-zero on any console error or failed expectation. Needs Playwright (pip install playwright;
python -m playwright install chromium).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", help="a running studio; default: start one on a free 127.0.0.1 port")
    ap.add_argument("--out", default="data/studio_smoke.png")
    ap.add_argument("--engine", action="store_true", help="also apply the scenario in a hidden engine and step it")
    args = ap.parse_args()
    os.environ.setdefault("SSBM_ENGINE_VISIBLE", "0")
    # the test saves a scenario through the studio; whatever that file held before is put back
    saved = Path(__file__).resolve().parents[1] / "scenarios" / "smoke-sheik-ledge-vs-fox.json"
    before = saved.read_bytes() if saved.exists() else None
    httpd = None
    if not args.url:
        from ssbm.studio import server
        httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        args.url = f"http://127.0.0.1:{httpd.server_address[1]}/"
    try:
        return run(args)
    finally:
        if httpd:
            httpd.shutdown()
        if before is None:
            saved.unlink(missing_ok=True)
        else:
            saved.write_bytes(before)


def run(args) -> int:
    errors: list[str] = []
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        page = b.new_page(viewport={"width": 1500, "height": 900})
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(args.url)
        page.wait_for_selector("#stage line.l-floor", state="attached")
        page.wait_for_function("() => window.__studio && window.__studio.S.stage")
        stage = page.locator("#stage")

        def drop(name: str, wx: float, wy: float) -> None:
            sx, sy = page.evaluate("([x, y]) => window.__studio.toScreen(x, y)", [wx, wy])
            page.locator(".chip", has_text=name).first.drag_to(stage, target_position={"x": sx, "y": sy})
            page.wait_for_timeout(150)

        drop("Sheik", -78.0, -12.0)   # just outside and below the left ledge -> should snap to hang
        grab_row = page.locator("#row-ledge-grab").is_visible()
        grab_default = page.input_value("select[name=ledge_grab]")
        page.select_option("select[name=ledge_grab]", "quick")
        grab_set = page.evaluate("() => window.__studio.S.sc.players.find(p => p.character === 'Sk').ledge.grab")
        page.select_option("select[name=ledge_grab]", "fall")
        drop("Fox", -45.0, 3.0)       # just above the main floor -> should snap to standing at y=0
        players = page.evaluate("() => window.__studio.S.sc.players.map(p => ({c: p.character, x: p.x, y: p.y, preset: p.state.preset, facing: p.facing, ledge: p.ledge}))")
        page.fill("#sc-name", "smoke sheik ledge vs fox")
        features = page.evaluate("() => window.__studio.S.meta.features")
        rows = None
        if "analyze" in features:
            page.click("#btn-analyze")
            page.wait_for_selector("#analysis-body table", state="attached", timeout=5000)
            rows = page.locator("#analysis-body tr").count()
        hidden_ok = all(page.locator(sel).is_hidden() for sel, f in
                        (("#btn-analyze", "analyze"), ("#search-sec", "search"), ("#kb-sec", "kb")) if f not in features)
        engine = None
        if args.engine:
            page.click("#btn-apply")
            page.wait_for_selector("#analysis-body table", state="attached", timeout=120000)
            page.wait_for_function("() => !document.querySelector('#eng-ctl').hidden", timeout=30000)
            page.click("#eng-step10")
            page.wait_for_timeout(1500)
            engine = page.evaluate("() => ({paused: window.__studio.S.engine.paused, players: (window.__studio.S.engine.players || []).length})")
            page.evaluate("() => fetch('/api/engine/close', {method: 'POST'})")
        page.click("#btn-save")
        page.wait_for_timeout(400)
        page.screenshot(path=args.out)
        b.close()
    print(json.dumps({"features": features, "players": players,
                      "ledge_grab": {"row": grab_row, "default": grab_default, "set": grab_set},
                      "analysis_rows": rows, "hidden_ok": hidden_ok, "engine": engine, "errors": errors,
                      "screenshot": args.out}, indent=1))
    sheik = next((p for p in players if p["c"] == "Sk"), None)
    fox = next((p for p in players if p["c"] == "Fx"), None)
    ok = (sheik and sheik["preset"] == "ledge_hang" and sheik["facing"] == 1 and fox and fox["preset"] == "standing"
          and abs(fox["y"]) < 1e-6 and (rows is None or rows > 4) and not errors and grab_row and grab_default == "fall"
          and grab_set == "quick" and sheik["ledge"].get("grab") == "fall" and hidden_ok
          and (engine is None or engine["players"] >= 2))
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
