"""What the interface costs to draw on weak integrated graphics (round 5, measured in headless Edge on an Intel HD 515).

- Live Monitor's charts are drawn only when what they show changed: the glide between two samples lasts 700 ms, then a
  chart stands still until the next sample, and redrawing the same picture every tick still cost a raster and a
  composite of every chart. With lighter effects the glide moves in 12 steps. Bars and rings at rest are not written again.
- Lighter effects: the Mosaic's tiles lie flat (no tilt, no drawing floating in 3D), which made each tile three
  composited layers, and their glow stays in the middle.
The functions run in Node, taken from the real files, with a small stand-in for the page."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UI = os.path.join(ROOT, "stellarhub", "ui")


def read(*p):
    with open(os.path.join(UI, *p), encoding="utf-8") as fh:
        return fh.read()


def block(src, start, end):
    i = src.index(start)
    return src[i:src.index(end, i) + len(end)]


def node(code):
    d = tempfile.mkdtemp()
    try:
        f = os.path.join(d, "t.js")
        with open(f, "w", encoding="utf-8") as fh:
            fh.write(code)
        r = subprocess.run(["node", f], capture_output=True, text=True, encoding="utf-8", timeout=60)
        assert r.returncode == 0, r.stdout + r.stderr
        return json.loads(r.stdout.strip().splitlines()[-1])
    finally:
        shutil.rmtree(d, True)


CHART_STAGE = r"""
const effInt = () => 'max';
let lastPush = 1000, paused = false, drawGen = 1;
const C = { accent: '#ff7a66', accent2: '#9ed6ff' }; const REAL = () => false; const rgba = c => c; const fmt1 = v => String(v); const _t = s => s;
const data = { cpu: Array.from({ length: 90 }, (_, i) => i % 50), down: Array.from({ length: 90 }, (_, i) => 5 + i % 7) };
const hist = k => data[k];
const SH = { chartKit: { xpad: 17, grid() {}, ticks() {}, xlabels() {}, cursor() {}, tip() {} }, tele: { has: () => true } };
globalThis.ResizeObserver = class { observe() {} };
const mkCtx = () => { const c = { clears: 0 }; for (const m of ['save', 'restore', 'beginPath', 'rect', 'clip', 'moveTo', 'quadraticCurveTo', 'lineTo', 'stroke',
  'setLineDash', 'closePath', 'fill', 'arc', 'fillRect', 'setTransform']) c[m] = () => {};
  c.clearRect = () => { c.clears++; }; c.createLinearGradient = () => ({ addColorStop() {} }); return c; };
const mkCanvas = () => { const ctx = mkCtx(), ls = {}; return { ctx, ls, getContext: () => ctx, addEventListener: (t, f) => { ls[t] = f; },
  getBoundingClientRect: () => ({ left: 0, width: 300, height: 120 }) }; };
