"""The warm start (3.1): nothing slow runs on the loading screen. In 3.0.0 the page's thread made a WebGL context at 'boot'
to learn which graphics chip draws the window (0.3-0.8 s while the GPU side started), and the engine began measuring the
PC sheet again through WMI at the first pc_info (Python's lock held up to 0.3 s at a time, about 1 s in all). The probe
now runs in an idle moment once the window is up, with the last answer saved for the start; the measurement waits until
the start is over. telemetry.js runs in Node with a small stand-in for the page (timers run by hand)."""
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest import mock

from tests import windows_only

os.environ["STELLARHUB_NO_DIALOGS"] = "1"
os.environ["STELLARHUB_NO_SPLASH"] = "1"

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TELE = os.path.join(ROOT, "stellarhub", "ui", "js", "telemetry.js")

# window, document (a canvas whose WebGL names RENDERER), localStorage, SH with on/emit, and timers that run only when
# the test says (flush)
PRELUDE = r"""
const store = Object.assign({}, START.store || {}), handlers = {}, timers = [], emitted = [];
let made = 0;
globalThis.window = globalThis;
globalThis.localStorage = { getItem: k => (k in store ? store[k] : null), setItem: (k, v) => { store[k] = String(v); } };
globalThis.setTimeout = (fn, ms) => { timers.push(fn); return timers.length; };
globalThis.setInterval = () => 0; globalThis.clearInterval = () => {};
globalThis.requestIdleCallback = fn => { timers.push(fn); return timers.length; };
const flush = () => { for (let i = 0; i < 20 && timers.length; i++) timers.splice(0).forEach(f => f()); };
const RENDERER = { name: START.renderer };
globalThis.document = {
  documentElement: { dataset: {} },
  createElement: () => ({ getContext: () => { made++; return {
    getExtension: n => n === 'WEBGL_debug_renderer_info' ? { UNMASKED_RENDERER_WEBGL: 1 } : n === 'WEBGL_lose_context' ? { loseContext() {} } : null,
    getParameter: () => RENDERER.name }; } }),
};
globalThis.SH = {
  state: { settings: { lightMode: 'auto', teleRate: 1000 }, profileLite: false, lite: false },
  PC: START.pc || {},
  on: (ev, fn) => { (handlers[ev] = handlers[ev] || []).push(fn); },
  emit: (ev, d) => { emitted.push([ev, d && d.lite]); (handlers[ev] || []).forEach(f => f(d)); },
  call: () => Promise.resolve(true),
  apiReady: Promise.resolve(null),
};
const out = x => console.log(JSON.stringify(x));
"""


def run(body, **start):
    d = tempfile.mkdtemp()
    try:
        src = os.path.join(d, "t.js")
        with open(src, "w", encoding="utf-8") as fh:
            fh.write(f"globalThis.START = {json.dumps(start)};\n" + PRELUDE
                     + f"require({json.dumps(TELE)});\n" + body)
        r = subprocess.run(["node", src], capture_output=True, text=True, encoding="utf-8", timeout=60)
        assert r.returncode == 0, r.stdout + r.stderr
        return json.loads(r.stdout.strip().splitlines()[-1])
    finally:
        shutil.rmtree(d, True)


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class RendererProbe(unittest.TestCase):
    def test_boot_makes_no_webgl_context_and_the_probe_comes_after(self):
        got = run("SH.emit('boot'); const atBoot = [made, SH.state.lite]; flush();"
                  "out({ atBoot, after: [made, SH.state.lite], saved: store['sh.renderIgpu'] });",
                  renderer="ANGLE (Intel, Intel(R) UHD Graphics 630 Direct3D11 vs_5_0 ps_5_0, D3D11)")
        self.assertEqual(got["atBoot"], [0, False])      # nothing saved yet: the PC's parts decide (none here: not light)
        self.assertEqual(got["after"], [1, True])        # the idle probe: the page draws on the integrated chip
        self.assertEqual(got["saved"], "1")

    def test_the_next_start_uses_the_saved_answer_at_once(self):
        got = run("SH.emit('boot'); const atBoot = [made, SH.state.lite]; flush(); out({ atBoot, after: [made, SH.state.lite] });",
                  store={"sh.renderIgpu": "1"},
                  renderer="ANGLE (Intel, Intel(R) UHD Graphics 630 Direct3D11 vs_5_0 ps_5_0, D3D11)")
        self.assertEqual(got["atBoot"], [0, True])
        self.assertEqual(got["after"], [1, True])

    def test_a_changed_answer_is_applied_after_the_probe(self):
        # saved "integrated" but the window now draws on the dedicated card (docked, another graphics setting)
        got = run("SH.emit('boot'); const atBoot = SH.state.lite; flush();"
                  "out({ atBoot, after: SH.state.lite, saved: store['sh.renderIgpu'], power: emitted.filter(e => e[0] === 'power') });",
                  store={"sh.renderIgpu": "1"}, renderer="ANGLE (NVIDIA, NVIDIA GeForce RTX 4060 Laptop GPU Direct3D11 vs_5_0 ps_5_0, D3D11)")
        self.assertTrue(got["atBoot"])
        self.assertFalse(got["after"])
        self.assertEqual(got["saved"], "0")
        self.assertEqual(got["power"], [["power", True], ["power", False]])

    def test_a_browser_that_will_not_say_falls_back_to_the_parts(self):
        pc = {"components": [{"id": "gpu", "title": "Intel(R) UHD Graphics"}]}
        got = run("SH.emit('boot'); flush(); out({ lite: SH.state.lite, saved: store['sh.renderIgpu'] });", renderer="", pc=pc)
        self.assertEqual(got, {"lite": True, "saved": "?"})
        got = run("SH.emit('boot'); flush(); out({ lite: SH.state.lite });", store={"sh.renderIgpu": "?"}, renderer="",
                  pc={"components": [{"id": "gpu", "title": "NVIDIA GeForce RTX 4070"}]})
        self.assertEqual(got, {"lite": False})

    def test_other_windows_never_probe(self):
        # the widget and the tray panel load telemetry.js too, without 'boot': they read the main window's answer
        got = run("SH.emit('setting', { key: 'lightMode' }); flush(); out({ made, lite: SH.state.lite });",
                  store={"sh.renderIgpu": "1"}, renderer="whatever")
        self.assertEqual(got, {"made": 0, "lite": True})


