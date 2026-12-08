"""The "Turn on CPU temperature" offer (js/cputemp.js, pendientes #21), run in Node with a small stand-in for the page.
What is offered for each engine state, never without a missing temperature or after "Don't show this again", the
install only after the confirmation's own button (issue #40: nothing installs by itself), and the results: done,
restart needed, failed, administrator mode asked for. Plus the places that host it (sheet, Live Monitor, Home)."""
import json
import os
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UI = os.path.join(ROOT, "stellarhub", "ui")

PRELUDE = r"""
globalThis.window = globalThis;
const noop = () => {};
globalThis.location = { search: START.search || '' };
const listeners = {};
const slots = [];
globalThis.document = { addEventListener: (ev, fn) => { (listeners[ev] ||= []).push(fn); }, activeElement: null };
globalThis.performance = { now: () => Date.now() + 5000 * (++globalThis.__n || (globalThis.__n = 1)) };
const log = [];
const bus = {};
const rows = {};
let sheet = null;
const JOB = { result: START.jobResult, started: 0 };
globalThis.SH = {
  inApp: !!START.inApp,   /* inside the app (core.js decides it) */
  has: () => true,        /* what this system has (4.0.0, core.js): Windows, everything */
  t: (s, v) => v ? s.replace(/\{(\w+)\}/g, (_, k) => v[k]) : s, esc: s => String(s), ic: n => `[${n}]`,
  $: () => null, $$: sel => sel === '[data-ct-slot]' ? slots : [],
  state: { admin: !!START.admin, settings: START.settings || {} },
  tele: { v: { cpuTemp: START.temp === undefined ? null : START.temp }, on: noop, simulated: !START.inApp },
  on: (ev, fn) => { (bus[ev] ||= []).push(fn); },
  settingsRows: { add: (sec, r) => { (rows[sec] ||= []).push(r); } },
  call: async (n, ...a) => { log.push(['call', n, ...a]); return START.inApp ? true : undefined; },
  engine: async (mod, fn) => { log.push(['engine', mod, fn]); return START.status; },
  job: (mod, fn, args, o) => { log.push(['job', mod, fn]); JOB.started++; const p = Promise.resolve(JOB.result); p.cancel = noop; return p; },
  requireAdmin: reason => { log.push(['requireAdmin', reason]); return false; },
  setSetting: (k, v) => { SH.state.settings[k] = v; log.push(['setSetting', k, v]); (bus.setting || []).forEach(f => f({ key: k, val: v })); },
  toast: (m, o) => log.push(['toast', m, o && o.kind]), sound: k => log.push(['sound', k]), fmt1: x => String(x),
  closeComponent: () => log.push(['closeComponent']),
  minisheet: { open(o) { sheet = { id: o.id, o, open: true, el: {}, body: '', close() { this.open = false; log.push(['sheetClosed']); },
      update(x) { if (typeof x === 'function') { const el = { innerHTML: '' }; x(el, this); this.body = el.innerHTML; } else Object.assign(this.o, x); return this; } };
    const el = { innerHTML: '' }; o.body && o.body(el, sheet); sheet.body = el.innerHTML; log.push(['sheet', o.title]); return sheet; },
    get current() { return sheet; } },
};
eval(require('fs').readFileSync(process.env.CT_JS, 'utf8'));
const out = x => { process.stdout.write(JSON.stringify(x)); process.exit(0); };
const tick = ms => new Promise(r => setTimeout(r, ms));
"""

STATUS = {"state": "not_installed", "elevated": True, "installed": False, "running": False, "winget": True, "page": "https://pawnio.eu/"}


def run(body, **start):
    d = tempfile.mkdtemp()
    try:
        src = os.path.join(d, "t.js")
        with open(src, "w", encoding="utf-8") as fh:
            fh.write(f"globalThis.START = {json.dumps(start)};\n" + PRELUDE + "(async () => {\n" + body
                     + "\n})().catch(e => { console.log(String(e && e.stack || e)); process.exit(3); });")
        env = dict(os.environ, CT_JS=os.path.join(UI, "js", "cputemp.js"))
        r = subprocess.run(["node", src], capture_output=True, text=True, encoding="utf-8", timeout=60, env=env)
        assert r.returncode == 0, r.stdout + r.stderr
        return json.loads(r.stdout)
    finally:
        import shutil
        shutil.rmtree(d, True)