globalThis.devicePixelRatio = 1.5;
const out = x => console.log(JSON.stringify(x));
"""


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class MonitorChartsDrawOnlyWhatChanged(unittest.TestCase):
    def run_chart(self, script):
        core = read("js", "core.js")
        mon = read("js", "modules", "monitor.js")
        code = block(core, "class Spring {", "\n}\n") + block(mon, "class Chart {", "\n}\n")
        return node(CHART_STAGE + code + "\n" + script)

    def test_a_chart_standing_still_is_not_drawn_again(self):
        got = self.run_chart(r"""
          const cv = mkCanvas(), ch = new Chart(cv, { series: [{ key: 'cpu', col: 'accent', fill: true }] }); ch.size();
          const n = () => cv.ctx.clears, r = {};
          for (let i = 0; i < 300; i++) ch.draw(1, .03);              /* the reveal plays and settles */
          r.settled = n(); for (let i = 0; i < 50; i++) ch.draw(1, .03); r.still = n() - r.settled;
          let k = n(); for (let i = 1; i < 10; i++) ch.draw(i / 10, .03); r.glide = n() - k;    /* a glide: every step drawn */
          k = n(); ch.draw(1, .03); ch.draw(1, .03); r.end = n() - k;
          k = n(); lastPush++; ch.draw(0, .03); ch.draw(0, .03); r.sample = n() - k;            /* a new sample */
          k = n(); ch.hx = 40; ch.draw(0, .03); ch.draw(0, .03); ch.hx = null; ch.draw(0, .03); r.hover = n() - k;
          k = n(); drawGen++; ch.draw(0, .03); r.colors = n() - k;
          k = n(); ch.size(); ch.draw(0, .03); r.resized = n() - k;
          k = n(); paused = true; ch.draw(0, .03); ch.draw(0, .03); r.paused = n() - k;
          k = n(); cv.ls.contextrestored(); ch.draw(0, .03); r.restored = n() - k;
          k = n(); ch.replay(); ch.draw(0, .03); ch.draw(0, .03); r.replay = n() - k;
          out(r);""")
        self.assertGreater(got["settled"], 10)
        self.assertEqual(got["still"], 0)
        self.assertEqual(got["glide"], 9)
        self.assertEqual(got["end"], 1)
        self.assertEqual(got["sample"], 1)
        self.assertEqual(got["hover"], 2)
        self.assertEqual(got["colors"], 1)
        self.assertEqual(got["resized"], 1)
        self.assertEqual(got["paused"], 1)
        self.assertEqual(got["restored"], 1)
        self.assertEqual(got["replay"], 2)

    def test_an_auto_scale_chart_stops_once_its_scale_rests(self):
        got = self.run_chart(r"""
          const cv = mkCanvas(), ch = new Chart(cv, { max: 'auto', min: 20, series: [{ key: 'down', col: 'accent2', fill: true }] }); ch.size();
          for (let i = 0; i < 400; i++) ch.draw(1, .03);
          const a = cv.ctx.clears; for (let i = 0; i < 50; i++) ch.draw(1, .03);
          data.down.push(400); data.down.shift(); lastPush++;            /* a spike: the scale grows, then rests again */
          const b = cv.ctx.clears; for (let i = 0; i < 400; i++) ch.draw(1, .03);
          const c = cv.ctx.clears; for (let i = 0; i < 50; i++) ch.draw(1, .03);
          out({ still: cv.ctx.clears - c, grew: c - b, before: b - a, mx: ch.mx.v, t: ch.mx.t });""")
        self.assertEqual(got["still"], 0)
        self.assertGreater(got["grew"], 5)
        self.assertEqual(got["before"], 0)
        self.assertEqual(got["mx"], got["t"])

    def test_the_loop_quantizes_the_glide_with_lighter_effects_and_skips_bars_at_rest(self):
        src = read("js", "modules", "monitor.js")
        self.assertIn("frac = paused ? frozenFrac : minI ? 0 : state.lite ? Math.ceil(g * 12) / 12 : g;", src)
        self.assertIn("if (s !== b.last) { b.el.style.transform = s; b.last = s; }", src)
        self.assertIn("if (s !== b.last) { b.el.setAttribute('stroke-dasharray', s); b.last = s; }", src)
        # the battery chart too
        self.assertIn("if (key === drew) return; drew = key; ctx.clearRect(0, 0, w, h);", src)
        # colors read again, the window shown again: every chart draws again
        self.assertIn("function readColors() {\n  drawGen++;", src)
        self.assertIn("document.addEventListener('visibilitychange', () => { if (!document.hidden) drawGen++; });", src)

    def test_the_storage_map_tooltip_at_rest_is_not_written_again(self):
        src = read("js", "modules", "storage.js")
        # compared by value: leaveTab sets the opacity spring straight to 0, which must still reach the page
        self.assertIn("if (op !== tip._shOp) { tip.style.opacity = op; tip._shOp = op; }", src)
        self.assertIn("if (tr !== tip._shTr) { tip.style.transform = tr; tip._shTr = tr; }", src)
        self.assertNotIn("_shRest", src)


class MosaicFlatWithLighterEffects(unittest.TestCase):
    def test_the_tiles_lie_flat_and_do_not_tilt(self):
        css = read("css", "home", "bento.css")
        js = read("js", "home", "bento.js")
        self.assertIn('html[data-lite="1"] .hv-bento .tilt{will-change:auto;transform-style:flat;transition:none}', css)
        self.assertIn('html[data-lite="1"] .hv-bento :is(.art,.meta){transform:none}', css)
        # no tilt, and the glow stays in the middle (on a flat tile each move of it drew the whole tile again)
        self.assertIn("if (SH.state.lite) { if (t.glow.style.length) t.glow.removeAttribute('style'); return; }", js)
        self.assertLess(js.index("if (SH.state.lite) { if (t.glow"), js.index("const r = t.b.getBoundingClientRect(), cl ="))
        # a tile at rest keeps no transform (a 3D one that moves nothing kept it a layer)
        self.assertIn("t.tilt.style.transform = t.rest ? '' :", js)
        # the short tiles' drawing is centred with a 2D translate in every level
        self.assertNotIn("translate3d(0,-50%,0)", css)


class ModuleEntrancesLetGo(unittest.TestCase):
    """A module's entrance (its view, a tab, every [data-asm] header and panel) settles once it ends: held, it kept them
    composited layers (and the whole view an opacity surface) for as long as the module was open."""

    def test_assemble_settles(self):
        core = read("js", "core.js")
        self.assertIn("{ d: 520, delay: base + Math.min(i, 14) * step, e: EASE.spring, settle: true }", core)

    def test_the_view_and_tab_entrances_settle_and_the_view_stays_a_stacking_context(self):
        shell = read("js", "shell.js")
        self.assertEqual(shell.count("anim(to, [{ opacity: 1 }, { opacity: 1 }], { d: 1, settle: 'drop' });"), 2)
        self.assertNotIn("{ opacity: 1 }], { d: 1 })", shell)
        self.assertIn("{ d: 460, delay: 30, e: EASE.glide, settle: true });", shell)
        self.assertIn("{ d: cam ? 560 : 300, delay: 40, e: EASE.glide, settle: true });", shell)
        base = read("css", "base.css")
        self.assertIn(".view{position:absolute;inset:0;visibility:hidden;pointer-events:none;isolation:isolate}", base)


class CalmHomeWithLighterEffects(unittest.TestCase):
    """Lighter effects and nobody using the app (8 s): the GPU fans park and the sky holds still, so a calm Home draws a
    frame only when its data changes."""

    def test_the_fans_park_when_idle(self):
        js = read("js", "home", "bento.js")
        self.assertIn("fansRun(!still && rps > .01 && !(lite && SH.isIdle()), rps);", js)
        self.assertNotIn("45000", js)

    def test_the_sky_holds_still_when_idle(self):
        js = read("js", "shell.js")
        self.assertIn("moving = inten !== 'min' && !(lite && SH.isIdle());", js)
        # still stars and nothing quick going on: nothing is drawn
        self.assertIn("if (!starDirty && !moving && !fast && starAlpha.idle) return;", js)

    def test_no_blur_is_left_without_a_plain_twin(self):
        base = read("css", "base.css")
        pad = read("css", "gamepad.css")
        self.assertIn('html[data-lite="1"] #padHints{-webkit-backdrop-filter:none;backdrop-filter:none;', pad)
        self.assertIn('html[data-lite="1"] .bug-pop{-webkit-backdrop-filter:none;backdrop-filter:none', base)


if __name__ == "__main__":
    unittest.main()
