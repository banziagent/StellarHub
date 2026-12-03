"""Sortable lists (3.1, pendientes #4): SH.sortable in core.js, run in Node with a small stand-in for the page (like
test_color_mode.py), and a sweep of the modules that use it. A click on a column's header: ascending, descending, then
the list's usual order; real values (numbers, dates), names with the interface language's collation, empty values last
in both directions, stable; the choice remembered per list in the settings (listSort)."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UI = os.path.join(ROOT, "stellarhub", "ui")

PRELUDE = r"""
globalThis.window = globalThis;
const noop = () => {}, L = {}, calls = [];
globalThis.matchMedia = () => ({ matches: false, addEventListener: noop });
const root = { dataset: {}, style: { setProperty: noop, removeProperty: noop }, animate: () => ({ finished: Promise.resolve(), cancel: noop }),
  classList: { add: noop, remove: noop, toggle: noop } };
/* the header buttons on "screen": what paint() updates */
const btns = [];
const mkBtn = (key, col) => { const cell = { a: { 'aria-sort': 'none' }, getAttribute(k) { return this.a[k]; }, setAttribute(k, v) { this.a[k] = String(v); } };
  const b = { dataset: { sortKey: key, sortCol: col }, title: '', parentElement: cell, disabled: false, closest(sel) { return sel.startsWith('button.sh-sort') ? this : null; } };
  btns.push(b); return b; };
globalThis.document = { documentElement: root, hidden: false, addEventListener: noop, querySelector: () => null,
  querySelectorAll: s => s === 'button.sh-sort' ? btns : [] };
const store = {};
globalThis.localStorage = { getItem: k => k in store ? store[k] : null, setItem: (k, v) => { store[k] = String(v); }, removeItem: k => { delete store[k]; } };
globalThis.location = { search: '' };
globalThis.addEventListener = (ev, fn) => { (L[ev] ||= []).push(fn); };
globalThis.requestAnimationFrame = noop; globalThis.setInterval = () => 0;
globalThis.MutationObserver = class { observe() {} };
globalThis.chrome = { webview: {} };
const api = new Proxy({}, { get: (_, name) => name === 'then' ? undefined : (...a) => { calls.push([name, ...a]);
  return name === 'settings_get' ? (START.saved || {}) : name === 'info' ? { version: '3.1.0' } : true; } });
globalThis.pywebview = { api };
globalThis.SH = { t: s => s, i18n: { locale: START.locale || 'en-US', lang: (START.locale || 'en').slice(0, 2), pref: 'auto' } };
eval(require('fs').readFileSync(process.env.CORE_JS, 'utf8'));
const click = b => L.click.forEach(f => f({ target: b }));
const tick = ms => new Promise(r => setTimeout(r, ms));
const out = x => { process.stdout.write(JSON.stringify(x)); process.exit(0); };
const COLS = { name: { get: x => x.n }, size: { get: x => x.mb, type: 'num' }, date: { get: x => x.d, type: 'date' } };
const ITEMS = [{ n: 'Zeta', mb: 5, d: '2026-01-02' }, { n: 'alpha', mb: null, d: null }, { n: 'App 10', mb: 20, d: new Date('2025-05-01') },
  { n: 'Beta', mb: 5, d: 'not a date' }, { n: 'App 9', mb: 1, d: Date.UTC(2026, 5, 1) }, { n: '', mb: '', d: '' }, { n: 'gamma', mb: NaN, d: undefined }];
