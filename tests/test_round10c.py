"""Round 10 (C, "watch and check"): Home, Live Monitor, Benchmark, Device Tester, Privacy & Security and Scheduled
Tasks, flow by flow. The interface pieces are taken from the real files and run in Node against the small stand-in
DOM of test_ui_dialogs; the engine pieces use stand-ins for everything that would touch the PC.

- Home > Coming up read fields routines never had (enabled, paused, summary): it listed routines that are off and
  always said "Scheduled task". It now lists the ones that are on, the next run first, with Scheduled Tasks' own
  "Next: ..." line; a Home with routines that are all off says so instead of "No routines yet".
- Home's "GB free on C:" shows "—" when the engine does not know it (it showed 0), like drivers and programs.
- The component sheet's "Time left" (battery) and "Uptime" (system) are in the interface language (they were
  "2 h 5 min" in English in every language), and the displays' live pictures run one capture loop per opening.
- Benchmark > History: a result the engine could not delete comes back with an error (it stayed invisible, with no
  word), and a second click while it fades out does not delete it twice.
- Device Tester: two device changes in a row keep only the newest microphone or camera stream; the first one used to
  be overwritten without being stopped and kept the device (and the camera light) on.
- Privacy & Security: an Undo that needs administrator mode opens the administrator prompt only (no error toast under
  it), and the plan's Undo stops at the first one instead of asking once per change.
- Live Monitor > Graphics: on a PC with no dedicated GPU the integrated graphics no longer read "This PC has no active
  integrated graphics", and a desktop's no longer "drive the laptop screen".
- Scheduled Tasks' "High temperature" trigger for the processor read WMI's ACPI class, which needs administrator
  mode and counts the 27.8 °C placeholder; it now reads what Live Monitor reads. Live Monitor > Health no longer says
  the processor's peak temperature is "admin mode only".
- Scheduled Tasks' "empty old quarantine": one session Windows will not let go of (a file in use) no longer fails the
  whole step and leaves the sessions after it untried; the others are removed and counted."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from tests import windows_only
from tests.test_ui_dialogs import DOM, js_function, read


def js_block(src, start):
    """From the line that starts with `start` to the end of its statement (the brace that closes what it opens)."""
    i = src.index(start)
    depth, seen = 0, False
    for k in range(i, len(src)):
        c = src[k]
        if c in "{(":
            depth += 1
            seen = True
        elif c in "})":
            depth -= 1
            if seen and depth == 0 and src[k + 1:k + 2] == ";":
                return src[i:k + 2]
    raise AssertionError(start)


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class Flows(unittest.TestCase):
    def run_js(self, code):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        src = os.path.join(d, "t.js")
        with open(src, "w", encoding="utf-8") as fh:
            fh.write(DOM + "(async () => {\n" + code + "\n})().catch(e => { console.log(String(e && e.stack || e)); process.exit(3); });")
        r = subprocess.run(["node", src], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return json.loads(r.stdout)

    def test_coming_up_lists_the_routines_that_are_on_soonest_first(self):
        ap, home = read("js", "modules", "autopilot.js"), read("js", "home.js")
        pieces = "\n".join([js_function(ap, "relDay"), js_function(ap, "occ"), js_function(ap, "nextText"),
                            js_block(ap, "SH.autopilotUpcoming = "), js_function(home, "renderNext")])
        out = self.run_js(r"""
          const tr = t, DAYN = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
          const pad = n => String(n).padStart(2, '0'), hm = d => pad(d.getHours()) + ':' + pad(d.getMinutes()), cap = s => s, fmtMD = d => d.toDateString(), fmtDate = s => s;
          const byK = { t: { daily: { sched: true }, weekdays: { sched: true }, idle: { sched: false } } };
          const sayOf = (s, x) => 'after ' + x.p.min + ' minutes idle';
          const state = { settings: {} };
          const box = document.body.appendChild(new El('div')); box.setAttribute('id', 'nxNext');
          const R = (id, name, on, triggers) => ({ id, name, on, triggers, conds: [], acts: [{ k: 'clean', p: {} }] });
          const soon = new Date(Date.now() + 2 * 3600e3), later = new Date(Date.now() + 5 * 3600e3);
          const hhmm = d => pad(d.getHours()) + ':' + pad(d.getMinutes());
          """ + pieces + r"""
          const texts = () => $$('.nx', box).map(b => [$('b', b).textContent, $('.nt span', b).textContent]);
          state.settings.autopilotRoutines = [
            R('a', 'Idle cleanup', true, [{ k: 'idle', p: { min: 15 } }]),
            R('b', 'Turned off', false, [{ k: 'daily', p: { time: hhmm(soon) } }]),
            R('c', 'Later today', true, [{ k: 'daily', p: { time: hhmm(later) } }]),
            R('d', 'Soon', true, [{ k: 'daily', p: { time: hhmm(soon) } }]),
          ];
          renderNext(); const on = texts();
          state.settings.autopilotRoutines = [R('b', 'Turned off', false, [{ k: 'daily', p: { time: '09:00' } }])];
          renderNext(); const allOff = box.textContent;
          state.settings.autopilotRoutines = [];
          renderNext(); const none = box.textContent;
          out({ on, allOff, none });
        """)
        names = [n for n, _ in out["on"]]
        self.assertEqual(names, ["Soon", "Later today", "Idle cleanup"])     # the switched-off one is not "coming up"
        self.assertTrue(out["on"][0][1].startswith("Next: "), out["on"])      # Scheduled Tasks' own line, never "Scheduled task"
        self.assertEqual(out["on"][2][1], "after 15 minutes idle")
        self.assertIn("None of your routines is on.", out["allOff"])
        self.assertIn("No routines yet.", out["none"])

    def test_disk_benchmark_never_offers_sample_drives_in_the_app(self):
        src = read("js", "modules", "benchmark.js")
        # (3.1: the reading became readDrives, called again on entering the tab and when a drive comes or goes)
        i = src.index("    const readDrives = async () => {\n      let L = null; if (REAL) { try { L = await SH.engine('benchmark', 'drives');")
        block = src[i:src.index("\n    };\n", i) + len("\n    };\n")] + "    const RUN = false; readDrives();"
        # 4.0.0: the system drive's fallback and a drive's label depend on the system (SH.caps; Windows here)
        helpers = "".join(src[src.index(k):src.index("\n", src.index(k)) + 1] for k in ("const sysDrive = ", "const driveLabel = "))
        block = "SH.caps = { os: 'windows' };\n" + helpers + block
        out = self.run_js(r"""
          globalThis.Event = class { constructor(t) { this.type = t; } };
          const run = async (REAL, answer) => {
            const el = document.body.appendChild(new El('div')); el.innerHTML = '<select data-drive></select>';
            const sel = $('[data-drive]', el); sel.dispatchEvent = noop; const DK = { size: 1024, drive: null };
            SH.engine = async () => { if (answer instanceof Error) throw answer; return answer; }; SH.fmtBytes = b => Math.round(b / 1e9) + ' GB';
            const console = { error: noop };
            """ + block + r"""
            await tick(5); return $$('option', sel).map(o => o.getAttribute('value') + '=' + o.textContent);
          };
          out({ failed: await run(true, new Error('no')), none: await run(true, null), real: await run(true, [{ letter: 'E:', label: 'Data', free: 2e9, total: 4e9 }]), sample: await run(false) });
        """)
        self.assertEqual(out["failed"], ["C:=C:"])           # the system drive, no made-up free space or "D: Games"
        self.assertEqual(out["none"], ["C:=C:"])
        self.assertEqual(out["real"], ["E:=E: Data, 2 GB free"])
        self.assertEqual(len(out["sample"]), 2)

    def test_component_sheet_uses_the_interface_language_for_durations(self):
        src = read("js", "component-sheet.js")
        self.assertIn("const upt = s => SH.fmtUptime(s);", src)
        self.assertNotIn("} h ${m} min`", src)

    def test_display_pictures_run_one_capture_loop(self):
        src = read("js", "component-sheet.js")
        out = self.run_js(r"""
          const sheet = document.body.appendChild(new El('div')); sheet.innerHTML = '<img data-thumb="0">';
          let open = 'display', thumbTimer = null, thumbGen = 0; const pend = []; let calls = 0;
          SH.call = () => { calls++; return new Promise(r => pend.push(r)); };
          const timers = [], setTimeout = (f, ms) => { timers.push(f); return timers.length; };   /* only refreshThumbs' own */
          """ + js_function(src, "refreshThumbs") + r"""
          refreshThumbs();                       // opened
          open = null; thumbGen++;               // closed while the capture is on its way
          open = 'display'; refreshThumbs();     // opened again
          pend[0]('data:a'); pend[1]('data:b'); await tick(5);
          const loops = timers.length;           // only the newest loop goes on
          timers.splice(0).forEach(f => f()); await tick(5);
          out({ loops, calls });
        """)
        self.assertEqual(out["loops"], 1)
        self.assertEqual(out["calls"], 3)

    def test_home_free_space_unknown_is_a_dash(self):
        home = read("js", "home.js")
        self.assertIn("${PC.facts.freeC == null ? dash : 0}</b><span>${SH.caps.os === 'windows' ? t('GB free on C:') : t('GB free')}", home)

    def history_click(self, delete_ok):
        src = read("js", "modules", "benchmark.js")
        handler = js_block(src, "$('[data-list]', el).addEventListener('click', async e => {")
        return self.run_js(r"""
          const REAL = false, toasts = []; SH.toast = (m, o) => toasts.push([m, (o || {}).kind || '']);
          const el = document.body.appendChild(new El('div'));
          el.innerHTML = '<div data-list><div class="bm-hrow"><button data-del="r1"></button></div></div>';
          const H = { runs: [{ id: 'r1', kind: 'cpu', at: 1 }] }; let asked = 0;
          const deleteRun = async id => { asked++; await tick(5); if (!""" + ("true" if delete_ok else "false") + r""") return false; H.runs = H.runs.filter(r => r.id !== id); return true; };
          const histChanged = noop;
          """ + handler + r"""
          const b = $('[data-del]', el); b.click(); b.click(); await tick(30);
          out({ asked, sounds, toasts, going: $('.bm-hrow', el).dataset.going || '' });
        """)

    def test_history_delete_runs_once_and_says_when_it_failed(self):
        ok = self.history_click(True)
        self.assertEqual((ok["asked"], ok["sounds"]), (1, ["delete"]))
        self.assertEqual(ok["toasts"], [["Result deleted.", ""]])
        bad = self.history_click(False)
        self.assertEqual(bad["toasts"], [["The result could not be deleted.", "error"]])
        self.assertEqual(bad["going"], "")      # the row is back and can be deleted again

    def test_only_the_newest_media_request_keeps_its_device(self):
        src = read("js", "modules", "tester.js")
        out = self.run_js(r"""
          const pending = [], stopped = [];
          Object.defineProperty(globalThis, "navigator", { value: { mediaDevices: { getUserMedia: () => new Promise((res, rej) => pending.push({ res, rej })) } }, configurable: true });
          const stream = n => ({ n, getTracks: () => [{ stop: () => stopped.push(n) }] });
          const active = () => true; let stops = 0; const stop = () => { stops++; };
          """ + js_block(src, "const takeStream = ") + r"""
          const o = { gen: 0 };
          const first = takeStream(o, {}, 'mic', stop), second = takeStream(o, {}, 'mic', stop);
          pending[0].res(stream('A')); pending[1].res(stream('B'));
          const a = await first, b = await second;
          const third = takeStream(o, {}, 'mic', stop), fourth = takeStream(o, {}, 'mic', stop);
          pending[2].rej(new Error('NotReadableError')); pending[3].res(stream('D'));
          const c = await third, d = await fourth;
          out({ a, b: b && b.n, c, d: d && d.n, stopped, stops });
        """)
        self.assertIsNone(out["a"])
        self.assertEqual(out["b"], "B")
        self.assertEqual(out["stopped"], ["A"])     # the overtaken stream is stopped, the newest one is kept
        self.assertIsNone(out["c"])                 # an older request's failure is not an error for the newer one
        self.assertEqual((out["d"], out["stops"]), ("D", 0))

    def test_an_undo_that_needs_administrator_mode_only_asks_for_it(self):
        src = read("js", "modules", "privacy.js")
        out = self.run_js(r"""
          const REAL = true, toasts = []; SH.toast = (m, o) => toasts.push(m);
          const eng = async () => { const e = new Error('Needs administrator mode'); e.needAdmin = true; throw e; };
          const setData = noop, load = noop;
          """ + js_function(src, "undo") + r"""
          const r = await undo({ backup: 'b1' }, 'tracking');
          out({ r, toasts });
        """)
        self.assertEqual(out, {"r": False, "toasts": []})
        self.assertIn("if (await undo(r, a) === false) break;", read("js", "modules", "privacy.js"))

    def test_integrated_graphics_note(self):
        src = read("js", "modules", "monitor.js")
        out = self.run_js(r"""
          const _t = t; let pc = { type: 'laptop' }; const PC = () => pc;
          """ + js_function(src, "iNote") + r"""
          const only = iNote('', { gpuState: 'integrated' }), none = iNote('', { gpuState: 'active' });
          const laptop = iNote('Intel UHD Graphics', {}); pc = { type: 'desktop' }; const desktop = iNote('AMD Radeon(TM) Graphics', {});
          out({ only, none, laptop, desktop });
        """)
        self.assertTrue(out["only"].startswith("The graphics built into the processor are the only ones"))
        self.assertEqual(out["none"], "This PC has no active integrated graphics.")
        self.assertIn("laptop screen", out["laptop"])
        self.assertNotIn("laptop", out["desktop"])

    def test_health_and_network_never_wait_forever(self):
        """An engine call that fails (eng() answers null) left their skeletons, and the loading sound with them, on
        for good (each tab is drawn once): now an error with Try again, which asks again."""
        src = read("js", "modules", "monitor.js")
        for tab, loader in (("health", "const fillH = () => load('health', 'health')"), ("network", "const fillNet = () => load('net', 'network')")):
            body = src[src.index(loader):]
            body = body[:body.index("\n  });\n") + 6]
            self.assertNotIn("if (!d) return;", body, tab)
            self.assertIn(f"errState('{tab}')", body)
            self.assertIn(f"RETRY.{tab} = () => {{ delete cache.", src)
        self.assertIn("const rt = e.target.closest('[data-retry]');", src)


@windows_only   # 4.0.0: Scheduled Tasks (engine/autopilot.py) is Windows' for now
class QuarantineStepTests(unittest.TestCase):
    class Job:
        def __init__(self):
            self.logs = []

        def log(self, line):
            self.logs.append(line)

        def check(self):
            pass

    def step(self, sessions, locked):
        from stellarhub.engine import autopilot as A
        deleted = []

        def call(mod, fn, *args):
            if fn == "quarantine_list":
                return [{"id": sid, "created": "2020-01-01T00:00:00"} for sid in sessions]
            if fn == "quarantine_delete":
                if args[0] in locked:
                    raise PermissionError(32, "The process cannot access the file because it is being used by another process")
                deleted.append(args[0])
                return True
        job = self.Job()
        with mock.patch.object(A, "_call", call):
            kind, msg, _gb, _upd = A._act(job, {"k": "quar", "p": {"age": 14}}, {})
        return kind, A._en(msg), deleted, job.logs

    def test_a_locked_session_leaves_the_others_to_be_removed(self):
        kind, msg, deleted, logs = self.step(["a", "b", "c"], {"a"})
        self.assertEqual(deleted, ["b", "c"])
        self.assertEqual((kind, msg), ("skip", "2 quarantine entries removed"))
        self.assertEqual(len(logs), 1)
        self.assertTrue(logs[0].startswith("failed: "), logs)

    def test_nothing_removed_is_a_failure(self):
        kind, msg, deleted, _logs = self.step(["a"], {"a"})
        self.assertEqual((kind, deleted), ("bad", []))
        self.assertTrue(msg.startswith("failed: "), msg)


@windows_only   # 4.0.0: Scheduled Tasks and the Windows sensors (engine/sensors.py)
class TemperatureTriggerTests(unittest.TestCase):
    """Scheduled Tasks' "High temperature" trigger reads the processor where Live Monitor does: the ACPI zone's
    performance counter in normal mode too (no WMI, no administrator rights), its 27.8 °C placeholder discarded, then a
    hardware monitor the user runs. Stand-ins only."""

    class Q:
        ok = True

        def __init__(self, kelvin10):
            self.k = kelvin10

        def collect(self):
            return True

        def array(self, key):
            return [("\\_TZ.TZ00", k) for k in self.k]

    def read(self, zones, monitor=(None, None)):
        from stellarhub.engine import autopilot as A, sensors, telemetry
        with mock.patch.dict(A._tz, {"tried": False, "pdh": None}), \
                mock.patch.object(telemetry, "_Pdh", lambda paths: self.Q(zones)), \
                mock.patch.object(sensors, "cpu_temp", lambda *a, **k: monitor), \
                mock.patch.object(A, "_admin", lambda: False):
            return A.cpu_temp()

    def test_the_acpi_zone_counts_in_normal_mode(self):
        self.assertEqual(self.read([3381.5]), 65.0)               # 338.15 K

    def test_the_placeholder_is_not_a_temperature(self):
        self.assertIsNone(self.read([3010.0]))                    # 27.85 °C: what many laptops always report
        self.assertEqual(self.read([3010.0], (71, "HWiNFO")), 71.0)


if __name__ == "__main__":
    unittest.main()
