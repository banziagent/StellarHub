"""Home at idle and the lists' first visits (3.1.1, optimization round 3, measured in an isolated copy).

- Home's panels and Mosaic tiles let go of their entrance once it has ended (anim()'s settle): its last frame becomes
  the element's style. An ended animation holding a 3D transform made the compositor redraw the whole Mosaic at each
  step of the GPU fans, and the blur(0px) an entrance out of a blur holds made every panel a surface of its own whose
  every change (a vitals bar) redrew a band the width of the window: a zero blur is written as no filter when the last
  frame keeps a transform.
- The Mosaic's thread cells fade between samples in its own loop (one write per moving cell per tick) instead of a CSS
  transition the page ran at the screen's refresh rate: the same curve, length, reversal and last values.
- App Hangar: an icon that arrives sets the src of the picture already in its box (fixed size) and hides the letter,
  instead of putting an <img> in place of the letter, which laid the whole page out again for each icon.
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


STAGE = r"""
const state = { lite: false }; const motion = () => 1; const EASE = { out: 'o' };
globalThis.innerWidth = 1000; globalThis.innerHeight = 800;
globalThis.getComputedStyle = el => ({ transformStyle: el.t3d || 'flat' });
class Style { setProperty(k, v) { this[k] = v; } }
class Anim {
  constructor(el, kf, o) { this.el = el; this.kf = kf; this.o = o; this.playState = 'running'; this.ls = {}; this.effect = { target: el }; }
  addEventListener(t, f) { (this.ls[t] ||= []).push(f); }
  end() { this.playState = 'finished'; (this.ls.finish || []).forEach(f => f()); }
  commitStyles() { Object.assign(this.el.style, this.kf[this.kf.length - 1]); }
  cancel() { this.playState = 'idle'; }
}
class El { constructor() { this.style = new Style(); this.isConnected = true; } animate(kf, o) { return new Anim(this, kf, o); } getBoundingClientRect() { return { width: 10, height: 10 }; } }
const out = x => console.log(JSON.stringify(x));
const style = el => Object.fromEntries(Object.entries(el.style));
const ENTER = [{ opacity: 0, transform: 'translate3d(0,14px,0)', filter: 'blur(8px)' }, { opacity: 1, transform: 'translate3d(0,0,0)', filter: 'blur(0px)' }];
"""


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class EntranceSettles(unittest.TestCase):
    def run_anim(self, script):
        src = read("js", "core.js")
        code = block(src, "const liveAnims = new WeakMap()", "\n  return a;\n}")
        return node(STAGE + code + "\n" + script)

    def test_an_ended_entrance_becomes_the_style_without_the_blur(self):
        got = self.run_anim(r"""
          const el = new El(); const a = anim(el, ENTER, { d: 600, settle: true });
          const during = style(el); a.end();
          out({ during, after: style(el), state: a.playState });""")
        self.assertEqual(got["during"], {})
        self.assertEqual(got["after"], {"opacity": "1", "transform": "translate(0px)", "filter": "none"})
        self.assertEqual(got["state"], "idle")

    def test_without_settle_the_end_is_held_as_before(self):
        got = self.run_anim(r"""
          const el = new El(); const a = anim(el, ENTER, { d: 600 }); a.end();
          out({ after: style(el), state: a.playState });""")
        self.assertEqual(got, {"after": {}, "state": "finished"})

    def test_a_zero_blur_stays_where_no_transform_is_kept(self):
        got = self.run_anim(r"""
          const a = new El(), b = new El(), c = new El();
          anim(a, [{ opacity: 0, transform: 'scale(.9)', filter: 'blur(6px)' }, { opacity: 1, transform: 'none', filter: 'blur(0px)' }], { settle: true }).end();
          anim(b, [{ opacity: 0, filter: 'blur(12px)' }, { opacity: 1, filter: 'blur(0px)' }], { settle: true }).end();
          anim(c, [{ opacity: 0, transform: 'perspective(1000px) translate3d(0,26px,-220px) rotateX(16deg)', filter: 'blur(10px)' },
                   { opacity: 1, transform: 'perspective(1000px) translate3d(0,0,0) rotateX(0deg)', filter: 'blur(0px)' }], { settle: true }).end();
          out([style(a).filter, style(b).filter, style(c).filter, style(c).transform]);""")
        self.assertEqual(got, ["blur(0px)", "blur(0px)", "none", "translate(0px)"])

    def test_one_taken_over_gone_or_not_holding_is_left_alone(self):
        got = self.run_anim(r"""
          const a = new El(), b = new El(), c = new El(), d = new El();
          const x = anim(a, ENTER, { settle: true }); x.playState = 'idle'; (x.ls.finish || []).forEach(f => f());
          const y = anim(b, ENTER, { settle: true }); b.isConnected = false; y.end();
          const z = anim(c, ENTER, { settle: true, fill: 'none' }); z.end();
          const w = anim(d, [{ transform: 'scale(1)' }, { transform: 'scale(.97)', offset: .4 }], { settle: true }); w.end();
          out([style(a), style(b), style(c), style(d)]);""")
        self.assertEqual(got, [{}, {}, {}, {}])

    def test_a_3d_end_that_moves_nothing_is_written_in_2d(self):
        """round 5: a 3D transform that moves nothing kept the element a composited layer for good; the 2D one shows the same
        and keeps the stacking context and the box for positioned children. Anything that does move in 3D stays as it is."""
        got = self.run_anim(r"""
          const ends = ['translate3d(0,0,0)', 'translate3d(0px, 0px, 0px)', 'translateX(-50%) translate3d(0,0,0) scale(1)',
            'perspective(1000px) translate3d(0,0,0) rotateX(0deg)', 'translateZ(0)', 'scale3d(1,1,1) rotate(3deg)',
            'translate3d(0,0,4px)', 'rotateX(10deg)', 'perspective(900px) rotateY(2deg)', 'scale(1)', 'none', 'translateY(var(--y)) translate3d(0,0,0)'];
          const r = ends.map(t => { const el = new El(); anim(el, [{ opacity: 0 }, { opacity: 1, transform: t }], { settle: true }).end(); return style(el).transform; });
          const p = new El(); p.t3d = 'preserve-3d';
          anim(p, [{ opacity: 0 }, { opacity: 1, transform: 'perspective(1000px) translate3d(0,0,0)' }], { settle: true }).end();
          out([...r, style(p).transform]);""")
        self.assertEqual(got, ["translate(0px)", "translate(0px)", "translateX(-50%) scale(1)", "translate(0px)", "translate(0px)",
                               "rotate(3deg)", "translate3d(0,0,4px)", "rotateX(10deg)", "perspective(900px) rotateY(2deg)", "scale(1)",
                               "none", "translateY(var(--y)) translate3d(0,0,0)", "perspective(1000px) translate3d(0,0,0)"])

    def test_drop_lets_the_stylesheet_show_the_end(self):
        """settle 'drop' (Home's rows, the top bar and the dock): the last frame is the stylesheet's own look, so the ended
        animation just goes and nothing is written (the stylesheet's :active scale works again)."""
        got = self.run_anim(r"""
          const el = new El(), b = new El();
          const a = anim(el, [{ opacity: 0, transform: 'translate3d(-12px,0,0)' }, { opacity: 1, transform: 'translate3d(0,0,0)' }], { keep: true, settle: 'drop' });
          const during = a.playState; a.end();
          const x = anim(b, [{ opacity: 0 }, { opacity: 1 }], { settle: 'drop', fill: 'none' }); x.end();
          out({ during, s: style(el), state: a.playState, other: x.playState });""")
        self.assertEqual(got, {"during": "running", "s": {}, "state": "idle", "other": "finished"})

    def test_a_press_after_it_settles_the_same_way(self):
        got = self.run_anim(r"""
          const el = new El();
          anim(el, ENTER, { settle: true }).end();
          const p = anim(el, [{ transform: 'scale(1)' }, { transform: 'scale(.97)', offset: .4 }, { transform: 'scale(1)' }], { d: 320, settle: true }); p.end();
          out({ s: style(el), state: p.playState });""")
        self.assertEqual(got["s"], {"opacity": "1", "transform": "scale(1)", "filter": "none"})
        self.assertEqual(got["state"], "idle")


class HomeEntrancesSettle(unittest.TestCase):
    """Home's panels, the Mosaic's tiles (entrance and press) and a new Home view settle once their animation ends."""

    def test_callers(self):
        home = read("js", "home.js")
        bento = read("js", "home", "bento.js")
        self.assertIn("{ opacity: 1, transform: 'translate3d(0,0,0)', filter: 'blur(0px)' }], { d: 620, delay: base + (back ? 0 : 420) + i * 60, e: EASE.spring, settle: true }", home)
        self.assertIn("{ opacity: 1, transform: 'scale(1)', filter: 'blur(0px)' }], { d: 520, delay: 100, e: EASE.out, settle: true }", home)
        self.assertIn("e: EASE.spring, settle: true }));", bento)
        self.assertIn("{ transform: 'scale(1)' }], { d: 320, e: EASE.out, settle: true }", bento)
        # round 5: the rows that come in after the panels, the top bar and the dock let go of their entrance too
        self.assertEqual(home.count("e: EASE.spring, keep: true, settle: 'drop' }"), 2)
        shell = read("js", "shell.js")
        self.assertIn("{ opacity: 1, transform: 'none' }], { d: 600, delay: 300, settle: 'drop' });", shell)
        self.assertIn("{ d: 800, delay: 900, e: EASE.spring, settle: 'drop' });", shell)


TH_STAGE = r"""
const ROOT = { dataset: { idle: '0', lite: '0' }, style: { getPropertyValue: k => k === '--f' ? String(globalThis.F ?? 1) : '' } };
globalThis.document = { documentElement: ROOT };
class Cell { constructor() { this.style = {}; } }
const out = x => console.log(JSON.stringify(x));
"""


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class ThreadCellsFade(unittest.TestCase):
    def run_th(self, script):
        src = read("js", "home", "bento.js")
        code = block(src, "const TH = {", "\nfunction thStep(now) {")
        code = code[:code.rindex("\nfunction thStep(now) {")] + "\n" + block(src, "function thStep(now) {", "\n}\n")
        return node(TH_STAGE + code + "\n" + script)

    def test_it_ends_on_the_values_the_stylesheet_ended_on(self):
        got = self.run_th(r"""
          const e = new Cell(); thSet(e, 7, 1000); TH.run.add(e);
          const mid = []; for (let t = 1000; t <= 1800; t += 100) { thStep(t); mid.push(+e.style.opacity); }
          out({ mid, s: e.style, left: TH.run.size });""")
        self.assertEqual(got["s"], {"opacity": "0.742", "fill": "color-mix(in oklab, var(--accent) 70%, var(--accent2))"})
        self.assertEqual(got["left"], 0)
        self.assertAlmostEqual(got["mid"][0], 0.2, places=3)                  # from the stylesheet's .2
        self.assertTrue(all(a <= b for a, b in zip(got["mid"], got["mid"][1:])))
        self.assertGreater(got["mid"][2], 0.2 + (0.742 - 0.2) * 0.6)         # ease-out: most of the way at 200 of 700 ms

    def test_ease_out_curve_and_length(self):
        got = self.run_th(r"""
          const pts = [0, .1, .25, .5, .75, 1].map(x => +thEase(x).toFixed(4));
          globalThis.F = .3; const e = new Cell(); e._o = .28; e._m = 0; thSet(e, 10, 0);
          out({ pts, d: e._f.d });""")
        self.assertEqual(got["pts"][0], 0)
        self.assertEqual(got["pts"][-1], 1)
        def ref(x, x1=.16, y1=1, x2=.3, y2=1):   # cubic-bezier(.16,1,.3,1) (--e-out), by bisection
            lo, hi = 0.0, 1.0
            for _ in range(60):
                t = (lo + hi) / 2
                if 3 * x1 * t * (1 - t) ** 2 + 3 * x2 * t * t * (1 - t) + t ** 3 < x: lo = t
                else: hi = t
            return 3 * y1 * t * (1 - t) ** 2 + 3 * y2 * t * t * (1 - t) + t ** 3
        for x, y in zip([0, .1, .25, .5, .75, 1], got["pts"]):
            self.assertAlmostEqual(y, ref(x), places=3)
        self.assertAlmostEqual(got["d"], 210, places=3)          # 700 ms x --f

    def test_a_reversal_is_shortened_like_css(self):
        got = self.run_th(r"""
          const e = new Cell(); e._o = .28; e._m = 0; thSet(e, 10, 0); thStep(100);
          const back = thEase(100 / 700);
          thSet(e, 0, 100);
          out({ d: e._f.d, want: 700 * back, rs: e._f.rs });""")
        self.assertAlmostEqual(got["d"], got["want"], places=6)
        self.assertEqual(got["rs"], [0.94, 100])

    def test_nobody_around_or_lighter_effects_it_simply_changes(self):
        got = self.run_th(r"""
          const a = new Cell(), b = new Cell();
          thSet(a, 4, 0); thStep(50);
          ROOT.dataset.idle = '1'; thStep(60);                    /* a fade under way ends at once, as transition:none did */
          thSet(b, 9, 70);
          out({ a: a.style, b: b.style, run: TH.run.size });""")
        self.assertEqual(got["a"]["opacity"], "0.544")
        self.assertEqual(got["b"], {"opacity": "0.874", "fill": "color-mix(in oklab, var(--accent) 90%, var(--accent2))"})
        self.assertEqual(got["run"], 0)

    def test_no_css_transition_left_on_the_cells(self):
        css = read("css", "home", "bento.css")
        rule = [l for l in css.splitlines() if l.startswith(".hv-bento .art-cpu .th{")]
        self.assertEqual(rule, [".hv-bento .art-cpu .th{fill:var(--accent2);opacity:.2}"])
        bento = read("js", "home", "bento.js")
        self.assertIn("thStep(now ?? performance.now());", bento)
        self.assertNotIn("e.style.opacity = (.28 + .66 * q / 10).toFixed(3)", bento)


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class HangarIconArrival(unittest.TestCase):
    def test_the_picture_is_there_before_the_icon(self):
        src = read("js", "modules", "hangar.js")
        code = block(src, "const BLANK = ", "\n") + block(src, "function icon(a, cls = '') {", "\n}")
        got = node(r"""
          const esc = s => String(s); const iconSrc = a => a.src || ''; const letter = a => `<i class="hg-lt">${a.name[0]}</i>`;
          """ + code + r"""
          console.log(JSON.stringify([icon({ id: 'a', name: 'Alpha' }), icon({ id: 'b', name: 'Beta', src: 'data:x' }, 'sm')]));""")
        self.assertEqual(got[0], '<span class="hg-ic " data-ic="a"><img src="data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7" alt="" loading="lazy" decoding="async"><i class="hg-lt">A</i></span>')
        self.assertEqual(got[1], '<span class="hg-ic sm" data-ic="b"><img src="data:x" alt="" loading="lazy" decoding="async"></span>')

    def test_an_arriving_icon_sets_the_src_and_leaves_the_box_alone(self):
        src = read("js", "modules", "hangar.js")
        code = block(src, "function applyIcons(map, quiet) {", "\n}")
        got = node(r"""
          const ID = 'hangar', S = { icons: {} }; const esc = s => String(s); let anims = 0; const anim = () => { anims++; };
          const EASE = { spring: 's' };
          class Img { constructor() { this.tagName = 'IMG'; this.src = ''; } }
          class Box { constructor(id, img) { this.dataset = { ic: id }; this.kids = img ? [new Img()] : []; this.cls = new Set(); this.html = null; this.offsetParent = {};
            this.classList = { add: c => this.cls.add(c) }; }
            get firstElementChild() { return this.kids[0] || null; } get firstChild() { return this.kids[0] || null; }
            set innerHTML(h) { this.html = h; this.kids = [new Img()]; } }
          const boxes = [new Box('a', true), new Box('a', true), new Box('b', false)];
          const $$ = () => boxes;
          """ + code + r"""
          applyIcons({ a: 'data:a', b: 'data:b' });
          console.log(JSON.stringify(boxes.map(b => ({ src: b.kids[0].src, got: [...b.cls], html: b.html })).concat([anims])));""")
        self.assertEqual(got[0], {"src": "data:a", "got": ["got"], "html": None})
        self.assertEqual(got[1], {"src": "data:a", "got": ["got"], "html": None})
        self.assertEqual(got[2]["html"], '<img src="data:b" alt="" loading="lazy" decoding="async">')   # a letter put back after an error
        self.assertEqual(got[3], 3)

    def test_the_letter_is_only_hidden(self):
        self.assertIn("#v-hangar .hg-ic.got>.hg-lt{visibility:hidden}", read("css", "modules", "hangar.css"))

    def test_a_broken_picture_shows_the_letter_again(self):
        src = read("js", "modules", "hangar.js")
        line = next(l for l in src.splitlines() if "box.innerHTML = letter(a); }, true);" in l)
        self.assertIn("box.classList.remove('got'); box.innerHTML = letter(a);", line)

    def test_the_icons_pop_in_after_every_read(self):
        body = block(read("js", "modules", "hangar.js"), "function applyIcons(map, quiet) {", "\n}")
        reads, anims = body.index("box.offsetParent"), body.index("pop.forEach(im => anim(")
        self.assertLess(reads, anims)
        self.assertNotIn("anim(", body[:anims])
        self.assertIn("small: true", body[anims:])


if __name__ == "__main__":
    unittest.main()
