"""3.1: lists that follow Windows, and Settings' Reset this section.

- devwatch: Windows' WM_DEVICECHANGE / WM_DISPLAYCHANGE reach a hidden window of our own; a burst of them is told once,
  after it settles, as SH.emit('devices', {what}) (the engine's driver list is dropped first).
- Device Tester: a microphone or camera in use that is unplugged stops its test and says so; the device list follows
  (WebView2's devicechange, the 'devices' event, a Refresh button); with no device left the list says so.
- The modules that read a device, drive or program list once now read it again: Home, Live Monitor (disks, network),
  Storage Checker's drive picker, Driver Updater, Program Remover, Benchmark's drives, Scheduled Tasks' drive pickers.
- Settings > Reset this section: only that section's preferences go back to their defaults, after a confirmation in
  the row, with Undo; nothing Reset settings keeps is ever in a section's list.
The UI pieces are taken from the real files and run in Node against the small DOM of test_ui_dialogs."""
import ctypes
import os
import re
import shutil
import threading
import time
import unittest
from unittest import mock

from stellarhub import devwatch
from tests import test_ui_dialogs as ui, windows_only
from tests.test_flows_remove_clean import js_object
from tests.test_ui_dialogs import js_function, js_line


def read(*p):
    return ui.read(*p)