const names = a => a.map(x => x.n);
"""


def run(body, **start):
    d = tempfile.mkdtemp()
    try:
        src = os.path.join(d, "t.js")
        with open(src, "w", encoding="utf-8") as fh:
            fh.write(f"globalThis.START = {json.dumps(start)};\n" + PRELUDE + "(async () => {\n" + body
                     + "\n})().catch(e => { console.log(String(e && e.stack || e)); process.exit(3); });")
        env = dict(os.environ, CORE_JS=os.path.join(UI, "js", "core.js"))
        r = subprocess.run(["node", src], capture_output=True, text=True, encoding="utf-8", timeout=60, env=env)
        assert r.returncode == 0, r.stdout + r.stderr
        return json.loads(r.stdout)
    finally:
        shutil.rmtree(d, True)


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class Helper(unittest.TestCase):
    def test_three_clicks_ascending_descending_usual(self):
        o = run("""
          const seen = [];
          const s = SH.sortable(COLS, { key: 'test.list', onChange: st => seen.push(st) });
          const b = mkBtn('test.list', 'name'), other = mkBtn('test.list', 'size'), foreign = mkBtn('other.list', 'name');
          const steps = [];
          for (let i = 0; i < 3; i++) { click(b); steps.push([s.state, b.parentElement.a['aria-sort'], b.title, other.parentElement.a['aria-sort'], names(s.sort(ITEMS)), s.sort(ITEMS) === ITEMS]); }
          out({ steps, seen, foreign: foreign.parentElement.a['aria-sort'] });
        """)
        (s1, a1, t1, o1, n1, same1), (s2, a2, t2, _, n2, _), (s3, a3, t3, _, n3, same3) = o["steps"]
        self.assertEqual((s1, a1, t1, o1), ({"col": "name", "dir": "asc"}, "ascending", "Sort descending", "none"))
        self.assertEqual(n1, ["alpha", "App 9", "App 10", "Beta", "gamma", "Zeta", ""])   # numbers in names in numeric order, empty last
        self.assertFalse(same1)
        self.assertEqual((s2, a2, t2), ({"col": "name", "dir": "desc"}, "descending", "Back to the usual order"))
        self.assertEqual(n2, ["Zeta", "gamma", "Beta", "App 10", "App 9", "alpha", ""])   # empty still last
        self.assertEqual((s3, a3, t3), (None, "none", "Sort ascending"))
        self.assertTrue(same3)                                                              # the usual order: the list itself
        self.assertEqual(o["seen"], [{"col": "name", "dir": "asc"}, {"col": "name", "dir": "desc"}, None])
        self.assertEqual(o["foreign"], "none")                                              # another list's header is not touched

    def test_real_values_empty_last_and_stable(self):
        o = run("""
          const s = SH.sortable(COLS, { key: 'test.vals' });
          const r = {};
          s.set('size', 'asc'); r.sizeAsc = s.sort(ITEMS).map(x => x.n + ':' + x.mb);
          s.set('size', 'desc'); r.sizeDesc = s.sort(ITEMS).map(x => x.n + ':' + x.mb);
          s.set('date', 'asc'); r.dateAsc = names(s.sort(ITEMS));
          s.set('date', 'desc'); r.dateDesc = names(s.sort(ITEMS));
          /* a big list: ties keep their usual order in both directions */
          const big = Array.from({ length: 5000 }, (_, i) => ({ n: 'n' + i, mb: i % 7 }));
          s.set('size', 'asc'); const a = s.sort(big); s.set('size', 'desc'); const d = s.sort(big);
          const stable = l => l.every((x, i) => i === 0 || l[i - 1].mb !== x.mb || +l[i - 1].n.slice(1) < +x.n.slice(1));
          r.stable = [stable(a), stable(d), a.length, a[0].mb, d[0].mb];
          r.cmp = SH.sortable({ risk: { get: x => x.r, cmp: (a, b) => ['low', 'mid', 'high'].indexOf(a) - ['low', 'mid', 'high'].indexOf(b) } }, { key: 'test.cmp' })
            .set('risk', 'desc').sort([{ r: 'mid' }, { r: 'low' }, { r: null }, { r: 'high' }]).map(x => x.r);
          out(r);
        """)
        # 5 MB twice: Zeta before Beta, as in the list, whichever the direction
        self.assertEqual(o["sizeAsc"], ["App 9:1", "Zeta:5", "Beta:5", "App 10:20", "alpha:null", ":", "gamma:NaN"])
        self.assertEqual(o["sizeDesc"], ["App 10:20", "Zeta:5", "Beta:5", "App 9:1", "alpha:null", ":", "gamma:NaN"])
        self.assertEqual(o["dateAsc"], ["App 10", "Zeta", "App 9", "alpha", "Beta", "", "gamma"])   # bad dates are empty
        self.assertEqual(o["dateDesc"], ["App 9", "Zeta", "App 10", "alpha", "Beta", "", "gamma"])
        self.assertEqual(o["stable"], [True, True, 5000, 0, 6])
        self.assertEqual(o["cmp"], ["high", "mid", "low", None])

    def test_russian_names_follow_the_russian_collation(self):
        o = run("""
          const s = SH.sortable({ name: { get: x => x } }, { key: 'test.ru' }).set('name', 'asc');
          out(s.sort(['Яндекс', 'архиватор', 'Ёлка', 'Ежик', 'Жук', 'банк', 'Архив 10', 'Архив 9']));
        """, locale="ru-RU")
        self.assertEqual(o, ["Архив 9", "Архив 10", "архиватор", "банк", "Ежик", "Ёлка", "Жук", "Яндекс"])

    def test_the_choice_is_remembered_per_list(self):
        o = run("""
          await SH.loadSettings();
          const a = SH.sortable(COLS, { key: 'mod.a' });
          const kept = [a.state, SH.sortable(COLS, { key: 'mod.gone' }).state, SH.sortable(COLS, { key: 'mod.bad' }).state, SH.sortable(COLS, { key: 'mod.proto' }).state];
          a.set('size', 'desc');
          const b = SH.sortable(COLS, { key: 'mod.b' }); b.next('name'); await tick(50);
          const saved = calls.filter(c => c[0] === 'settings_set' && 'listSort' in c[1]).map(c => c[1]);
          const again = SH.sortable(COLS, { key: 'mod.a' }).state;
          b.next('name'); b.next('name');
          out({ kept, saved, again, now: SH.state.settings.listSort, html: a.th('size', 'Size', 'r') });
        """, saved={"listSort": {"mod.a": "name:asc", "mod.gone": "version:asc", "mod.bad": "name:up", "mod.proto": "constructor:asc"}})
        self.assertEqual(o["kept"], [{"col": "name", "dir": "asc"}, None, None, None])     # a column or direction that is not there: usual order
        self.assertEqual(o["saved"][0]["listSort"]["mod.a"], "size:desc")
        self.assertEqual(o["saved"][1]["listSort"]["mod.b"], "name:asc")
        self.assertEqual(o["again"], {"col": "size", "dir": "desc"})
        self.assertNotIn("mod.b", o["now"])                                                 # back to the usual order: forgotten
        html = o["html"]
        self.assertIn('role="columnheader"', html)
        self.assertIn('aria-sort="descending"', html)
        self.assertIn('<button type="button" class="sh-sort" data-sort-key="mod.a" data-sort-col="size"', html)
        self.assertIn('class="sh-th r"', html)

    def test_a_sorter_made_before_the_settings_are_read_still_finds_the_saved_choice(self):
        o = run("""
          const s = SH.sortable(COLS, { key: 'early.list' });
          const before = s.state;
          await SH.loadSettings();
          out([before, s.state, names(s.sort(ITEMS)).slice(0, 2)]);
        """, saved={"listSort": {"early.list": "name:desc"}})
        self.assertEqual(o, [None, {"col": "name", "dir": "desc"}, ["Zeta", "gamma"]])

    def test_a_saved_value_of_the_wrong_shape_is_dropped(self):
        o = run("out([SH.sanitizeSettings({ listSort: ['x'] }), SH.sanitizeSettings({ listSort: { 'a.b': 'name:asc' } })]);")
        self.assertEqual(o, [{}, {"listSort": {"a.b": "name:asc"}}])

    def test_a_disabled_or_unknown_header_does_nothing(self):
        o = run("""
          const s = SH.sortable(COLS, { key: 'k.one' });
          const b = mkBtn('k.one', 'name'); b.disabled = true; click(b);
          const u = mkBtn('k.unknown', 'name'); click(u);
          const n = mkBtn('k.one', 'nope'); click(n);
          out([s.state, calls.filter(c => c[0] === 'settings_set').length]);
        """)
        self.assertEqual(o, [None, 0])


class Sweep(unittest.TestCase):
    """Every list the owner named sorts through the one helper."""
    KEYS = {
        "remover.js": ["remover.programs", "remover.batch", "remover.review", "remover.watch", "remover.quarantine", "remover.history"],
        "updater.js": ["updater.apps", "updater.store", "updater.history"],
        "hangar.js": ["hangar.search"],
        "drivers.js": ["drivers.updates", "drivers.all", "drivers.backups", "drivers.oldcopies", "drivers.history"],
        "storage.js": ["storage.folders", "storage.types", "storage.largest", "storage.duplicates", "storage.changes"],
        "privacy.js": ["privacy.autostarts", "privacy.permissions", "privacy.ports"],
        "monitor.js": ["monitor.processes"],
        "optimizer.js": ["optimizer.startup", "optimizer.services"],
        "benchmark.js": ["benchmark.history"],
        "autopilot.js": ["autopilot.log"],
    }

    def test_the_lists_use_the_shared_helper(self):
        for f, keys in self.KEYS.items():
            with open(os.path.join(UI, "js", "modules", f), encoding="utf-8") as fh:
                src = fh.read()
            self.assertIn("SH.sortable(", src, f)
            self.assertRegex(src, r"\w\.th\(", f)                              # its header cells come from the helper
            for k in keys:
                # remover.watch: one sorter for the sample list, one for the engine's (other columns)
                self.assertEqual(len(re.findall(r"\bkey: '" + re.escape(k) + "'", src)), 2 if k == "remover.watch" else 1, f"{f}: {k}")

    def test_no_module_style_hides_the_sort_arrow(self):
        """A module rule on its header's buttons (the old Programs header hid its icon until .on) would hide the triangle."""
        for p in os.listdir(os.path.join(UI, "css", "modules")):
            with open(os.path.join(UI, "css", "modules", p), encoding="utf-8") as fh:
                css = fh.read()
            self.assertNotRegex(css, r"\.tbl-head button svg", p)
            self.assertNotIn(".sh-sort-ar{", css.replace(" ", ""), p)

    def test_the_arrow_and_its_states_are_styled(self):
        with open(os.path.join(UI, "css", "base.css"), encoding="utf-8") as fh:
            css = fh.read()
        self.assertIn("[aria-sort=descending]>.sh-sort .sh-sort-ar{transform:rotate(180deg)}", css)
        self.assertIn("[aria-sort=ascending]>.sh-sort .sh-sort-ar,[aria-sort=descending]>.sh-sort .sh-sort-ar{opacity:1}", css)


if __name__ == "__main__":
    unittest.main()
