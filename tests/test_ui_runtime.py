"""The page at run time (3.1.1, optimization round 2, measured in an isolated copy).

- anim() and what it interrupts: an animation that has ended and holds its end is written into the style and dropped
  (as before); one still running whose properties the new one all animates is dropped without writing the value it had
  at that moment (that froze a row waiting for its entrance at opacity 0, or a slide halfway, once the new one ended);
  one still running that animates something the new one does not runs on to its end.
- The dialog watch (js/gamepad.js) looks for dialogs outside the views and in the views shown, not in every visited
  module (a dialog in a view out of sight never counted), with the same pick.
- Live Monitor's processes write only the cells that changed at each sample, and the row of a closed program is let go.
- Still stars (intensity Minimum) are not redrawn while nothing changes.
- The 3D Home: the scene is built in a task of its own, its shader programs and textures are made ready before the
  entrance starts.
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


ANIM_STAGE = r"""
const state = { lite: false }; const motion = () => 1; const EASE = { out: 'o' };
globalThis.innerWidth = 1000; globalThis.innerHeight = 800;
let seq = 0;
class Anim {
  constructor(kf, o) { this.id = ++seq; this.kf = kf; this.o = o; this.playState = 'running'; this.committed = false; this.cancelled = false; }
  commitStyles() { this.committed = true; }
  cancel() { this.cancelled = true; this.playState = 'idle'; }
}
class El { constructor() { this.made = []; } animate(kf, o) { const a = new Anim(kf, o); this.made.push(a); return a; } getBoundingClientRect() { return { width: 10, height: 10 }; } }
const st = a => ({ committed: a.committed, cancelled: a.cancelled });
const out = x => console.log(JSON.stringify(x));
"""


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class AnimInterrupt(unittest.TestCase):
    def run_anim(self, script):
        src = read("js", "core.js")
        code = block(src, "const liveAnims = new WeakMap()", "\n  return a;\n}")
        return node(ANIM_STAGE + code + "\n" + script)

    def test_a_waiting_entrance_is_not_frozen_by_a_press(self):
        got = self.run_anim(r"""
          const el = new El();
          const enter = anim(el, [{ opacity: 0, transform: 'translate3d(0,10px,0)' }, { opacity: 1, transform: 'none' }], { d: 400, delay: 300 });
          const press = anim(el, [{ transform: 'scale(1)' }, { transform: 'scale(.97)' }], { d: 200 });
          /* the entrance (opacity too) runs on to its end: not written into the style at opacity 0 */
          const r1 = st(enter);
          const again = anim(el, [{ opacity: 0, transform: 'none' }, { opacity: 1, transform: 'none' }], { d: 300 });
          out({ r1, r2: st(enter), press: st(press) });""")
        self.assertEqual(got["r1"], {"committed": False, "cancelled": False})
        # a new one that animates all of it takes over: dropped, never written halfway
        self.assertEqual(got["r2"], {"committed": False, "cancelled": True})
        self.assertEqual(got["press"], {"committed": False, "cancelled": True})

    def test_an_ended_one_that_holds_its_end_is_written_then_dropped(self):
        got = self.run_anim(r"""
          const el = new El();
          const a = anim(el, [{ opacity: 0 }, { opacity: 1 }], { d: 100 }); a.playState = 'finished';
          const b = anim(el, [{ transform: 'none' }, { transform: 'scale(.9)' }], { d: 100, fill: 'none' }); b.playState = 'finished';
          anim(el, [{ transform: 'scale(1)' }, { transform: 'scale(1.1)' }], { d: 100 });
          out({ a: st(a), b: st(b) });""")
        self.assertEqual(got["a"], {"committed": True, "cancelled": True})    # held opacity 1: kept as the style
        self.assertEqual(got["b"], {"committed": False, "cancelled": True})   # fill none: nothing left to keep

    def test_keep_leaves_the_others_alone(self):
        got = self.run_anim(r"""
          const el = new El();
          const a = anim(el, [{ opacity: 0 }, { opacity: 1 }], { d: 100 });
          anim(el, [{ opacity: 1 }, { opacity: 0 }], { d: 100, keep: true });
          out({ a: st(a) });""")
        self.assertEqual(got["a"], {"committed": False, "cancelled": False})

    def test_no_running_animation_is_ever_written_into_the_style(self):
        got = self.run_anim(r"""
          const el = new El(); const all = [];
          const kfs = [[{ opacity: 0 }, { opacity: 1 }], [{ transform: 'a' }, { transform: 'b' }], [{ opacity: 1, filter: 'blur(0px)' }, { opacity: 0, filter: 'blur(4px)' }],
                       [{ transform: 'x', opacity: 1 }, { transform: 'y', opacity: 0 }]];
          for (let i = 0; i < 40; i++) { const a = anim(el, kfs[i % kfs.length], { d: 100, fill: i % 3 ? 'both' : 'none' }); all.push(a); if (i % 5 === 0) all[Math.floor(i / 2)].playState = 'paused'; }
          out({ written: all.filter(a => a.committed).length, kept: all.filter(a => !a.cancelled).length });""")
        self.assertEqual(got["written"], 0)
        self.assertLessEqual(got["kept"], 4)   # at most one per kind of property set still running


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class DialogWatchLooksWhereADialogCanShow(unittest.TestCase):
    def test_same_pick_without_walking_the_views_out_of_sight(self):
        src = read("js", "gamepad.js")
        modals = block(src, "const MODALS = [", "];")
        top = block(src, "function modalRoots() {", "\n}") + "\n" + block(src, "function modalTop() {", "\n}")
        got = node(r"""
          let walked = 0;
          const state = { palOpen: false, setOpen: false };
          const $ = () => null;
          /* a small page: body > [overlays..., #views > .view (one or two shown), more overlays] */
          class N {
            constructor(kinds = [], o = {}) { this.kinds = kinds; this.children = []; this.parent = null; this.z = o.z || 0; this.id = o.id || ''; this.on = !!o.on; this.name = o.name || ''; this.hide = !!o.hide;
              this.classList = { contains: c => c === 'is-on' && this.on }; }
            add(...k) { for (const c of k) { c.parent = this; this.children.push(c); } return this; }
            matches(sel) { return sel.split(',').some(s => this.kinds.includes(s)); }
            *walk() { for (const c of this.children) { walked++; yield c; yield* c.walk(); } }
            querySelectorAll(sel) { return [...this.walk()].filter(e => e.matches(sel)); }
            closest(s) { for (let n = this; n; n = n.parent) if ((s === '.view' && n.isView) || (s === '#sheet' && n.id === 'sheet')) return n; return null; }
          }
          const visible = e => { for (let n = e; n; n = n.parent) if (n.hide || (n.isView && !n.on)) return false; return true; };
          const getComputedStyle = e => ({ zIndex: String(e.z) });
          """ + modals + "\n" + top + r"""
          function oldTop() {
            let b = null, bz = -1;
            for (const sel of MODALS) for (const o of document.body.querySelectorAll(sel)) {
              if (!visible(o)) continue;
              const z = (parseInt(getComputedStyle(o).zIndex, 10) || 0) + (o.closest('.view') || o.closest('#sheet') ? 0 : 100);
              if (z >= bz) { b = o; bz = z; }
            }
            return b;
          }
          let seed = 11; const rnd = n => { seed = (seed * 16807) % 2147483647; return seed % n; };
          const kinds = () => Array.from({ length: 1 + rnd(2) }, () => MODALS[rnd(MODALS.length)]);
          const fails = []; let wOld = 0, wNew = 0;
          for (let t = 0; t < 300; t++) {
            let id = 0; const mk = (o = {}) => { const n = new N(rnd(3) ? kinds() : [], { z: [0, 40, 60][rnd(3)], hide: rnd(5) === 0, name: 'n' + (++id), ...o }); return n; };
            const body = new N();
            const views = new N([], { id: 'views' });
            for (let v = 0; v < 6; v++) { const view = new N([], { on: v === 0 || (v === 3 && rnd(2) === 0), name: 'v' + v }); view.isView = true; for (let k = 0; k < 40; k++) view.add(mk()); view.children[rnd(40)].add(mk()); views.add(view); }
            body.add(mk(), mk(), views, mk(), new N([], { id: 'sheet' }).add(mk()), mk());
            globalThis.document = { body };
            walked = 0; const a = oldTop(); wOld += walked; walked = 0; const b = modalTop(); wNew += walked;
            if ((a && a.name) !== (b && b.name)) fails.push([t, a && a.name, b && b.name]);
          }
          console.log(JSON.stringify({ fails: fails.slice(0, 5), wOld, wNew }));""")
        self.assertEqual(got["fails"], [])
        self.assertLess(got["wNew"], got["wOld"] / 2)   # the views out of sight are not walked


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class ProcessRowsWriteWhatChanged(unittest.TestCase):
    def test_only_changed_cells_are_written(self):
        src = read("js", "modules", "monitor.js")
        code = block(src, "function fillRow(el, p) {", "\n}")
        got = node(r"""
          let writes = 0, tints = 0;
          class Cell { constructor(k) { this.dataset = { c: k }; this._t = ''; this.style = { setProperty: () => { tints++; } }; }
            set textContent(v) { writes++; this._t = String(v); } get textContent() { return this._t; } }
          const cells = ['cpu', 'ram', 'gpu', 'disk', 'net'].map(k => new Cell(k));
          const sub = { textContent: '' };
          const el = { dataset: { ic: '0' } };
          const $ = (s, e) => s === '.pn span' ? sub : null, $$ = () => cells;
          const procSub = p => p.exe, clamp01 = x => Math.max(0, Math.min(1, x));
          const CELL = { cpu: v => v.toFixed(1) + ' %', ram: v => Math.round(v) + ' MB', gpu: v => v + ' %', disk: v => v + ' MB/s', net: v => v + ' Mb/s' };
          const HEAT = { cpu: 100, ram: 4000, gpu: 100, disk: 100, net: 100 };
          """ + code + r"""
          const p = { exe: 'a.exe', cpu: 1.04, ram: 512, gpu: 0, disk: 0, net: 0 };
          fillRow(el, p); const w1 = writes, t1 = tints;
          fillRow(el, p); const w2 = writes - w1, t2 = tints - t1;
          p.cpu = 3.2; fillRow(el, p); const w3 = writes - w1, t3 = tints - t1;
          console.log(JSON.stringify({ w1, t1, w2, t2, w3, t3, cpu: cells[0].textContent }));""")
        self.assertEqual((got["w1"], got["t1"]), (5, 5))     # a new row: every cell
        self.assertEqual((got["w2"], got["t2"]), (0, 0))     # the same sample again: nothing written
        self.assertEqual((got["w3"], got["t3"]), (1, 1))     # one value moved: that cell only
        self.assertEqual(got["cpu"], "3.2 %")


class StillStarsAreNotRedrawn(unittest.TestCase):
    def test_minimum_intensity_returns_before_drawing(self):
        src = read("js", "shell.js")
        body = block(src, "function drawStars(dt, t) {", "\n}")
        skip = body.index("if (!starDirty && !moving && !fast && starAlpha.idle) return;")
        self.assertLess(skip, body.index("starDirty = false; starCleared = false;"))   # before the canvas is cleared
        self.assertGreater(skip, body.index("const fast = "))
        self.assertIn("moving = inten !== 'min'", body)



@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class Model3dWarmsUpFirst(unittest.TestCase):
    def test_programs_then_one_texture_per_frame_then_the_entrance(self):
        src = read("js", "home", "model3d.js")
        code = block(src, "function warm(R0, my) {", "\n}")
        got = node(r"""
          const log = []; let mounted = true, token = 1, polls = 0, frames = 0;
          globalThis.requestAnimationFrame = f => setTimeout(() => { frames++; log.push('F'); f(); }, 1);
          const mats = [{ map: { isTexture: true, n: 'a' } }, { map: { isTexture: true, n: 'b' }, emissiveMap: { isTexture: true, n: 'c' } }];
          const prog = { isReady() { polls++; return polls > 3; } };
          const renderer = { compile() { log.push('C'); return new Set(mats); }, properties: { get: () => ({ currentProgram: prog }) },
            initTexture(t) { log.push('T' + t.n); } };
          const scene = { traverse(f) { f({ material: mats[0] }); f({ material: [mats[1]] }); } };
          let R = { renderer, scene, camera: {}, tex: [mats[0].map] };
          """ + code + r"""
          warm(R, 1).then(() => {
            const s = log.join(' ');
            /* stopped half way when the view goes */
            log.length = 0; polls = 0; R = { ...R }; const R2 = R;
            const p = warm(R2, 1); token = 2;
            p.then(() => console.log(JSON.stringify({ s, after: log.join(' ') })));
          });""")
        self.assertEqual(got["s"], "C F Ta F Tb F Tc")   # compiled first, then one texture per frame, each once
        self.assertEqual(got["after"], "")               # a newer mount before it starts: nothing is sent

    def test_the_entrance_waits_for_the_warm_up(self):
        src = read("js", "home", "model3d.js")
        mount = block(src, "  mount(el, ctx) {", "\n  },")
        self.assertIn("loadThree().then(() => new Promise(r => setTimeout(r))).then(", mount)   # build: a task of its own
        self.assertLess(mount.index("return warm(R1, my).then("), mount.index("tickers.add(frame)"))
        self.assertLess(mount.index("return warm(R1, my).then("), mount.index("anim(cv, [{ opacity: 0, filter: 'blur(12px)' }"))


class ClosedProgramsLeaveTheRowMap(unittest.TestCase):
    def test_a_closed_program_s_row_is_dropped_and_a_filtered_one_kept(self):
        src = read("js", "modules", "monitor.js")
        body = block(src, "function renderProcs(", "\n}")
        self.assertIn("const alive = new Set(procList().filter(p => p.alive).map(p => p.id));", body)
        self.assertIn("if (!alive.has(id)) rowEls.delete(id);", body)


if __name__ == "__main__":
    unittest.main()
