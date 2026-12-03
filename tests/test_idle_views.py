"""Home stays as light after a tour of the modules (3.1, pendientes #13). A hidden view kept its endless animations
running (Driver Updater's indeterminate bar, the battery's bolt, the benchmark's satellite, any spinner or skeleton
left in place): each asked for a frame at every refresh of the screen, and Home idled at twice its CPU once the modules
had been visited. shell.js pauses them when a view is hidden and plays them again when it is shown; the loading sound's
check looks only in the view in front. The functions run in Node, taken from the real files, with a small stand-in
for the page."""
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
  constructor(id, cls = [], parent = null) { this.id = id; this.cls = new Set(cls); this.parent = parent; this.kids = []; this.anims = []; if (parent) parent.kids.push(this); }
  get classList() { const s = this.cls; return { contains: c => s.has(c), add: c => s.add(c), remove: c => s.delete(c) }; }
  closest(sel) { const c = sel.replace('.', ''); for (let e = this; e; e = e.parent) if (e.cls.has(c)) return e; return null; }
  all() { return this.kids.flatMap(k => [k, ...k.all()]); }
  getAnimations(o) { return (o && o.subtree ? [this, ...this.all()] : [this]).flatMap(e => e.anims); }
}
class Anim {
  constructor(target, endless = true, state = 'running') { this.effect = { target, getComputedTiming: () => ({ endTime: endless ? Infinity : 900 }) }; this.playState = state; target.anims.push(this); }
  pause() { this.playState = 'paused'; } play() { this.playState = 'running'; }
}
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

    def test_endless_animations_of_hidden_views_pause_and_come_back(self):
        got = self.run_js("""
          const bar = new El('bar', [], new El('hero', [], drivers)), bolt = new El('bolt', [], bench), spin = new El('spin', [], home);
          const a = new Anim(bar), b = new Anim(bolt), c = new Anim(spin), once = new Anim(new El('row', [], drivers), false);
          restViews();
          const rested = [a.playState, b.playState, c.playState, once.playState];
          drivers.classList.add('is-on'); wakeView(drivers);
          out({ rested, back: [a.playState, b.playState] });""")
        self.assertEqual(got["rested"], ["paused", "paused", "running", "running"])  # in front: left alone; finite: left to end
        self.assertEqual(got["back"], ["running", "paused"])                       # only the view shown again plays

    def test_one_the_module_paused_itself_stays_paused(self):
        got = self.run_js("""
          const sat = new Anim(new El('sat', [], bench), true, 'paused');
          restViews(); bench.classList.add('is-on'); wakeView(bench); out(sat.playState);""")
        self.assertEqual(got, "paused")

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
