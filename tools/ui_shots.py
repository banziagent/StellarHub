"""Screenshots of the interface as another system would show it (4.0.0): the page in a browser (sample mode, nothing
reaches the PC), with the capabilities table of --os (stellarhub/platform/caps.py) handed in before core.js runs
(window.SH_TEST_CAPS). For CI on macOS (WebKit, the engine of WKWebView) and Linux (Chromium, the engine of
QtWebEngine), and for a check on Windows (Edge).

    python tools/ui_shots.py --os linux --out shots [--browser chromium|webkit|msedge] [--langs en,es,...]

Writes <out>/<os>-<lang>-<mode>-<view>.png and <out>/report.json, and checks on every page: the dock is exactly the
modules of --os, the page threw no error, nothing is wider than the 1280x720 window. Exit 1 if a check failed.
Needs Playwright (pip install playwright; python -m playwright install chromium|webkit)."""
import argparse
import functools
import http.server
import json
import os
import socketserver
import sys
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from stellarhub.platform import caps  # noqa: E402

UI = os.path.join(ROOT, "stellarhub", "ui")
LANGS = ["en", "es", "pt", "it", "fr", "zh", "ja", "ru", "uk"]


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def serve():
    handler = functools.partial(Quiet, directory=UI)
    srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


INIT = """
window.SH_TEST_CAPS = %s;
try { localStorage.setItem('sh.settings', JSON.stringify(%s)); localStorage.setItem('sh.lang', %s); } catch (e) {}
"""

CHECK = """() => {
  const dock = [...document.querySelectorAll('#dock .dk')].map(b => b.dataset.go);
  const seps = [...document.querySelectorAll('#dock > *')].map(e => e.classList.contains('sep') ? '|' : 'x').join('');
  const wide = [...document.querySelectorAll('body *')].filter(e => { const r = e.getBoundingClientRect();
    return r.width && r.right > innerWidth + 2 && getComputedStyle(e).position !== 'fixed' && !e.closest('.view:not(.is-on), #dock, .toasts'); })
    .slice(0, 5).map(e => e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') + '.' + [...e.classList].join('.'));
  const scrollX = document.documentElement.scrollWidth > innerWidth + 2;
  const winctl = (() => { const w = document.querySelector('.winctl'); return !!w && getComputedStyle(w).display !== 'none'; })();
  return { dock, seps, wide, scrollX, winctl, os: SH.caps.os, has: { admin: SH.has('admin'), customChrome: SH.has('customChrome') } };
}"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--os", default="linux", choices=["windows", "macos", "linux"])
    ap.add_argument("--out", default="shots")
    ap.add_argument("--browser", default="chromium", choices=["chromium", "webkit", "msedge"])
    ap.add_argument("--langs", default=",".join(LANGS))
    ap.add_argument("--modes", default="dark,light")
    ap.add_argument("--views", default="home,settings,palette,monitor,storage,updater")
    a = ap.parse_args()
    from playwright.sync_api import sync_playwright

    os.makedirs(a.out, exist_ok=True)
    table = caps.table(a.os)
    want = [m for m in ("home", "monitor", "drivers", "remover", "updater", "hangar", "storage", "optimizer", "privacy",
                        "benchmark", "tester", "autopilot") if table["modules"][m]]
    srv = serve()
    base = f"http://127.0.0.1:{srv.server_address[1]}/index.html"
    report, bad = [], []
    with sync_playwright() as p:
        if a.browser == "msedge":
            br = p.chromium.launch(channel="msedge", headless=True)
        else:
            br = getattr(p, a.browser).launch(headless=True)
        for lang in a.langs.split(","):
            for mode in a.modes.split(","):
                ctx = br.new_context(viewport={"width": 1280, "height": 720}, device_scale_factor=1)
                ctx.add_init_script(INIT % (json.dumps(table if a.os != "windows" else None),
                                            json.dumps({"colorMode": mode, "language": lang, "intensity": "min"}),
                                            json.dumps(lang)))
                page = ctx.new_page()
                errors = []
                page.on("pageerror", lambda e, errors=errors: errors.append(str(e)))
                # (a missing area file of a language is a 404 the page expects: it stays in English, i18n.js)
                page.on("console", lambda m, errors=errors: errors.append(m.text)
                        if m.type == "error" and "Failed to load resource" not in m.text else None)
                page.goto(f"{base}?lang={lang}&mode={mode}", wait_until="load")
                page.wait_for_function("() => window.SH && SH.booted", timeout=30000)
                page.wait_for_timeout(2500)
                for view in a.views.split(","):
                    if view == "settings":
                        page.evaluate("() => SH.go('settings', { section: 'general' })")
                    elif view == "palette":
                        page.evaluate("() => SH.openPalette()")
                    elif view != "home":
                        page.evaluate(f"() => SH.go({json.dumps(view)})")
                    page.wait_for_timeout(1500)
                    name = f"{a.os}-{lang}-{mode}-{view}"
                    page.screenshot(path=os.path.join(a.out, name + ".png"))
                    got = page.evaluate(CHECK)
                    got.update(name=name, errors=list(errors))
                    report.append(got)
                    why = []
                    if got["dock"] != want:
                        why.append(f"dock {got['dock']} != {want}")
                    if "||" in got["seps"] or got["seps"].startswith("|"):
                        why.append(f"separators {got['seps']}")
                    if errors:
                        why.append(f"errors {errors[:3]}")
                    if got["scrollX"]:
                        why.append(f"wider than the window: {got['wide']}")
                    if a.os != "windows" and got["winctl"]:
                        why.append("StellarHub's own window buttons on a system frame")
                    if why:
                        bad.append(f"{name}: " + "; ".join(why))
                    page.keyboard.press("Escape")
                    page.evaluate("() => SH.go('home')")
                    page.wait_for_timeout(400)
                ctx.close()
        br.close()
    srv.shutdown()
    with open(os.path.join(a.out, "report.json"), "w", encoding="utf-8") as fh:
        json.dump({"os": a.os, "browser": a.browser, "want": want, "bad": bad, "pages": report}, fh, indent=1, ensure_ascii=False)
    print(f"{len(report)} screenshots in {a.out}; {len(bad)} problems")
    for b in bad:
        print("  " + b)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