class DevWatch(unittest.TestCase):
    def test_what_each_message_means(self):
        hdr = devwatch.DEV_BROADCAST_HDR(ctypes.sizeof(devwatch.DEV_BROADCAST_HDR), devwatch.DBT_DEVTYP_VOLUME, 0)
        vol = ctypes.addressof(hdr)
        self.assertEqual(devwatch.classify(devwatch.WM_DEVICECHANGE, devwatch.DBT_DEVICEARRIVAL, vol), ("devices", "volume"))
        self.assertEqual(devwatch.classify(devwatch.WM_DEVICECHANGE, devwatch.DBT_DEVICEREMOVECOMPLETE, vol), ("devices", "volume"))
        self.assertEqual(devwatch.classify(devwatch.WM_DEVICECHANGE, devwatch.DBT_DEVNODES_CHANGED, 0), ("devices",))
        self.assertEqual(devwatch.classify(devwatch.WM_DEVICECHANGE, devwatch.DBT_DEVICEARRIVAL, 0), ("devices",))
        self.assertEqual(devwatch.classify(devwatch.WM_DISPLAYCHANGE, 32, 0), ("display",))
        self.assertEqual(devwatch.classify(devwatch.WM_DEVICECHANGE, 0x0018, 0), ())  # DBT_CONFIGCHANGED: nothing to read
        self.assertEqual(devwatch.classify(0x0010, 0, 0), ())

    def test_a_burst_is_told_once(self):
        got, done = [], threading.Event()
        s = devwatch.Settler(lambda w: (got.append(w), done.set()), settle=0.2)
        for w in ("devices", "volume", "devices", "display"):
            s.add(w)
            time.sleep(0.05)
        self.assertTrue(done.wait(3))
        time.sleep(0.3)
        self.assertEqual(got, [["devices", "display", "volume"]])

    @windows_only  # (WM_DEVICECHANGE; macOS and Linux poll the mounts: tests/test_platform_start.py)
    def test_the_window_hears_windows(self):
        got, done = [], threading.Event()
        cls = f"StellarHubDeviceWatchTest{os.getpid()}"  # this test's own window, never another copy's
        with mock.patch.object(devwatch, "_started", []), mock.patch.object(devwatch, "SETTLE_S", 0.2),                 mock.patch.object(devwatch, "CLASS", cls):
            devwatch.start(lambda w: (got.append(w), done.set()))
            u32 = ctypes.windll.user32
            hwnd = 0
            for _ in range(50):
                hwnd = u32.FindWindowW(cls, None)
                if hwnd:
                    break
                time.sleep(0.05)
            self.assertTrue(hwnd)
            u32.PostMessageW(hwnd, devwatch.WM_DEVICECHANGE, devwatch.DBT_DEVNODES_CHANGED, 0)
            u32.PostMessageW(hwnd, devwatch.WM_DISPLAYCHANGE, 32, 0)
            self.assertTrue(done.wait(5))
        self.assertEqual(got[0], ["devices", "display"])

    def test_the_page_is_told_and_the_driver_list_dropped(self):
        from stellarhub.api import engine_api
        from stellarhub.engine import drivers
        sent = []

        class Api:
            def _js(self, code):
                sent.append(code)
        drivers._cache["at"] = 123.0
        engine_api.devices_changed(Api(), ["devices", "volume"])
        self.assertEqual(drivers._cache["at"], 0)
        self.assertEqual(sent, ["""window.SH && SH.emit && SH.emit('devices', {"what": ["devices", "volume"]})"""])


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class Tester(unittest.TestCase):
    run_js = ui.Dialogs.run_js

    def code(self):
        src = read("js", "modules", "tester.js")
        a = src.index("/* ---------- devices plugged in or out (3.1)")
        b = src.index("SH.on('devices'", a)
        return "\n".join(["const mic = { stream: null, gen: 0 }, cam = { stream: null, gen: 0 };", js_function(src, "stopMic"),
                          src[a:b]])

    def test_an_unplugged_microphone_stops_its_test_and_the_list_follows(self):
        out = self.run_js(r"""
          let devs = [{ kind: 'audioinput', deviceId: 'm1', label: 'USB Mic' }, { kind: 'audioinput', deviceId: 'm2', label: 'Array' }, { kind: 'videoinput', deviceId: 'c1', label: 'Cam' }];
          Object.defineProperty(globalThis, 'navigator', { configurable: true, value: { mediaDevices: { enumerateDevices: async () => devs.slice(), addEventListener: noop } } });
          const states = []; let camStopped = 0;
          const showMicState = (err, bad) => states.push(['mic', err && err.t, !!bad]); const camState = err => states.push(['cam', err && err.t]);
          const stopCam = () => { camStopped++; cam.stream = null; };
          const track = (id, kind) => ({ readyState: 'live', kind, getSettings: () => ({ deviceId: id }), stop() { this.readyState = 'ended'; } });
          const el = document.body.appendChild(new El('div')); el.innerHTML = '<select id="mcDev" disabled><option>x</option></select><select id="cmDev" disabled></select>';
          """ + self.code() + r"""
          mic.el = el; cam.el = el;
          const mt = track('m1', 'audio'); mic.stream = { getAudioTracks: () => [mt], getTracks: () => [mt] };
          await devsCheck('mic');
          const before = [$('#mcDev', el).disabled, $$('#mcDev option', el).map(o => o.getAttribute('value')), states.length];
          devs = devs.filter(d => d.deviceId !== 'm1');                 /* the USB microphone is unplugged */
          await devsCheck('mic');
          const after = [mic.stream, states.slice(), $$('#mcDev option', el).map(o => o.textContent), mt.readyState];
          devs = devs.filter(d => d.kind !== 'audioinput');              /* and the last one */
          await devsCheck('mic');
          const none = [$('#mcDev', el).disabled, $('#mcDev', el).textContent];
          /* a camera whose track ended (Windows took it away) */
          const ct = track('c1', 'video'); ct.readyState = 'ended'; cam.stream = { getVideoTracks: () => [ct] };
          await devsCheck('cam');
          out({ before, after, none, cam: [camStopped, states.slice(-1)[0]], sounds });
        """)
        self.assertEqual(out["before"], [False, ["m1", "m2"], 0])
        self.assertIsNone(out["after"][0])
        self.assertEqual(out["after"][1], [["mic", "The microphone was disconnected", True]])
        self.assertEqual(out["after"][2], ["Array"])
        self.assertEqual(out["after"][3], "ended")  # its track was stopped, not left running
        self.assertEqual(out["none"], [True, "No microphone connected"])
        self.assertEqual(out["cam"], [1, ["cam", "The camera was disconnected"]])
        self.assertEqual(out["sounds"], ["warning", "warning"])

    def test_wired_to_windows(self):
        src = read("js", "modules", "tester.js")
        self.assertIn("navigator.mediaDevices.addEventListener('devicechange', devsChanged)", src)
        self.assertIn("addEventListener('ended', () => { if (mic.stream === s0) devGone('mic'); })", src)
        self.assertIn("SH.on('devices'", src)
        self.assertEqual(len(re.findall(r'class="iconbtn mc-re" data-re="(mic|cam)"', src)), 2)
        self.assertIn("if (tab === 'screen' && scr.el) readDisplays(scr.el);", src)