@windows_only   # 4.0.0: engine/system.py reads Windows (WMI, registry) until WP-B ports it
class PcSheetRefresh(unittest.TestCase):
    def saved(self, ts):
        from stellarhub.engine import system
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        cache = os.path.join(d, "pcinfo.json")
        with open(cache, "w", encoding="utf-8") as fh:
            json.dump({"v": system.CACHE_VERSION, "ts": ts, "model": "Test PC", "components": [], "facts": {}}, fh)
        with mock.patch.object(system, "_CACHE", cache), mock.patch.object(system, "_mem", None), \
                mock.patch.object(system, "_refresh_async") as ra, mock.patch.object(system.fakepc, "active", return_value=False):
            t0 = time.monotonic()
            info = system.pc_info()
            self.assertLess(time.monotonic() - t0, 0.5)
        self.assertEqual(info["model"], "Test PC")
        return ra

    def test_the_saved_sheet_comes_at_once_and_is_measured_again_after_the_start(self):
        from stellarhub.engine import system
        self.saved(time.time() - system.STALE_AFTER - 60).assert_called_once_with(system.START_REFRESH_DELAY)
        self.assertGreaterEqual(system.START_REFRESH_DELAY, 10)

    def test_a_sheet_measured_minutes_ago_in_this_windows_session_is_not_measured_again(self):
        # round 4: a start right after another (an update, a restart) no longer pays the first measurement again
        # (~6 s, ~2.7 s of CPU on a 2-core laptop); the running app keeps the same STALE_AFTER rule
        self.saved(time.time() - 60).assert_not_called()

    def test_after_windows_restarted_or_with_an_odd_time_it_is_measured_again(self):
        from stellarhub.engine import system
        now = 1_000_000.0
        self.assertTrue(system._measured_this_session(now - 60, now=now, boot=now - 3600))
        self.assertFalse(system._measured_this_session(now - 60, now=now, boot=now - 30))       # Windows started since
        self.assertFalse(system._measured_this_session(now - system.STALE_AFTER - 1, now=now, boot=0))  # too old
        self.assertFalse(system._measured_this_session(now + 60, now=now, boot=0))              # in the future: clock moved
        for odd in (None, "x", True):
            self.assertFalse(system._measured_this_session(odd, now=now, boot=0))

    def test_the_delayed_refresh_waits_then_measures_once(self):
        from stellarhub.engine import system
        with mock.patch.object(system, "pc_info_fresh") as fresh, mock.patch.object(system.time, "sleep") as sleep:
            system._refreshing.set()
            system._refresh_bg(20.0)
        sleep.assert_called_once_with(20.0)
        fresh.assert_called_once()
        self.assertFalse(system._refreshing.is_set())


if __name__ == "__main__":
    unittest.main()
