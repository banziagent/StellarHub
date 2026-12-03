"""Home stays as light after a tour of the modules (3.1, pendientes #13). A hidden view kept its endless animations
running (Driver Updater's indeterminate bar, the battery's bolt, the benchmark's satellite, any spinner or skeleton
left in place): each asked for a frame at every refresh of the screen, and Home idled at twice its CPU once the modules
had been visited. 3.1.1: under content-visibility:hidden any animation left on an element still asked for frames (a
paused one doubled them, ~500 finished ones that hold their last frame kept the page at 144 a second), so a hidden view
holds none: a finished one becomes the element's style and goes, an endless or paused one is set aside and comes back
at its time and in its state when the view is shown. The loading sound's check looks only in the view in front. The
functions run in Node, taken from the real files, with a small stand-in for the page."""
import json
import os
import re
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


# elements with classList / closest / matches / querySelectorAll / getAnimations, and animations with the parts of
# the Web Animations API the code reads
FAKE_DOM = r"""
class El {
  constructor(id, cls = [], parent = null) { this.id = id; this.cls = new Set(cls); this.parent = parent; this.kids = []; this.anims = []; this.isConnected = true; this.css = {}; if (parent) parent.kids.push(this); }
  contains(e) { for (; e; e = e.parent) if (e === this) return true; return false; }
  get classList() { const s = this.cls; return { contains: c => s.has(c), add: c => s.add(c), remove: c => s.delete(c) }; }
  closest(sel) { const c = sel.replace('.', ''); for (let e = this; e; e = e.parent) if (e.cls.has(c)) return e; return null; }
  all() { return this.kids.flatMap(k => [k, ...k.all()]); }
  getAnimations(o) { return (o && o.subtree ? [this, ...this.all()] : [this]).flatMap(e => e.anims); }
}
// a cancelled animation leaves its element (as in the browser: getAnimations no longer lists it); play() or pause()
// puts it back. commitStyles writes the last frame into the element's style (or throws: an element not rendered).
class Anim {
  constructor(target, endless = true, state = 'running', fill = 'both') { this.effect = { target, getComputedTiming: () => ({ endTime: endless ? Infinity : 900, fill }) }; this.playState = state; this.currentTime = 1234; this.committed = false; this.noCommit = false; target.anims.push(this); }
  pause() { this.playState = 'paused'; this.attach(); } play() { this.playState = 'running'; this.attach(); }
  cancel() { this.playState = 'idle'; this.currentTime = null; const l = this.effect.target.anims; if (l.includes(this)) l.splice(l.indexOf(this), 1); }
  attach() { const l = this.effect.target.anims; if (!l.includes(this)) l.push(this); }
  commitStyles() { if (this.noCommit) throw new Error('InvalidStateError'); this.committed = true; }
}
class CSSAnim extends Anim { constructor(target, name) { super(target); this.animationName = name; } }
globalThis.CSSAnimation = CSSAnim;
globalThis.getComputedStyle = el => ({ animationName: el.css.animationName || 'none' });
const frames = []; globalThis.requestAnimationFrame = f => frames.push(f);
const frame = () => frames.splice(0).forEach(f => f(16));
const body = new El('body'), views = new El('views', [], body);
const home = new El('v-home', ['view', 'is-on'], views), drivers = new El('v-drivers', ['view'], views), bench = new El('v-benchmark', ['view'], views);
const dialog = new El('dlg', ['overlay'], body);
globalThis.document = { hidden: false, getAnimations: () => [body, ...body.all()].flatMap(e => e.anims) };
globalThis.setInterval = () => 0;
globalThis.SH = {};
const out = x => console.log(JSON.stringify(x));
"""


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


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class HiddenViewsRest(unittest.TestCase):
    CODE = block(read("js", "shell.js"), "const endless = a =>", "SH.restViews = restViews;")

    def run_js(self, body):
        return node(FAKE_DOM + self.CODE + "\n" + body)

    def test_endless_animations_of_hidden_views_rest_and_come_back(self):
        got = self.run_js("""
          const bar = new El('bar', [], new El('hero', [], drivers)), bolt = new El('bolt', [], bench), spin = new El('spin', [], home);
          const a = new Anim(bar), b = new Anim(bolt), c = new Anim(spin), once = new Anim(new El('row', [], drivers), false);
          a.currentTime = 777;
          restViews();
          const st = [a.playState, b.playState, c.playState, once.playState, document.getAnimations().length];
          drivers.classList.add('is-on'); wakeView(drivers);
          const before = a.playState; frame();
          out({ rested: st, before, back: [a.playState, b.playState], time: a.currentTime });""")
        # in sight: left alone; finite: left to end; hidden and endless: no animation object left at all
        self.assertEqual(got["rested"], ["idle", "idle", "running", "running", 2])
        self.assertEqual(got["before"], "idle")                 # back at the view's first frame
        self.assertEqual(got["back"], ["running", "idle"])      # only the view shown again plays
        self.assertEqual(got["time"], 777)                      # where it was

    def test_one_the_module_paused_itself_stays_paused(self):
        got = self.run_js("""
          const sat = new Anim(new El('sat', [], bench), true, 'paused'); sat.currentTime = 50;
          restViews(); const hidden = sat.playState; bench.classList.add('is-on'); wakeView(bench); frame();
          out([hidden, sat.playState, sat.currentTime]);""")
        self.assertEqual(got, ["idle", "paused", 50])

    def test_finished_animations_in_hidden_views_become_style_and_go(self):
        got = self.run_js("""
          const held = new Anim(new El('card', [], drivers), false, 'finished');               // anim(): fill both
          const free = new Anim(new El('row', [], drivers), false, 'finished', 'none');        // holds nothing
          const shown = new Anim(new El('tile', [], home), false, 'finished');                 // in sight
          const stuck = new Anim(new El('cell', [], drivers), false, 'finished'); stuck.noCommit = true;  // not rendered
          const css = new CSSAnim(new El('draw', [], drivers), 'draw'); css.playState = 'finished'; // the stylesheet's own
          restViews();
          out({ held: [held.playState, held.committed], free: [free.playState, free.committed], shown: shown.playState,
                stuck: stuck.playState, css: css.playState });""")
        self.assertEqual(got["held"], ["idle", True])    # its last frame is now the element's style
        self.assertEqual(got["free"], ["idle", False])
        self.assertEqual(got["shown"], "finished")
        self.assertEqual(got["stuck"], "finished")       # could not keep its look: left as it was
        self.assertEqual(got["css"], "finished")         # the stylesheet may take it back later

    def test_a_css_animation_comes_back_only_if_the_stylesheet_still_asks(self):
        got = self.run_js("""
          const e1 = new El('spin', [], drivers), e2 = new El('pulse', [], drivers), e3 = new El('bolt', [], drivers);
          e1.css.animationName = 'spin'; e2.css.animationName = 'none'; e3.css.animationName = 'bolt';
          const a = new CSSAnim(e1, 'spin'), b = new CSSAnim(e2, 'pulse'), c = new CSSAnim(e3, 'bolt');
          restViews();
          new CSSAnim(e3, 'bolt');   // the stylesheet made a new one meanwhile: no second copy
          drivers.classList.add('is-on'); wakeView(drivers); frame();
          out([a.playState, b.playState, c.playState, e3.anims.length]);""")
        self.assertEqual(got, ["running", "idle", "idle", 1])

    def test_one_started_again_or_removed_meanwhile_is_left_alone(self):
        got = self.run_js("""
          const e1 = new El('spin', [], drivers), e2 = new El('bar', [], drivers);
          const a = new Anim(e1), b = new Anim(e2); restViews();
          a.play(); a.currentTime = 5; e2.isConnected = false;
          drivers.classList.add('is-on'); wakeView(drivers); frame();
          out([a.playState, a.currentTime, b.playState]);""")
        self.assertEqual(got, ["running", 5, "idle"])

    def test_outside_the_views_nothing_is_touched(self):
        got = self.run_js("const s = new Anim(new El('spin', [], dialog)); restViews(); out(s.playState);")
        self.assertEqual(got, "running")

    def test_go_rests_and_wakes(self):
        go = read("js", "shell.js")
        go = go[go.index("function go(name"):go.index("SH.go = go;")]
        self.assertIn("to.classList.add('is-on'); wakeView(to);", go)
        self.assertGreaterEqual(go.count("restViews()"), 2)  # when the fade ends, and for views dropped at once


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class LoadingSoundLooksInFront(unittest.TestCase):
    def test_only_the_view_in_front_and_outside_the_views(self):
        src = read("js", "sounds.js")
        code = block(src, "const LOADING = [", "].join(', ');") + "\n" + block(src, "const LOAD_SK", ";") + "\n" \
            + block(src, "function loading() {", "\n}")
        got = node(FAKE_DOM + r"""
          const asked = [];
          El.prototype.matches = function () { return false; };
          El.prototype.querySelectorAll = function (sel) { asked.push(this.id); return this.id === 'v-drivers' ? [{ matches: () => false }] : []; };
          body.children = [views, dialog]; document.body = body;
          document.getElementById = id => [body, ...body.all()].find(e => e.id === id) || null;
          globalThis.state = { view: 'home' };
          SH.onScreen = () => true;
          """ + code + """
          const onHome = loading(), askedHome = asked.slice();
          state.view = 'drivers';
          out({ onHome, asked: askedHome, inDrivers: loading() });""")
        self.assertEqual(got["onHome"], False)            # the drivers radar left in its hidden view is not looked at
        self.assertEqual(got["asked"], ["v-home", "dlg"])
        self.assertTrue(got["inDrivers"])


class DriversBar(unittest.TestCase):
    def test_the_indeterminate_bar_runs_only_while_it_shows(self):
        css = read("css", "modules", "drivers.css")
        rules = [r for r in re.findall(r"([^{}]+)\{([^{}]*animation:duIndet[^{}]*)\}", css) if ".du-indet" in r[0]]
        self.assertTrue(rules)
        for sel, _ in rules:
            self.assertIn(".du-indet.on", sel.strip())


if __name__ == "__main__":
    unittest.main()