class Modules(unittest.TestCase):
    """Each list that Windows can change is read again by itself where that is cheap."""
    def test_every_list_follows(self):
        want = {
            ("home.js",): "SH.on('devices', () => { if (state.view === 'home' && !document.hidden) refreshPC(true); else pcAt = 0; });",
            ("modules", "monitor.js"): "SH.on('devices', () => { delete cache.disks; delete cache.net;",
            ("modules", "storage.js"): "SH.on('devices', drivesChanged);",
            ("modules", "drivers.js"): "const offDev = SH.on('devices',",
            ("modules", "benchmark.js"): "SH.on('devices', () => { if (DK.reread) DK.reread(); });",
            ("modules", "remover.js"): "SH.on('window', d => { if (d && d.shown && SH.state.view === 'remover') recheck(); });",
            ("modules", "autopilot.js"): "loadDrives(); }  /* the drive pickers follow",
        }
        for path, line in want.items():
            self.assertIn(line, read("js", *path), path)
        self.assertIn("enter() { recheck(); },", read("js", "modules", "remover.js"))
        self.assertIn("drivesChanged(); },", read("js", "modules", "storage.js"))
        with open(os.path.join(ui.ROOT, "stellarhub", "api", "engine_api.py"), encoding="utf-8") as fh:
            self.assertIn("watch_devices(api)", fh.read())


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class StorageDrivePicker(unittest.TestCase):
    run_js = ui.Dialogs.run_js

    def test_a_drive_plugged_in_during_a_scan_shows_after_it(self):
        """The picker is left alone while a scan runs. The drives read then were compared with the last read, not with
        the picker on screen: after the scan nothing differed any more, so a USB drive plugged in (or pulled out)
        during a scan never showed until the module was opened again."""
        src = read("js", "modules", "storage.js")
        pieces = "\n".join([js_function(src, "paintActions"), js_function(src, "refreshDrives"),
                            js_line(src, "const drvSig = "), js_line(src, "let painted = "), js_function(src, "drivesChanged")])
        out = self.run_js(r"""
          const C = { root: 'C:', letter: 'C:', total: 500 }, E = { root: 'E:', letter: 'E:', total: 64 };
          let disks = [C]; const ST = { real: true, drives: null }, TM = { scanning: false };
          const SH = { engine: async () => disks.slice(), placeSeg: noop };
          const requestAnimationFrame = noop, $ = () => null;
          const actEl = {}; let paints = 0; const drivesHTML = () => { paints++; return ST.drives.map(d => d.letter).join(' '); };
          """ + pieces + r"""
          await drivesChanged(); const first = [paints, actEl.innerHTML];
          TM.scanning = true; disks = [C, E]; await drivesChanged();   /* plugged in during the scan */
          const during = [paints, actEl.innerHTML];
          TM.scanning = false; await drivesChanged();                  /* the scan ends */
          const after = [paints, actEl.innerHTML];
          await drivesChanged();                                       /* nothing new: not drawn again */
          out({ first, during, after, again: paints });
        """)
        self.assertEqual(out["first"], [1, "C:"])
        self.assertEqual(out["during"], [1, "C:"])
        self.assertEqual(out["after"], [2, "C: E:"])
        self.assertEqual(out["again"], 2)
        src = read("js", "modules", "storage.js")
        self.assertEqual(src.count("drivesChanged();  /* "), 2)   # the scan's end, done or failed, looks again


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class SectionReset(unittest.TestCase):
    run_js = ui.Dialogs.run_js

    def pieces(self):
        src = read("js", "shell.js")
        a = src.index("const SEC_KEYS = {")
        b = src.index("function secReset(", a)
        return "\n".join([js_line(src, "const RESET_KEEP = "), src[a:b], js_function(src, "secReset")])

    def test_only_preferences_and_never_what_reset_keeps(self):
        src = read("js", "shell.js")
        keys = re.findall(r"'(\w+)'", js_object(src, "const SEC_KEYS = {").split("{", 1)[1])
        keep = re.findall(r"'(\w+)'", js_line(src, "const RESET_KEEP = "))
        core = read("js", "core.js")
        defaults = js_object(core, "const DEFAULTS = {")
        self.assertFalse(set(keys) & set(keep))
        for k in keys:
            self.assertTrue(re.search(r"\b" + k + r":", defaults) or k == "gamepadNav", k)
        for sec in ("language", "profiles", "data"):
            self.assertNotIn(sec + ":", js_object(src, "const SEC_KEYS = {"))

    def test_general_keeps_the_weekly_report_off_where_it_came_off(self):
        """Someone who had turned off Scheduled Tasks' weekly notification got the weekly report off (core.js, the
        engine, Reset settings): resetting General turned it on."""
        out = self.run_js(r"""
          const state = { settings: {} }; const S = () => state.settings;
          SH.DEFAULTS = { weeklyReport: true, measurePing: true }; SH.on = noop; SH.settingsSections = {}; const SECTIONS = [];
          """ + self.pieces().split("function secReset(")[0] + r"""
          state.settings = { weeklyReport: false, autopilotNotify: { weekly: false } };
          const off = [secDefault('weeklyReport'), secChanged('general').includes('weeklyReport')];
          state.settings = { weeklyReport: false, autopilotNotify: { weekly: true } };
          const on = [secDefault('weeklyReport'), secChanged('general').includes('weeklyReport')];
          out({ off, on });
        """)
        self.assertEqual(out["off"], [False, False])
        self.assertEqual(out["on"], [True, True])

    def test_a_section_resets_after_asking_and_undoes(self):
        out = self.run_js(r"""
          const state = { setOpen: true, settings: { theme: 'dusk', accent: '#111111', accent2: '#9ED6FF', zoom: 'auto', density: 'compact', colorMode: 'system', corners: 'mid', panelAlpha: 1.75,
            sounds: false, soundVolume: .4, language: 'ru', profiles: { x: 1 } } };
          SH.DEFAULTS = { theme: 'deep', accent: '#FF7A66', accent2: '#9ED6FF', zoom: 'auto', density: 'comfortable', colorMode: 'system', corners: 'mid', panelAlpha: 1.75,
            sounds: true, soundVolume: .4, soundUi: true, soundAlerts: true, soundTasks: true, soundSystem: true, language: 'auto' };
          SH.settingsSections = {}; const S = () => state.settings;
          const SECTIONS = [['look', 'Appearance', ''], ['sound', 'Sound', '']];
          const sheet = document.body.appendChild(new El('div')); let secOn = 'look', shown = 0;
          Object.defineProperty(El.prototype, 'outerHTML', { set(h) { const p = this.parentElement, tmp = new El('div'); tmp.innerHTML = h;
            const i = p.children.indexOf(this); const n = tmp.children[0]; n.parentElement = p; p.children[i] = n; this.parentElement = null; } });
          const applied = [], toasts = [];
          const applySetting = (k, v) => { applied.push(k); state.settings[k] = v; };
          const applyAll = noop, showSection = id => { shown++; sheet.innerHTML = secResetHTML(id); };
          const toast = (m, o) => toasts.push([m, o]);
          let onSetting = noop; SH.on = (e, f) => { if (e === 'setting') onSetting = f; };
          """ + self.pieces() + r"""
          showSection('look');
          const off = $('[data-act="secreset"]', sheet).disabled;
          secReset('secreset');
          const ask = [$('.sr-ask', sheet).textContent, document.activeElement.getAttribute('data-act')];
          secReset('secresetno');                                    /* Cancel: nothing changed */
          const kept = [state.settings.theme, applied.length, !!$('[data-act="secreset"]', sheet)];
          secReset('secreset'); secReset('secresetgo');
          const after = [state.settings.theme, state.settings.accent, state.settings.density, state.settings.sounds, state.settings.language, applied.slice()];
          const nowOff = $('[data-act="secreset"]', sheet).disabled;
          state.settings.corners = 'sharp'; onSetting();             /* changed with the section open: the button wakes up */
          const woke = !$('[data-act="secreset"]', sheet).disabled; state.settings.corners = 'mid'; onSetting();
          const slept = $('[data-act="secreset"]', sheet).disabled;
          toasts[0][1].action.run();                                 /* Undo */
          out({ off, ask, kept, after, nowOff, woke, slept, toast: toasts[0][0], undone: [state.settings.theme, state.settings.accent, state.settings.density], sounds });
        """)
        self.assertFalse(out["off"])
        self.assertEqual(out["ask"], ["Reset Appearance?", "secresetno"])
        self.assertEqual(out["kept"], ["dusk", 0, True])
        self.assertEqual(out["after"], ["deep", "#FF7A66", "comfortable", False, "ru", ["theme", "accent", "density"]])
        self.assertTrue(out["nowOff"])
        self.assertTrue(out["woke"])
        self.assertTrue(out["slept"])
        self.assertEqual(out["toast"], "Appearance settings reset.")
        self.assertEqual(out["undone"], ["dusk", "#111111", "compact"])
        self.assertEqual(out["sounds"], ["refresh"])


if __name__ == "__main__":
    unittest.main()
