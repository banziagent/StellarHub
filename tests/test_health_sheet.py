"""Health over time in the interface (3.0.0, ui/js/health.js), run in Node against the small DOM stand-in of
test_ui_dialogs with the real mini sheet: Home's card gets at most one chip (only for an alert) and its label, a tap
opens the sheet with its groups, sparklines, sentences and actions, the first days show "not enough data yet"
(collecting), Got it hides the chip, the range switch asks the engine again, a row's action opens its module, the
Settings > Data row clears with a second click, and sample mode (no engine) shows a believable history. Plus the
card's wiring in home.js and the CSS (tokens only, light and dark)."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

from tests.test_ui_dialogs import DOM, read

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SETUP = r"""
const went = [], calls = [], toasts = [], listeners = {};
let E = {};
globalThis.requestAnimationFrame = f => setTimeout(f, 0);
Object.assign(SH, { has: () => true, $, $$: (s, r) => $$(s, r), anim, EASE, ic, esc, assemble: noop, effInt: () => 'max', motion: () => 0,
  go: (m, o) => went.push([m, o || null]), modal: { open: null }, placeSeg: noop,
  tc: (c, s, v) => t(s, v), fmtPct: v => v + '%', fmtInt: v => String(v), fmt1: v => String(v),
  emptyState: o => `<div class="empty es es-${o.art}${o.cls ? ' ' + o.cls : ''}"><b>${o.title}</b><p>${o.text}</p></div>`,
  state: { settings: { healthHistory: true, confirmDanger: true } }, toast: m => toasts.push(m),
  on: (ev, f) => (listeners[ev] ||= []).push(f), emit: (ev, d) => (listeners[ev] || []).forEach(f => f(d)),
  engine: async (mod, fn, ...a) => { calls.push([mod, fn, ...a]); return typeof E[fn] === 'function' ? E[fn](...a) : E[fn]; } });
SH.sound.claim = () => sounds.push('claim');
const rows = [];
SH.settingsRows = { add: (sec, r) => rows.push([sec, r]) };
const fs = require('fs');
eval(fs.readFileSync(process.env.MINISHEET_JS, 'utf8'));
eval(fs.readFileSync(process.env.HEALTH_JS, 'utf8'));
const root = $('.ms-o'), box = $('.ms');
const card = document.body.appendChild(new El('div'));
card.innerHTML = '<div class="pan healthp" data-health="" data-status="good" role="button" tabindex="0"><div class="hh"><div><div class="h-tl"><b id="hTitle">System health: good</b><span class="chip h-chip" id="hChip"></span></div></div></div></div>';
const hp = $('.healthp');
const SUMMARY = { days: 41, since: '2026-10-19', range: '30d', enabled: true, notes: ['Memory was nearly full on most days this week.'],
  alert: { id: 'S1', level: 'warn', chip: 'D: filling up', text: 'At this pace, D: fills up in about 9 days.', row: 'vol:D:' },
  rows: [
    { id: 'disk:a', group: 'disks', icon: 'ssd', title: 'Test SSD', value: '5%', level: 'ok', text: 'Test SSD lost less than 1% of its life this month.', note: null,
      spark: { pts: [[0, 4], [10, 4], [29, 5]], n: 30, a: '4%', b: '5%', unit: '%' }, action: null },
    { id: 'vol:D:', group: 'space', icon: 'storage', title: 'D:', value: '104 GB', level: 'warn', text: 'At this pace, D: fills up in about 9 days.', note: null,
      spark: { pts: [[0, 260], [29, 104]], n: 30, a: '260 GB', b: '104 GB', unit: 'GB' }, action: { go: 'storage', tab: 'map', label: 'See what takes up space' } },
    { id: 'boot', group: 'boot', icon: 'power', title: 'Startup', value: '21 s', level: 'ok', text: 'Windows takes about 21 s to start.', note: null, spark: null, action: null },
  ] };
