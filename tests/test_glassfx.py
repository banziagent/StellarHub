"""Liquid glass (3.0.0, an experiment: ui/js/glassfx.js, setting liquidGlass). The gesture logic, in Node: a press only
becomes a drag past its threshold (5 px with a mouse, 10 with a finger); a long press fires at 450 ms and only if the press
has not moved; the click after a long press or a stretch is swallowed once, a plain click never; nothing runs while the
setting is off, with reduced motion, at intensity Minimum, under Calm StellarHub or in controller mode; the rubber band
stays under its limit; the springs settle (the stretch's with a damped wobble, Lighter effects' without). And the hooks
it needs: the setting and its switch in Settings > Animation, its translations, its files in index.html, the CSS on
tokens and the press off for the controller."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UI = os.path.join(ROOT, "stellarhub", "ui")
LANGS = ["es", "pt", "it", "fr", "zh", "ja", "ru", "uk"]


def read(*p):
    with open(os.path.join(UI, *p), encoding="utf-8") as fh:
        return fh.read()


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class GestureLogic(unittest.TestCase):
    def run_js(self, code):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        src = os.path.join(d, "t.js")
        with open(src, "w", encoding="utf-8") as fh:
            fh.write("const G = require(process.env.GFX_JS);\nconst out = x => { process.stdout.write(JSON.stringify(x)); process.exit(0); };\n"
                     + "(() => {\n" + code + "\n})();")
        env = dict(os.environ, GFX_JS=os.path.join(UI, "js", "glassfx.js"))
        r = subprocess.run(["node", src], capture_output=True, text=True, encoding="utf-8", timeout=60, env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return json.loads(r.stdout)

    def test_a_drag_starts_past_the_threshold(self):
        out = self.run_js(r"""
          const a = new G.Gesture({ stretch: true }); a.down(100, 100, 0, 'mouse');
          const r = [a.move(103, 102), a.st, a.move(105, 100), a.st, a.move(106, 100), a.st, a.move(140, 90)];
          const b = new G.Gesture({ stretch: true }); b.down(0, 0, 0, 'touch');
          const t = [b.move(8, 0), b.st, b.move(11, 0), b.st];
          const c = new G.Gesture({ hold: true }); c.down(0, 0, 0, 'mouse');
          const h = [c.move(9, 0), c.st];
          /* a finger where the page scrolls vertically: a vertical swipe is the scroll's, a sideways one stretches */
          const v = new G.Gesture({ stretch: true, sideways: true }); v.down(0, 0, 0, 'touch');
          const vs = [v.move(3, 14), v.st, v.move(40, 14), v.st];
          const w = new G.Gesture({ stretch: true, sideways: true }); w.down(0, 0, 0, 'touch');
          const ws = [w.move(12, 7).type, w.st];
          out({ r, t, h, vs, ws });
        """)
        r = out["r"]
        self.assertEqual((r[0], r[1], r[2], r[3]), (None, "press", None, "press"))     # 5 px is still a click
        self.assertEqual(r[4]["type"], "stretch-start")
        self.assertEqual(r[5], "stretch")
        self.assertEqual((r[6]["type"], r[6]["dx"], r[6]["dy"]), ("stretch", 40, -10))
        self.assertEqual(out["t"], [None, "press", {"type": "stretch-start", "dx": 11, "dy": 0}, "stretch"])  # a finger: 10 px
        self.assertEqual(out["h"], [{"type": "hold-cancel"}, "moved"])               # not stretchable: it only stops the long press
        self.assertEqual(out["vs"], [{"type": "hold-cancel"}, "moved", None, "moved"])  # never turns into a stretch later
        self.assertEqual(out["ws"], ["stretch-start", "stretch"])

    def test_the_long_press(self):
        out = self.run_js(r"""
          const a = new G.Gesture({ hold: true }); const d = a.down(0, 0, 1000, 'touch');
          const early = a.hold(1448), st0 = a.st, on = a.hold(1450), st1 = a.st, again = a.hold(1600);
          const mv = a.move(30, 4), up = a.up();
          const b = new G.Gesture({ hold: true }); b.down(0, 0, 0, 'mouse'); b.move(2, 2); const small = b.hold(450);
          const c = new G.Gesture({ hold: true }); c.down(0, 0, 0, 'mouse'); c.move(20, 0); const moved = c.hold(450), cst = c.st, cup = c.up();
          const n = new G.Gesture({}); n.down(0, 0, 0, 'mouse'); const never = n.hold(5000);
          out({ holdAt: d.holdAt, early, st0, on, st1, again, mv, up, small, moved, cst, cup, never, HOLD: G.CFG.HOLD });
        """)
        self.assertEqual(out["HOLD"], 450)
        self.assertEqual(out["holdAt"], 1450)
        self.assertFalse(out["early"])
        self.assertEqual(out["st0"], "press")
        self.assertTrue(out["on"])
        self.assertEqual(out["st1"], "held")
        self.assertFalse(out["again"])                                   # once
        self.assertEqual(out["mv"]["type"], "held-move")                 # sliding onto a peek item
        self.assertEqual(out["up"], {"type": "release", "from": "held", "suppress": True})
        self.assertTrue(out["small"])                                    # a tremble under the threshold keeps it
        self.assertFalse(out["moved"])                                   # moved first: no long press
        self.assertEqual(out["cst"], "moved")
        self.assertFalse(out["cup"]["suppress"])                         # and its click goes through
        self.assertFalse(out["never"])                                   # an element without a long press

    def test_the_click_after_a_long_press_or_a_stretch_is_swallowed_once(self):
        out = self.run_js(r"""
          const s = G.suppressor();
          const plain = new G.Gesture({ stretch: true, hold: true }); plain.down(0, 0, 0); plain.move(3, 0); const p = plain.up();
          const st = new G.Gesture({ stretch: true }); st.down(0, 0, 0); st.move(40, 0); const q = st.up();
          const ca = new G.Gesture({ stretch: true }); ca.down(0, 0, 0, 'touch'); ca.move(0, 4); const c = ca.cancel();
          const ch = new G.Gesture({ hold: true }); ch.down(0, 0, 0, 'touch'); ch.hold(450); const c2 = ch.cancel();
          s.arm(1000); const a = [s.armed, s.take(1300), s.take(1310), s.armed];
          s.arm(2000); const late = s.take(2000 + G.CFG.SUPPRESS + 1);
          s.arm(3000); s.clear(); const cleared = s.take(3010);
          out({ p, q, c, c2, a, late, cleared, ms: G.CFG.SUPPRESS });
        """)
        self.assertFalse(out["p"]["suppress"])          # a click with a little wobble is a click
        self.assertTrue(out["q"]["suppress"])           # a stretch never opens the tile
        self.assertFalse(out["c"]["suppress"])          # the browser took it (a scroll): no click is coming
        self.assertTrue(out["c2"]["suppress"])          # but a long press that fired stays swallowed
        self.assertEqual(out["a"], [True, True, False, False])
        self.assertFalse(out["late"])
        self.assertFalse(out["cleared"])                # the next press forgets it
        self.assertEqual(out["ms"], 800)

    def test_off_when_it_should_be(self):
        out = self.run_js(r"""
          const base = { on: true, reduced: false, int: 'max', fxPaused: false, pad: false, lite: false };
          const L = o => G.level({ ...base, ...o });
          out({ full: L({}), normal: L({ int: 'normal' }), lite: L({ lite: true }), off: L({ on: false }), reduced: L({ reduced: true }),
            min: L({ int: 'min' }), calm: L({ fxPaused: true }), pad: L({ pad: true }), none: G.level(null) });
        """)
        self.assertEqual((out["full"], out["normal"], out["lite"]), ("full", "full", "lite"))
        for k in ("off", "reduced", "min", "calm", "pad", "none"):
            self.assertEqual(out[k], "off", k)

    def test_the_rubber_band(self):
        out = self.run_js(r"""
          const M = G.CFG.PULL, bands = [0, 5, 20, 60, 200, 2000].map(d => G.band(d));
          const right = G.pull(300, 0, 400, 300), down = G.pull(0, -80, 400, 300), zero = G.pull(0, 0, 400, 300), diag = G.pull(90, 90, 300, 300);
          /* the edge toward the pull moves by the band, the far one by less than half of it */
          const near = right.tx + (right.sx - 1) * 400 / 2, far = right.tx - (right.sx - 1) * 400 / 2;
          out({ M, bands, right, down, zero, diag, near, far, band300: G.band(300) });
        """)
        b = out["bands"]
        self.assertEqual(b[0], 0)
        self.assertTrue(all(x < y for x, y in zip(b, b[1:])))           # ever further,
        self.assertTrue(all(x < out["M"] for x in b))                    # never past the limit
        self.assertTrue(12 <= out["M"] <= 18)
        self.assertGreater(b[4], 12)                                     # a long pull nearly reaches it
        r = out["right"]
        self.assertGreater(r["tx"], 0); self.assertEqual(r["ty"], 0)
        self.assertGreater(r["sx"], 1); self.assertLess(r["sy"], 1)      # longer along the pull, thinner across
        self.assertAlmostEqual(out["near"], out["band300"], places=6)
        self.assertLess(out["far"], out["near"] / 2)
        self.assertAlmostEqual(r["ang"], 90, places=6)                    # the light's edge: to the right
        dn = out["down"]
        self.assertLess(dn["ty"], 0); self.assertGreater(dn["sy"], 1); self.assertAlmostEqual(dn["ang"], 0, places=6)
        self.assertEqual((out["zero"]["tx"], out["zero"]["sx"], out["zero"]["sy"]), (0, 1, 1))
        dg = out["diag"]
        self.assertAlmostEqual(dg["tx"], dg["ty"], places=9)
        self.assertLess(abs(dg["sx"] - 1), .02)

    def test_the_springs_settle(self):
        out = self.run_js(r"""
          const s = { press: G.spring(.52, 3.4), wobble: G.spring(.32, 2.8), calm: G.spring(.62, 2.6), flat: G.spring(1, 3.2) };
          const o = {};
          for (const [k, v] of Object.entries(s)) {
            const p = v.pts, tail = p.slice(-Math.ceil(p.length / 8));
            o[k] = { ms: v.ms, peak: v.peak, first: p[0], last: p[p.length - 1], tail: Math.max(...tail.map(x => Math.abs(x - 1))),
              ok: /^linear\(0,[-\d.,]+,1\)$/.test(v.ease), n: p.length,
              swings: p.slice(1).filter((x, i) => (x - 1) * (p[i] - 1) < 0).length };
          }
          out(o);
        """)
        for k, v in out.items():
            self.assertEqual((v["first"], v["last"]), (0, 1), k)
            self.assertTrue(v["ok"], k)
            self.assertLess(v["ms"], 1600, k)                             # it ends
            self.assertLess(v["tail"], .01, k)                            # and it is still at the end
            self.assertLessEqual(v["n"], 91, k)
        self.assertLessEqual(out["flat"]["peak"], 1.0001)                # Lighter effects: no overshoot
        self.assertEqual(out["flat"]["swings"], 0)
        self.assertTrue(1.2 < out["wobble"]["peak"] < 1.45)              # the stretch's release wobbles,
        self.assertGreaterEqual(out["wobble"]["swings"], 2)              # back and forth,
        self.assertLess(out["wobble"]["ms"], 1100)                       # and settles in about a second
        self.assertLess(out["press"]["peak"], 1.2)                       # a press comes back gently
        self.assertLess(out["calm"]["peak"], out["wobble"]["peak"])      # intensity Normal: calmer

    def test_depth_is_a_few_pixels(self):
        out = self.run_js("out([[36, 36], [120, 34], [52, 52], [600, 400], [5000, 10]].map(([w, h]) => G.depth(w, h)));")
        self.assertEqual(out[0], .95)
        self.assertAlmostEqual(out[1], 1 - 4 / 120)
        self.assertEqual(out[3], .975)
        self.assertTrue(all(.95 <= x <= .975 for x in out))


class Hooks(unittest.TestCase):
    def test_the_setting_and_its_switch(self):
        core, shell = read("js", "core.js"), read("js", "shell.js")
        self.assertIn("liquidGlass: true,", core)
        m = re.search(r"case 'motion': return `(.*?)`;", shell, re.S)
        self.assertIn("tog('liquidGlass', t('Liquid glass'), t('Buttons and tiles give a little", m.group(1))
        self.assertIn("SH.paletteItems = paletteItems; SH.dockStatus = dockStatus;", shell)

    def test_translated_in_every_language(self):
        self.assertIn("'glassfx'", re.search(r"const AREAS = \[(.*?)\];", read("js", "i18n.js"), re.S).group(1))
        keys = set(re.findall(r"SH\.t\('((?:[^'\\]|\\.)*)'", read("js", "glassfx.js"))) | {"Liquid glass"}
        keys.add(re.search(r"t\('Liquid glass'\), t\('([^']*)'\)", read("js", "shell.js")).group(1))
        for lang in LANGS:
            with open(os.path.join(UI, "i18n", lang, "glassfx.json"), encoding="utf-8") as fh:
                d = json.load(fh)
            for k in keys - {"Open"}:          # 'Open' is the palette's, already in shell
                self.assertTrue(d.get(k), (lang, k))

    def test_loaded_once_after_the_sounds_and_before_the_controller(self):
        html = read("index.html")
        self.assertEqual(html.count('src="js/glassfx.js"'), 1)
        self.assertEqual(html.count('href="css/glassfx.css"'), 1)
        self.assertLess(html.index('src="js/sounds.js"'), html.index('src="js/glassfx.js"'))   # its click guard runs after sounds' notes
        self.assertLess(html.index('src="js/glassfx.js"'), html.index('src="js/gamepad.js"'))

    def test_the_mosaic_leaves_its_press_to_it(self):
        bento = read("js", "home", "bento.js")
        self.assertIn("!(SH.glassfx && SH.glassfx.took(e)) && anim(", bento)
        self.assertRegex(bento, r"cl = v => Math\.max\(-1, Math\.min\(1, v\)\)")

    def test_zero_cost_when_idle_and_what_it_never_touches(self):
        js = read("js", "glassfx.js")
        page = js[js.index("/* ---------- the page ---------- */"):]
        self.assertNotIn("SH.tickers", page)                     # no per-frame ticker
        self.assertNotIn("setInterval", page)
        # the only listeners always on: pointerdown, click and contextmenu (the rest come and go with a press or the peek)
        always = re.findall(r"^addEventListener\('(\w+)'", page, re.M)
        self.assertEqual(sorted(always), ["click", "contextmenu", "pointerdown"])
        never = re.search(r"const NEVER = '([^']*)'", page).group(1)
        for sel in ("input", "textarea", "select", ".toggle", ".rng", ".rz", "canvas", ".st-map", ".m3-stage", "[data-nogfx]"):
            self.assertIn(sel, never)
        self.assertIn("pad: ROOT.classList.contains('pad-mode')", page)
        self.assertIn("fxPaused: state.fxPaused", page)

    def test_css_on_tokens(self):
        css = read("css", "glassfx.css")
        body = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
        self.assertIsNone(re.search(r"#[0-9a-fA-F]{3,8}\b|rgba?\(", body))
        self.assertIn("html[data-mode=light]{--gfx-spec", body)
        self.assertIn("touch-action:pan-y", body)                # the compact layout still scrolls under a finger
        self.assertIn("html[data-lite=\"1\"] .gfx-lens{display:none}", body)
        self.assertIn("@media (prefers-reduced-motion:reduce){.gfx-lens{display:none}}", body)


if __name__ == "__main__":
    unittest.main()