class Decide(unittest.TestCase):
    def test_what_each_state_offers(self):
        r = run("""
const d = SH.cpuTemp.decide, s = (state, x = {}) => ({ state, elevated: true, winget: true, ...x });
out({
  install: d(s('not_installed'), { missing: true }),
  admin: d(s('not_installed', { elevated: false }), { missing: true }),
  site: d(s('not_installed', { winget: false }), { missing: true }),
  installed: d(s('need_admin', { elevated: false }), { missing: true }),
  restart: d(s('restart'), { missing: true }),
  unsupported: d(s('unsupported'), { missing: true }),
  reading: d(s('reading'), { missing: true }), ready: d(s('ready'), { missing: true }), error: d(s('error'), { missing: true }),
  unavailable: d(s('unavailable'), { missing: true }),
  hasTemp: d(s('not_installed'), { missing: false }), hidden: d(s('not_installed'), { missing: true, hidden: true }),
  noStatus: d(null, { missing: true }),
});""")
        self.assertEqual(r, {"install": "install", "admin": "admin", "site": "site", "installed": "installed", "restart": "restart",
                             "unsupported": "unsupported", "reading": None, "ready": None, "error": None, "unavailable": None,
                             "hasTemp": None, "hidden": None, "noStatus": None})

    def test_settings_rows(self):
        r = run("out({ general: rows.general.map(x => x.html()), about: rows.about.map(x => x.html()) });", settings={})
        self.assertIn('data-key="cpuTempOffer"', r["general"][0])
        self.assertIn('class="toggle on"', r["general"][0])  # on unless turned off
        self.assertIn("LibreHardwareMonitorLib (MPL-2.0)", r["about"][0])
        r = run("out(rows.general[0].html());", settings={"cpuTempOffer": False})
        self.assertNotIn('class="toggle on"', r)


class Offer(unittest.TestCase):
    def test_slot_shows_the_offer_and_hides_with_a_temperature(self):
        r = run("""
const slot = { dataset: {}, innerHTML: '', hidden: true, childElementCount: 0, contains: () => false }; slots.push(slot);
await SH.cpuTemp.refresh(true); SH.cpuTemp.paint(true);
const a = { on: slot.dataset.ctOn, html: slot.innerHTML, hidden: slot.hidden, offering: SH.cpuTemp.offering() };
SH.tele.v.cpuTemp = 55; SH.cpuTemp.paint(true);
out({ a, b: { on: slot.dataset.ctOn, html: slot.innerHTML, hidden: slot.hidden, offering: SH.cpuTemp.offering() } });""",
                inApp=True, status=STATUS)
        self.assertEqual(r["a"]["on"], "install")
        self.assertFalse(r["a"]["hidden"])
        self.assertTrue(r["a"]["offering"])
        for s in ('data-ct-act="install"', 'data-ct-act="site"', 'data-ct-act="hide"', "Turn on CPU temperature"):
            self.assertIn(s, r["a"]["html"])
        self.assertEqual(r["b"], {"on": "", "html": "", "hidden": True, "offering": False})

    def test_not_elevated_offers_administrator_mode_not_install(self):
        r = run("""
const slot = { dataset: {}, innerHTML: '', hidden: true, childElementCount: 0, contains: () => false }; slots.push(slot);
await SH.cpuTemp.refresh(true); SH.cpuTemp.paint(true);
listeners.click[0]({ target: { closest: s => s === '[data-ct-act]' ? { dataset: { ctAct: 'admin' } } : null }, preventDefault: noop, stopPropagation: noop });
out({ html: slot.innerHTML, log });""", inApp=True, status=dict(STATUS, elevated=False))
        self.assertIn('data-ct-act="admin"', r["html"])
        self.assertNotIn('data-ct-act="install"', r["html"])
        self.assertIn(["requireAdmin", "to install PawnIO and read the processor’s temperature."], r["log"])

    def test_dont_show_again(self):
        r = run("""
const slot = { dataset: {}, innerHTML: '', hidden: true, childElementCount: 0, contains: () => false }; slots.push(slot);
await SH.cpuTemp.refresh(true); SH.cpuTemp.paint(true);
listeners.click[0]({ target: { closest: s => s === '[data-ct-act]' ? { dataset: { ctAct: 'hide' } } : null }, preventDefault: noop, stopPropagation: noop });
out({ html: slot.innerHTML, hidden: slot.hidden, setting: SH.state.settings.cpuTempOffer, offering: SH.cpuTemp.offering(), log });""",
                inApp=True, status=STATUS)
        self.assertEqual(r["html"], "")
        self.assertTrue(r["hidden"])
        self.assertIs(r["setting"], False)
        self.assertFalse(r["offering"])
        self.assertTrue(any(x[0] == "toast" for x in r["log"]))

    def test_official_page(self):
        r = run("""
listeners.click[0]({ target: { closest: s => s === '[data-ct-act]' ? { dataset: { ctAct: 'site' } } : null }, preventDefault: noop, stopPropagation: noop });
await tick(5); out(log);""", inApp=True, status=STATUS)
        self.assertIn(["call", "open_url", "https://pawnio.eu/"], r)