const view = () => ({ on: root.classList.contains('on'), title: ($('#msTitle', box) || {}).textContent, sub: ($('.ms-sub', box) || {}).textContent,
  acts: $$('[data-ms-act]', box).map(b => b.textContent), groups: $$('.hl-g', box).map(g => g.dataset.g),
  sparks: $$('svg.hl-sp', box).map(s => s.getAttribute('aria-label')), roles: $$('svg.hl-sp', box).map(s => s.getAttribute('role')),
  texts: $$('.hl-t', box).map(p => p.textContent), values: $$('.hl-v', box).map(v => v.textContent),
  names: $$('.hl-n', box).map(v => v.textContent), go: $$('[data-hl-go]', box).map(b => [b.dataset.hlGo, b.dataset.hlTab, b.textContent]),
  ack: $$('[data-hl-ack]', box).map(b => [b.dataset.hlAck, b.closest('.hl-r').dataset.row]), empty: !!$('.es-first', box),
  collecting: ($('.hl-col .chip', box) || {}).textContent || null, notes: $$('.hl-notes', box).map(p => p.textContent),
  levels: $$('.hl-r', box).map(r => r.className) });
"""


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class Sheet(unittest.TestCase):
    def run_js(self, code, search=""):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        src = os.path.join(d, "t.js")
        loc = f"globalThis.location = {{ search: {json.dumps(search)} }};\n"
        with open(src, "w", encoding="utf-8") as fh:
            fh.write(DOM + loc + SETUP + "(async () => {\n" + code + "\n})().catch(e => { console.log(String(e && e.stack || e)); process.exit(3); });")
        env = dict(os.environ, MINISHEET_JS=os.path.join(ROOT, "stellarhub", "ui", "js", "minisheet.js"),
                   HEALTH_JS=os.path.join(ROOT, "stellarhub", "ui", "js", "health.js"))
        r = subprocess.run(["node", src], capture_output=True, text=True, encoding="utf-8", timeout=60, env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return json.loads(r.stdout)

    def test_the_card_chip_only_for_an_alert(self):
        out = self.run_js(r"""
          E.alert = null; await SH.health.card();
          const calm = { hidden: $('#hChip').hidden, label: hp.getAttribute('aria-label') };
          E.alert = { id: 'D3', level: 'warn', chip: 'Disk wear rising', text: 'Test SSD is wearing faster than usual.' };
          await SH.health.card();
          const warn = { hidden: $('#hChip').hidden, text: $('#hChip').textContent, cls: $('#hChip').className, label: hp.getAttribute('aria-label'),
            tip: $('#hChip').getAttribute('title') };
          E.alert = { id: 'D1', level: 'bad', chip: 'Disk problem', text: 'x' }; await SH.health.card();
          const bad = $('#hChip').className;
          out({ calm, warn, bad, chips: $$('.h-chip').length, sounds });
        """)
        self.assertEqual(out["calm"], {"hidden": True, "label": "System health: good. No trends to look at"})
        self.assertEqual((out["warn"]["hidden"], out["warn"]["text"], out["warn"]["label"]),
                         (False, "Disk wear rising", "System health: good. Disk wear rising"))
        self.assertIn("warn", out["warn"]["cls"])
        self.assertIn("bad", out["bad"])
        self.assertEqual(out["chips"], 1)                     # never more than one
        self.assertEqual(out["sounds"], [])                   # a chip appearing is silent

    def test_the_sheet_with_its_history(self):
        out = self.run_js(r"""
          E.summary = r => ({ ...SUMMARY, range: r }); E.alert = SUMMARY.alert;
          const h = SH.health.open(hp); await tick(5);
          out({ v: view(), id: box.dataset.ms, asked: calls.filter(c => c[1] === 'summary'), seg: $$('[data-hl-range]', box).map(b => [b.dataset.hlRange, b.className, b.getAttribute('aria-selected')]) });
        """)
        v = out["v"]
        self.assertTrue(v["on"])
        self.assertEqual((out["id"], v["title"], v["sub"]), ("health", "Health over time", "41 days recorded on this PC"))
        self.assertEqual(v["acts"], ["Open Live Monitor", "Close"])
        self.assertEqual(v["groups"], ["disks", "space", "boot"])
        self.assertEqual(v["sparks"], ["From 4% to 5% in 30 days", "From 260 GB to 104 GB in 30 days"])
        self.assertEqual(v["roles"], ["img", "img"])
        self.assertEqual(v["values"], ["5%", "104 GB", "21 s"])
        self.assertEqual(v["names"], ["Test SSD", "D:", ""])  # a group of one says its name once
        self.assertEqual(v["texts"][1], "At this pace, D: fills up in about 9 days.")
        self.assertEqual(v["go"], [["storage", "map", "See what takes up space"]])   # only on the row that needs it
        self.assertEqual(v["ack"], [["S1", "vol:D:"]])
        self.assertFalse(v["empty"])
        self.assertIsNone(v["collecting"])
        self.assertEqual(v["notes"], ["Memory was nearly full on most days this week."])
        self.assertIn("lv-warn", v["levels"][1])
        self.assertEqual(out["asked"], [["health", "summary", "30d"]])
        self.assertEqual(out["seg"], [["30d", "on", "true"], ["1y", "", "false"]])

    def test_not_enough_data_yet(self):
        out = self.run_js(r"""
          E.alert = null;
          E.summary = { days: 3, since: '2026-11-27', range: '30d', enabled: true, notes: [], alert: null,
            rows: [{ id: 'disk:a', group: 'disks', icon: 'ssd', title: 'Test SSD', value: '5%', level: 'ok', text: null, note: null, spark: null, action: null }] };
          SH.health.open(hp); await tick(5);
          const a = view(), esText = $('.es-first', box).textContent;
          E.summary = { ...E.summary, days: 0, rows: [] }; SH.minisheet.close(); await tick(5);
          SH.health.open(hp); await tick(5);
          out({ a, esText, b: view() });
        """)
        a = out["a"]
        self.assertTrue(a["empty"])
        self.assertIn("Your PC’s health diary has started", out["esText"])
        self.assertIn("Trends show up here after a week.", out["esText"])
        self.assertEqual(a["collecting"], "Collecting: 3 of 7 days")
        self.assertEqual((a["sparks"], a["values"], a["texts"]), ([], ["5%"], []))   # today's values, no sparkline
        self.assertEqual(a["sub"], "3 days recorded on this PC")
        self.assertTrue(out["b"]["empty"])
        self.assertEqual(out["b"]["collecting"], "Collecting: 0 of 7 days")
        self.assertEqual(out["b"]["groups"], [])

    def test_got_it_the_range_and_a_rows_action(self):
        out = self.run_js(r"""
          let acked = false;
          E.summary = r => ({ ...SUMMARY, range: r, alert: acked ? null : SUMMARY.alert }); E.alert = () => acked ? null : SUMMARY.alert;
          E.ack = id => { acked = id === 'S1'; return acked; };
          await SH.health.card(); const before = $('#hChip').hidden;
          SH.health.open(hp); await tick(5);
          $('[data-hl-ack]', box).click(); await tick(5);
          const afterAck = { ack: view().ack, chip: $('#hChip').hidden, calls: calls.filter(c => c[1] === 'ack') };
          $('[data-hl-range="1y"]', box).click(); await tick(5);
          const range = { asked: calls.filter(c => c[1] === 'summary').map(c => c[2]), seg: $$('[data-hl-range]', box).map(b => b.className) };
          $('[data-hl-go]', box).click(); await tick(5);
          out({ before, afterAck, range, closed: !root.classList.contains('on'), went, sounds });
        """)
        self.assertFalse(out["before"])
        self.assertEqual(out["afterAck"]["ack"], [])
        self.assertTrue(out["afterAck"]["chip"])
        self.assertEqual(out["afterAck"]["calls"], [["health", "ack", "S1"]])
        self.assertEqual(out["range"]["asked"], ["30d", "1y"])
        self.assertEqual(out["range"]["seg"], ["", "on"])
        self.assertTrue(out["closed"])
        self.assertEqual(out["went"], [["storage", {"tab": "map"}]])
        self.assertIn("claim", out["sounds"])                # the module makes the sound, not the sheet closing

    def test_open_live_monitor_from_the_footer(self):
        out = self.run_js(r"""
          E.summary = SUMMARY; SH.health.open(hp); await tick(5);
          $$('[data-ms-act]', box)[0].click(); await tick(5);
          out({ went, closed: !root.classList.contains('on') });
        """)
        self.assertEqual(out["went"], [["monitor", {"tab": "health"}]])
        self.assertTrue(out["closed"])

    def test_settings_data_row_and_a_second_click_to_clear(self):
        out = self.run_js(r"""
          const [sec, row] = rows[0];
          const set = document.body.appendChild(new El('div')); set.innerHTML = row.html();
          E.status = { enabled: true, days: 12, bytes: 9000 }; E.clear = true; E.alert = null;
          row.mount(set); await tick(5);
          const b = $('[data-hl-clear]', set);
          const first = { label: b.textContent, toggle: [$('.toggle', set).dataset.key, $('.toggle', set).className] };
          b.click(); await tick(5);
          const once = { label: b.textContent, cleared: calls.filter(c => c[1] === 'clear').length };
          b.click(); await tick(5);
          out({ sec, first, once, cleared: calls.filter(c => c[1] === 'clear').length, toasts, sounds, label: b.textContent });
        """)
        self.assertEqual(out["sec"], "data")
        self.assertEqual(out["first"]["toggle"], ["healthHistory", "toggle on"])
        self.assertEqual(out["first"]["label"], "Clear")
        self.assertEqual(out["once"], {"label": "Click again to clear", "cleared": 0})
        self.assertEqual(out["cleared"], 1)
        self.assertEqual(out["toasts"], ["Health history cleared."])
        self.assertIn("delete", out["sounds"])
        self.assertEqual(out["label"], "Clear")

    def test_sample_mode_has_a_believable_history(self):
        out = self.run_js(r"""
          SH.engine = async () => undefined;                  /* outside the app */
          await SH.health.card();
          const chip = $('#hChip').textContent;
          SH.health.open(hp); await tick(5);
          const v = view(); $('[data-hl-ack]', box).click(); await tick(5);
          out({ chip, v, after: $('#hChip').hidden });
        """)
        v = out["v"]
        self.assertEqual(out["chip"], "D: filling up")
        self.assertRegex(v["sub"], r"^\d\d days recorded on this PC$")
        self.assertEqual(v["groups"], ["disks", "space", "temps", "boot", "stab"])
        self.assertGreaterEqual(len(v["sparks"]), 6)
        self.assertTrue(all(v["texts"]))
        self.assertTrue(out["after"])
        calm = self.run_js(r"""SH.engine = async () => undefined; await SH.health.card(); SH.health.open(hp); await tick(5);
          out({ chip: $('#hChip').hidden, go: view().go });""", search="?health=calm")
        self.assertEqual((calm["chip"], calm["go"]), (True, []))
        empty = self.run_js(r"""SH.engine = async () => undefined; SH.health.open(hp); await tick(5); out(view());""", search="?health=empty")
        self.assertTrue(empty["empty"])
        self.assertEqual(empty["collecting"], "Collecting: 3 of 7 days")

    def test_sparkline_scale_is_calm_and_inside_its_box(self):
        out = self.run_js(r"""
          const one = SH.health._spark({ pts: [[0, 4], [29, 5]], n: 30, a: '4%', b: '5%', unit: '%' }, '30d');
          const flat = SH.health._spark({ pts: [[0, 50], [29, 50]], n: 30, a: '', b: '', unit: '°C' }, '1y');
          out({ one, flat, none: SH.health._spark(null), single: SH.health._spark({ pts: [[0, 1]], n: 30 }) });
        """)
        ys = [float(y) for y in re.findall(r"[\d.]+,([\d.]+)", re.search(r'polyline class="hl-sl" points="([^"]+)"', out["one"]).group(1))]
        self.assertLess(abs(ys[0] - ys[1]), 6)               # one point of wear on a 10-point scale: a small step
        self.assertTrue(all(3 <= y <= 25 for y in ys))
        self.assertIn('viewBox="0 0 120 28"', out["one"])
        self.assertIn("in 1 year", out["flat"])
        self.assertEqual((out["none"], out["single"]), ("", ""))


class Wiring(unittest.TestCase):
    def test_home_card_opens_the_sheet(self):
        home = read("js", "home.js")
        self.assertIn('class="pan healthp" data-intro data-health role="button" tabindex="0"', home)
        self.assertNotIn('data-go="monitor" data-tab="health"', home)
        self.assertIn('<span class="chip h-chip" id="hChip" hidden></span>', home)
        self.assertIn("e.target.matches('.healthp[data-health]')", home)          # Enter / Space
        self.assertIn("if (SH.health) SH.health.open(hc)", home)
        self.assertIn("SH.health.card", home)

    def test_css_uses_tokens_only(self):
        css = read("css", "health.css")
        body = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
        self.assertIsNone(re.search(r"#[0-9a-fA-F]{3,8}\b|rgba?\(|hsla?\(", body))
        for tok in ("var(--accent2)", "var(--warn)", "var(--bad)"):
            self.assertIn(tok, body)
        self.assertIn(".healthp[role=button]:hover", body)   # the hover the sounds know (sounds.js ROWS)

    def test_the_sheet_never_loops(self):
        js = read("js", "health.js")
        for bad in ("requestAnimationFrame(loop", "setInterval(", "tickers.add", "<canvas"):
            self.assertNotIn(bad, js)


if __name__ == "__main__":
    unittest.main()
