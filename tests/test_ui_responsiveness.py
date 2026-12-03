"""The page answers at once after a tour of the modules (3.1.1, optimization round 1, measured in an isolated copy).

- A list that slides its rows to their new places (FLIP: a sort, a search, a filter) reads every new place before the
  first slide starts. Reading one place after each new animation laid the whole list out again, row by row: a sort of
  the ~150 programs held the click for 60-90 ms, a letter typed in the processes' search 45-96 ms. And a row's slide
  stops only the row's previous slide: anim() writes every animation it interrupts into the row's style
  (commitStyles), and that write before the next row's slide laid the list out again too.
- The fade on scrollable areas measures only the part it scans: its sizes read in a view out of sight
  (content-visibility:hidden) laid that whole view out again, 10-20 ms each, and after a tour any change on screen
  (a theme, a toast, the palette) held the page for 80-250 ms.
- The benchmark's charts wait while their view is out of sight: offsetParent alone forced a style update of the hidden
  view at every frame.
The functions run in Node, taken from the real files, with a small stand-in for the page."""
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


# rows in a list: a read of a place is logged as R, a new animation as W; a read after a W is a forced layout
ROWS = r"""
const log = [];
class Row {
  constructor(id, top) { this.id = id; this.top = top; this.hidden = false; }
  getBoundingClientRect() { log.push('R'); return { top: this.top }; }
}
const box = { children: [] };
const opts = {};
globalThis.anim = (el, kf, o) => { log.push('W'); moved[el.id] = parseFloat(/-?[\d.]+/.exec(kf[0].transform)[0]); opts[el.id] = o;
  return { cancel() { log.push('C'); } }; };
globalThis.EASE = { spring: 'x' };
const moved = {};
const rows = [new Row('a', 0), new Row('b', 50), new Row('c', 100), new Row('d', 150)];
box.children = rows.slice();
const reverse = () => { box.children = rows.slice().reverse(); box.children.forEach((r, i) => { r.top = i * 50; }); };
const out = x => console.log(JSON.stringify(x));
"""


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class FlipReadsFirst(unittest.TestCase):
    def run_flip(self, path):
        src = read(*path)
        code = block(src, "const slide = (el, kf, o) =>", "};") + "\n" + block(src, "function flip(container, mutate) {", "\n}")
        return node(ROWS + code + """
          flip(box, () => { log.push('M'); reverse(); });
          const after = log.slice(log.indexOf('M') + 1).join(''), first = { ...moved };
          log.length = 0;
          flip(box, () => { log.push('M'); box.children = rows.slice(); box.children.forEach((r, i) => { r.top = i * 50; }); });
          const again = log.slice(log.indexOf('M') + 1).join('');
          out({ after, again, first, keep: opts.a.keep, fill: opts.a.fill });""")

    def check(self, got):
        self.assertNotIn("WR", got["after"])                       # no read after the first slide
        self.assertEqual(got["after"], "RRRRWWWW")
        self.assertEqual(got["again"], "RRRRCWCWCWCW")             # only the row's own last slide is stopped
        self.assertEqual(got["first"], {"a": -150, "b": -50, "c": 50, "d": 150})  # the same slides as before
        self.assertTrue(got["keep"])                               # anim() does not write what it interrupts
        self.assertEqual(got["fill"], "backwards")

    def test_remover(self):
        self.check(self.run_flip(("js", "modules", "remover.js")))

    def test_drivers(self):
        self.check(self.run_flip(("js", "modules", "drivers.js")))

    def test_processes_and_largest_files_read_before_they_slide(self):
        src = read("js", "modules", "monitor.js")
        body = block(src, "function renderProcs(reorder, force) {", "\n}")
        tail = body[body.index("procBody.appendChild(el); });"):]
        loop = tail[tail.index("list.forEach((p, i) => {"):]
        self.assertIn("const now = list.map(", tail[:tail.index("list.forEach((p, i) => {")])
        self.assertNotIn("getBoundingClientRect", loop)
        st = read("js", "modules", "storage.js")
        for start in ("function flipSort(list) {", "BIG.removed.delete(id); const l ="):
            part = st[st.index(start):]
            part = part[:part.index("\n", part.index("(r, [{ transform: `translate3d(0,${dy}px,0)` }"))]
            slide = part[part.rindex("$$('.st-br'"):]
            self.assertRegex(slide, r"^\$\$\('\.st-br', l(ist)?\)\.map\(r => \[r, r\.getBoundingClientRect\(\)\.top\]\)\.forEach")
        self.assertIn("if (Math.abs(dy) > 1) slide(r, [", st[st.index("function flipSort(list) {"):])


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class ScrollFadeMeasuresWhatItScans(unittest.TestCase):
    def test_areas_out_of_the_scanned_part_are_not_measured(self):
        src = read("js", "core.js")
        code = block(src, "const sfSet = new Set();", "\n}\nfunction sfApply") + "(el, max, top) { el.cls = [max, top]; }"
        got = node(r"""
          const reads = [];
          class El {
            constructor(id, parent) { this.id = id; this.parent = parent; this.firstKid = null; this.cls = null; this.dataset = {};
              this.classList = { contains: () => false, add() {}, remove() {}, toggle() {} }; this.isConnected = true; }
            get lastElementChild() { return null; }
            get clientHeight() { reads.push(this.id); return 100; }
            get scrollHeight() { reads.push(this.id); return 500; }
            get scrollTop() { return 0; }
            closest() { return null; }
          }
          globalThis.Element = function () {}; Element.prototype = {};
          globalThis.getComputedStyle = () => ({ overflowY: 'visible', backgroundColor: 'x', borderBottomWidth: '1' });
          const view = new El('view'), list = new El('list', view), hidden = new El('hidden');
          view.contains = e => e === view || e === list; view.classList.contains = c => c === 'view';
          """ + code + r"""
          sfSet.add(list); sfSet.add(hidden);
          sfScan(view);
          console.log(JSON.stringify({ reads, list: list.cls, hidden: hidden.cls }));""")
        self.assertNotIn("hidden", got["reads"])
        self.assertEqual(got["list"], [400, 0])
        self.assertIsNone(got["hidden"])

    def test_a_resize_skips_the_views_out_of_sight(self):
        src = read("js", "core.js")
        line = next(ln for ln in src.splitlines() if ln.startswith("addEventListener('resize'") and "sfSet" in ln)
        self.assertIn("[...sfSet].filter(el => !el.closest('.view:not(.is-on)'))", line)


class BenchmarkChartsWaitOutOfSight(unittest.TestCase):
    def test_both_chart_ticks_look_at_their_view_first(self):
        src = read("js", "modules", "benchmark.js")
        self.assertIn("const outOfSight = c => { const v = c.closest('.view'); return !!v && !v.classList.contains('is-on'); };", src)
        ticks = re.findall(r"if \((outOfSight\([^)]*\)) \|\| !(this\.)?c\.offsetParent\) return;", src)
        self.assertEqual(len(ticks), 2)
        self.assertNotRegex(src, r"if \(!(this\.)?c\.offsetParent\) return;")


if __name__ == "__main__":
    unittest.main()