class InstallFlow(unittest.TestCase):
    BODY = """
await SH.cpuTemp.refresh(true);
SH.cpuTemp.install();
const confirm = { title: sheet.o.title, body: sheet.body, acts: sheet.o.actions.map(a => a.label), started: JOB.started };
CANCEL_OR_GO
await tick(20);
out({ confirm, started: JOB.started, title: sheet.o.title, body: sheet.body, open: sheet.open, log });"""

    def flow(self, go=True, **start):
        start.setdefault("inApp", True)
        start.setdefault("admin", True)
        start.setdefault("status", STATUS)
        act = "await sheet.o.actions[1].run(sheet);" if go else "sheet.close();"
        return run(self.BODY.replace("CANCEL_OR_GO", act), **start)

    def test_nothing_installs_without_the_confirmation_button(self):
        r = self.flow(go=False, jobResult={"ok": True})
        self.assertEqual(r["confirm"]["started"], 0)
        self.assertEqual(r["started"], 0)
        self.assertEqual(r["confirm"]["title"], "Install PawnIO?")
        for s in ("kernel driver made by namazso", "closed-source", "namazso.PawnIO", "administrator rights", "restart the PC"):
            self.assertIn(s, r["confirm"]["body"])
        self.assertEqual(r["confirm"]["acts"], ["Cancel", "Install PawnIO"])
        self.assertIn(["closeComponent"], r["log"])  # the CPU sheet underneath is closed first

    def test_success(self):
        r = self.flow(jobResult={"ok": True, "st": "done", "reboot": False, "status": dict(STATUS, state="ready", installed=True, running=True)})
        self.assertEqual(r["started"], 1)
        self.assertIn(["job", "lhm", "install"], r["log"])
        self.assertEqual(r["title"], "PawnIO is installed")
        self.assertIn("shows up in a few seconds", r["body"])
        self.assertIn(["sound", "success"], r["log"])

    def test_restart_needed(self):
        r = self.flow(jobResult={"ok": True, "st": "done", "reboot": True})
        self.assertEqual(r["title"], "PawnIO is installed")
        self.assertIn("Restart the PC to finish", r["body"])
        self.assertIn(["sound", "warning"], r["log"])

    def test_failure(self):
        r = self.flow(jobResult={"ok": False, "st": "fail", "msg": "The installer failed.", "info": {"text": "The installer failed. Try again."}})
        self.assertEqual(r["title"], "PawnIO wasn’t installed")
        self.assertIn("The installer failed. Try again.", r["body"])
        self.assertIn(["sound", "error"], r["log"])

    def test_engine_asks_for_administrator_mode(self):
        r = self.flow(jobResult={"ok": False, "needAdmin": True})
        self.assertIn(["requireAdmin", "to install PawnIO and read the processor’s temperature."], r["log"])

    def test_normal_mode_asks_before_running_winget(self):
        r = self.flow(admin=False, status=dict(STATUS, elevated=False), jobResult={"ok": True})
        self.assertEqual(r["started"], 0)
        self.assertIn(["requireAdmin", "to install PawnIO and read the processor’s temperature."], r["log"])


class Hosts(unittest.TestCase):
    def read(self, *p):
        with open(os.path.join(UI, *p), encoding="utf-8") as fh:
            return fh.read()

    def test_where_it_shows(self):
        self.assertIn("data-ct-slot", self.read("js", "component-sheet.js"))
        self.assertIn("SH.cpuTemp.paint(true)", self.read("js", "component-sheet.js"))
        mon = self.read("js", "modules", "monitor.js")
        self.assertIn('class="ct-mon" data-ct-slot', mon)
        self.assertIn("SH.cpuTemp.offering()", self.read("js", "home", "bento.js"))
        html = self.read("index.html")
        ct = html.index('<script src="js/cputemp.js">')
        self.assertLess(html.index('<script src="js/minisheet.js">'), ct)
        self.assertLess(html.index('<script src="js/component-sheet.js">'), ct)
        self.assertIn('css/cputemp.css', html)
        self.assertIn("extRows('about')", self.read("js", "shell.js"))


if __name__ == "__main__":
    unittest.main()
