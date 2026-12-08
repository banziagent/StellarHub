"""3.0.0 ORION scaffold (WP0): what the four feature packages (Light mode, Health over time, Profiles, Weekly report)
build on, so each adds its part in its own place and StellarHub works as in 2.x while a part is missing.

- Settings: the new keys, their defaults and checks on both sides (core.js DEFAULTS/ENUM/SHAPE and settings.py), the
  weekly report migration, profiles kept on Reset; the profile state (Calm StellarHub, Quiet's Lighter effects).
- The places reserved for the packages: Settings sections and rows, translation areas, CSS and JS files, markers.
- The engine stubs and their hooks (Scheduled Tasks' tick, quit, session end, telemetry samples)."""
import glob
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

os.environ["STELLARHUB_NO_DIALOGS"] = "1"
os.environ["STELLARHUB_NO_SPLASH"] = "1"

from stellarhub import settings  # noqa: E402
from tests import windows_only  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UI = os.path.join(ROOT, "stellarhub", "ui")
LANGS = ["es", "pt", "it", "fr", "zh", "ja", "ru", "uk"]


def read(*p):
    with open(os.path.join(UI, *p), encoding="utf-8") as fh:
        return fh.read()


def js_list(src, name):
    return re.findall(r"'([^']*)'", re.search(r"const " + name + r" = \[(.*?)\];", src, re.S).group(1))


# core.js in Node with a page stand-in; the engine's answers are SAVED (settings_get) and ANSWERS (engine calls)
PRELUDE = r"""
const calls = [];
globalThis.window = globalThis;
const noop = () => {};
const el = () => ({ dataset: {}, style: { setProperty: noop }, animate: () => ({ finished: Promise.resolve(), cancel: noop }), classList: { add: noop, remove: noop, toggle: noop } });
globalThis.document = { documentElement: el(), hidden: false, addEventListener: noop, querySelector: () => null, querySelectorAll: () => [] };
globalThis.matchMedia = () => ({ matches: false });
globalThis.addEventListener = noop;
globalThis.requestAnimationFrame = noop;
globalThis.setInterval = () => 0;
globalThis.MutationObserver = class { observe() {} };
globalThis.chrome = { webview: {} };
globalThis.localStorage = { getItem: () => null, setItem: noop, removeItem: noop };
const api = { settings_get: () => globalThis.SAVED, settings_set: c => { calls.push(['settings_set', c]); return true; },
  engine: (m, f) => ({ ok: true, data: (globalThis.ANSWERS || {})[m + '.' + f] }) };
globalThis.pywebview = { api };
globalThis.SH = { t: (s, v) => v ? s.replace(/\{(\w+)\}/g, (m, k) => k in v ? v[k] : m) : s,
  i18n: globalThis.LANG ? { lang: LANG[0], locale: LANG[1], pref: LANG[0], resolve: x => x, remember: noop } : undefined };
eval(require('fs').readFileSync(process.env.CORE_JS, 'utf8'));
const out = x => { process.stdout.write(JSON.stringify(x)); process.exit(0); };
"""


def run_core(body, saved=None, answers=None, lang=None):
    d = tempfile.mkdtemp()
    try:
        src = os.path.join(d, "t.js")
        with open(src, "w", encoding="utf-8") as fh:
            fh.write(f"globalThis.SAVED = {json.dumps(saved or {})}; globalThis.ANSWERS = {json.dumps(answers or {})}; globalThis.LANG = {json.dumps(lang)};\n"
                     + PRELUDE + "(async () => {\n" + body + "\n})().catch(e => { console.log(String(e && e.stack || e)); process.exit(3); });")
        env = dict(os.environ, CORE_JS=os.path.join(UI, "js", "core.js"))
        r = subprocess.run(["node", src], capture_output=True, text=True, encoding="utf-8", timeout=60, env=env)
        assert r.returncode == 0, r.stdout + r.stderr
        return json.loads(r.stdout)
    finally:
        shutil.rmtree(d, True)


class EngineSettings(unittest.TestCase):
    def test_color_mode(self):
        self.assertEqual(settings.color_mode({}), "system")
        for v in ("system", "light", "dark"):
            self.assertEqual(settings.color_mode({"colorMode": v}), v)
        for bad in ("auto", "always", 1, None, ["light"]):       # lightMode's values are not colorMode's
            self.assertEqual(settings.color_mode({"colorMode": bad}), "system")
        self.assertEqual(settings.color_mode(None), "system")

    def test_health_history_and_weekly_report(self):
        self.assertTrue(settings.health_history_on({}))
        self.assertFalse(settings.health_history_on({"healthHistory": False}))
        self.assertTrue(settings.health_history_on({"healthHistory": "no"}))   # only an explicit off turns it off
        self.assertTrue(settings.weekly_report_on({}))
        self.assertFalse(settings.weekly_report_on({"weeklyReport": False}))
        # Scheduled Tasks' weekly notification turned off before: the report starts off, until a choice is saved
        self.assertFalse(settings.weekly_report_on({"autopilotNotify": {"weekly": False}}))
        self.assertTrue(settings.weekly_report_on({"autopilotNotify": {"weekly": False}, "weeklyReport": True}))
        self.assertTrue(settings.weekly_report_on({"autopilotNotify": "x", "weeklyReport": "x"}))
        self.assertEqual(settings.weekly_day({}), 6)
        self.assertEqual(settings.weekly_day({"autopilotNotify": {"weeklyDay": 2}}), 2)
        for bad in (7, -1, "x", True, None):
            self.assertEqual(settings.weekly_day({"autopilotNotify": {"weeklyDay": bad}}), 6)

    def test_profiles_config(self):
        d = settings.profiles_config({})
        self.assertEqual(set(d), {"gaming", "quiet"})
        self.assertEqual((d["gaming"]["power"], d["gaming"]["mute"], d["gaming"]["calm"], d["gaming"]["reopen"]), ("best", True, True, True))
        self.assertEqual((d["quiet"]["power"], d["quiet"]["mute"], d["quiet"]["lite"], d["quiet"]["calm"]), ("efficiency", False, True, False))
        apps = [{"exe": "Discord.exe", "name": "Discord"}, {"exe": "discord.EXE"}, {"exe": "..\\evil.exe"}, {"exe": "C:/x.exe"},
                {"exe": "notes.txt"}, {"exe": 5}, "Steam.exe", {"exe": "Steam.exe", "name": 3}]
        p = settings.profiles_config({"profiles": {"gaming": {"apps": apps, "calm": "no", "power": "efficiency", "mute": False},
                                                   "quiet": {"power": "keep"}, "other": {}}})
        self.assertEqual(p["gaming"]["apps"], [{"exe": "Discord.exe", "name": "Discord"}, {"exe": "Steam.exe", "name": "Steam"}])
        self.assertEqual((p["gaming"]["calm"], p["gaming"]["power"], p["gaming"]["mute"]), (True, "best", False))  # wrong ones keep the default
        self.assertEqual(p["quiet"]["power"], "keep")
        many = [{"exe": f"app{i}.exe"} for i in range(80)]
        self.assertEqual(len(settings.profiles_config({"profiles": {"quiet": {"apps": many}}})["quiet"]["apps"]), settings.PROFILE_APPS_MAX)
        self.assertEqual(settings.profiles_config({"profiles": []})["gaming"]["apps"], [])

    def test_reset_keeps_the_profiles_on_both_sides(self):
        self.assertIn("profiles", settings.KEEP_ON_RESET)
        self.assertEqual(set(js_list(read("js", "shell.js"), "RESET_KEEP")), set(settings.KEEP_ON_RESET))

    def test_the_widget_and_tray_panel_follow_a_mode_change(self):
        from stellarhub.api.settings_api import SettingsApi
        self.assertIn("colorMode", SettingsApi.LOOK_KEYS)
        self.assertNotIn("lightMode", SettingsApi.LOOK_KEYS)


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class InterfaceSettings(unittest.TestCase):
    def test_defaults_and_checks(self):
        out = run_core(r"""
          const D = SH.DEFAULTS, s = SH.sanitizeSettings({ colorMode: 'auto', healthHistory: 'yes', weeklyReport: 0, profiles: [] });
          const ok = SH.sanitizeSettings({ colorMode: 'light', healthHistory: false, weeklyReport: false, profiles: { gaming: { calm: false } } });
          out({ d: [D.colorMode, D.healthHistory, D.weeklyReport, D.lightMode], s, ok, st: [SH.state.fxPaused, SH.state.profileLite, SH.state.profile] });
        """)
        self.assertEqual(out["d"], ["system", True, True, "auto"])     # lightMode keeps its meaning (Lighter effects)
        self.assertEqual(out["s"], {})
        self.assertEqual(out["ok"], {"colorMode": "light", "healthHistory": False, "weeklyReport": False, "profiles": {"gaming": {"calm": False}}})
        self.assertEqual(out["st"], [False, False, "normal"])

    def test_the_weekly_report_starts_off_for_who_had_the_weekly_notification_off(self):
        off = run_core("await SH.loadSettings(); out(SH.state.settings.weeklyReport);", saved={"autopilotNotify": {"weekly": False}, "soundVolume": .4, "registryCleaner": False})
        chosen = run_core("await SH.loadSettings(); out(SH.state.settings.weeklyReport);", saved={"autopilotNotify": {"weekly": False}, "weeklyReport": True, "soundVolume": .4, "registryCleaner": False})
        fresh = run_core("await SH.loadSettings(); out([SH.state.settings.weeklyReport, SH.state.settings.colorMode]);", saved={"soundVolume": .4, "registryCleaner": False})
        self.assertFalse(off)
        self.assertTrue(chosen)
        self.assertEqual(fresh, [True, "system"])

    def test_calm_and_quiet_follow_the_profile_event(self):
        out = run_core(r"""
          SH.state.settings.intensity = 'max';
          const seen = [];
          SH.on('profile', () => seen.push([SH.state.profile, SH.effInt(), SH.state.profileLite]));  /* a later listener sees the new state */
          SH.emit('profile', { active: 'gaming', calm: true, lite: false });
          SH.emit('profile', { active: 'quiet', calm: false, lite: true });
          SH.emit('profile', { active: 'normal', calm: true, lite: true });   /* back to Normal: nothing is held */
          SH.emit('profile', { active: 'party' });
          SH.emit('profile', null);
          out(seen);
        """)
        self.assertEqual(out, [["gaming", "min", False], ["quiet", "max", True], ["normal", "max", False], ["normal", "max", False],
                               ["normal", "max", False]])   # an unknown profile is Normal; a broken event changes nothing

    def test_lighter_effects_while_the_quiet_profile_is_on(self):
        tele = read("js", "telemetry.js")
        self.assertIn("const lite = !!SH.state.profileLite || mode === 'always'", tele)
        self.assertIn("SH.on('profile', apply);", tele)
        self.assertIn("SH.on('profile', () => applyLook());", read("js", "shell.js"))

    def test_color_mode_contract(self):
        core = read("js", "core.js")
        block = re.search(r"/\* ---------- color mode \(WP1\) ----------(.*?)/\* ---------- end of color mode \(WP1\) ---------- \*/", core, re.S)
        self.assertIsNotNone(block)
        for fn in ("function resolveMode()", "function applyMode(", "function tone("):
            self.assertIn(fn, block.group(1))
        self.assertRegex(core, r"\n  resolveMode, applyMode, tone,\n")
        out = run_core("out([SH.resolveMode(), SH.tone('#FF7A66', 'light'), SH.tone('#FF7A66', 'dark'), typeof SH.applyMode()]);")
        self.assertEqual(out, ["dark", "#BE3F2F", "#FF7A66", "string"])   # WP1 landed: tests/test_color_mode.py has the rest
        from stellarhub.api import Api
        self.assertTrue(Api().set_color_mode(True))                # no window yet: nothing to paint, still fine


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class Percent(unittest.TestCase):
    """A percentage built in code is spaced like the translated text around it (round 10: "80%" next to "Allumé à 80 %")."""

    def test_spacing_follows_the_language(self):
        body = "out([SH.fmtPct(80), SH.fmtPct(7.25, 'auto'), SH.fmtPct(12.5, 'auto'), SH.fmtPct(33.333, 1), SH.fmtPct(NaN), SH.activity.pct({ pct: .384 })]);"
        got = {l: run_core(body, lang=[l, loc]) for l, loc in (("en", "en-US"), ("es", "es-ES"), ("fr", "fr-FR"), ("ru", "ru-RU"),
                                                                 ("zh", "zh-CN"), ("ja", "ja-JP"), ("pt", "pt-BR"), ("it", "it-IT"),
                                                                 ("uk", "uk-UA"))}
        self.assertEqual(got["en"], ["80%", "7.3%", "13%", "33.3%", "—", "38%"])
        self.assertEqual(got["es"], ["80 %", "7,3 %", "13 %", "33,3 %", "—", "38 %"])
        self.assertEqual(got["fr"][0], "80 %")        # French: the narrow no-break space, as Live Monitor always had
        self.assertEqual(got["ru"][:2], ["80 %", "7,3 %"])
        for l in ("zh", "ja", "pt", "it"):
            self.assertEqual(got[l][0], "80%", l)
        self.assertEqual(got["uk"][:2], ["80%", "7,3%"])      # Ukrainian: a decimal comma, no space before % (as CLDR writes it)

    def test_used_where_values_are_built(self):
        for f, s in (("component-sheet.js", "SH.fmtPct(v().ram / (v().ramTotal || 1) * 100)"), ("component-sheet.js", "f('batteryHealth', undefined, PCT)"),
                     ("shell.js", "starBright: v => SH.fmtPct(v * 100)"), ("shell.js", "<b>${SH.fmtPct(v / tot * 100, 1)}</b>"),
                     ("home/bento.js", "x => SH.fmtPct(x)"), ("modules/monitor.js", "const pct = v => SH.fmtPct(v, 'auto');"),
                     ("modules/benchmark.js", "SH.rollNumber(sc, SH.fmtPct(p * 100),"), ("modules/optimizer.js", "SH.fmtPct(Math.floor((i.pct || 0) * 100))"),
                     ("modules/storage.js", "fmt1(v * 100)) + SH.PCT_SP + '%';")):
            self.assertIn(s, read("js", *f.split("/")), f)
        self.assertNotIn("PCT_SP = {", read("js", "modules", "monitor.js"))   # one rule, in core.js

    def test_the_system_tile_never_cuts_the_uptime(self):
        """Home (Mosaic) at 1280 x 672 cut "Allumé depuis 3 h…" in French, Spanish and Japanese: the time now goes to a
        second line (measured in Edge: it fits the tile at 1050 x 610 to 1920 x 1000)."""
        css = read("css", "home", "bento.css")
        self.assertIn(".hv-bento .a-sys .lbar>span{white-space:normal}", css)
        self.assertIn(".hv-bento .a-sys .lbar b{white-space:nowrap}", css)       # the time itself stays whole
        self.assertIn("SH.t('Up {time}', { time: '<b data-l=\"up\">–</b>' })", read("js", "home", "bento.js"))


class EngineStubs(unittest.TestCase):
    """The frozen contracts: names the UI may call, and safe answers until each package writes the bodies."""

    def setUp(self):
        # the weekly report keeps its state in a folder of its own here, never the user's (WP4)
        from stellarhub.engine import weekly
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        p = mock.patch.object(weekly, "_data_dir", return_value=d)
        p.start()
        self.addCleanup(p.stop)

    @windows_only   # 4.0.0: Profiles (engine/profiles.py) is Windows' (power plans): the engine refuses it elsewhere
    def test_exports_and_jobs(self):
        from stellarhub import engine as E
        from stellarhub.engine import health, profiles, weekly
        self.assertEqual(health.EXPORTS, {"summary", "alert", "ack", "clear", "status"})
        self.assertEqual(health.JOBS, set())
        self.assertEqual(profiles.EXPORTS, {"state", "candidates", "restore"})
        self.assertEqual(profiles.JOBS, {"apply"})
        self.assertEqual(weekly.EXPORTS, {"latest", "dismiss", "preview"})
        self.assertEqual(weekly.JOBS, set())
        for mod, fns in (("health", health.EXPORTS), ("profiles", profiles.EXPORTS), ("weekly", weekly.EXPORTS)):
            for fn in fns:
                json.dumps(E.resolve(mod, fn, "call")())             # callable from SH.engine, JSON answers
        self.assertIs(E.resolve("profiles", "apply", "job"), profiles.apply)
        for mod, fn in (("health", "feed"), ("health", "tick"), ("health", "headline"), ("profiles", "active"),
                        ("profiles", "restore_left_over"), ("weekly", "tick"), ("health", "attach"), ("profiles", "apply")):
            with self.assertRaises(PermissionError):                 # the app's own hooks are not the UI's
                E.resolve(mod, fn, "call")

    @windows_only   # 4.0.0: Profiles
    def test_safe_answers(self):
        from stellarhub.engine import health, profiles, weekly
        # Health over time with nothing recorded (an empty data folder; tests/test_health_history.py has the rest)
        hd = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, hd, True)
        self.addCleanup(health._reset)
        with mock.patch.object(health, "_DIR", hd), mock.patch.object(settings, "read", return_value={}):
            health._reset()
            self.assertEqual(health.summary(), {"days": 0, "since": None, "range": "30d", "rows": [], "notes": [], "alert": None,
                                                "enabled": True})
            self.assertEqual(health.summary("1y")["range"], "1y")
            self.assertEqual(health.summary("forever")["range"], "30d")
            self.assertIsNone(health.alert())
            self.assertIsNone(health.headline(7))
            self.assertFalse(health.ack("D1"))
            self.assertTrue(health.clear())
            with mock.patch.object(settings, "read", return_value={"healthHistory": False}):
                self.assertEqual(health.status(), {"enabled": False, "days": 0, "bytes": 0})
            self.assertIsNone(health.feed({"cpu": 12}))
            self.assertIsNone(health.tick())                         # not attached: nothing runs
            self.assertFalse(os.path.isdir(hd) and os.listdir(hd))   # Clear took the (empty) folder; nothing wrote
        # Profiles with nothing on (an empty data folder; tests/test_profiles.py covers applying them, all mocked)
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        with mock.patch.object(profiles, "_dir", return_value=d), mock.patch.object(profiles, "_cur", None), \
                mock.patch.object(profiles, "_settle_stale"), mock.patch.object(profiles, "_source", return_value="ac"):
            self.assertEqual(profiles.active(), "normal")
            self.assertFalse(profiles.calm())
            self.assertEqual(profiles.state()["active"], "normal")
            self.assertEqual(profiles.restore(), {"ok": True, "active": "normal", "steps": []})
            self.assertEqual(profiles.restore(), profiles.restore())     # again and again: nothing to put back
            self.assertIsNone(profiles.restore_left_over())
        with self.assertRaises(ValueError):
            profiles.apply(None, "turbo")
        self.assertIsNone(weekly.latest())
        with mock.patch.object(settings, "read", return_value={}):   # an empty week: nothing to say
            self.assertIsNone(weekly.preview())
        self.assertFalse(weekly.dismiss("2026-W48"))
        with mock.patch.object(settings, "read", return_value={"autopilotNotify": {"weekly": False}}):
            self.assertFalse(weekly.enabled())

    def test_attach_keeps_the_hooks(self):
        from stellarhub.engine import health, profiles, weekly
        for m in (health, profiles, weekly):
            with mock.patch.dict(m._hooks, clear=True):
                m.attach(emit=print, notify=None, is_shown=bool, open_sheet=None)
                self.assertIs(m._hooks["emit"], print)

    @windows_only   # 4.0.0: Scheduled Tasks (engine/autopilot.py)
    def test_scheduled_tasks_tick_runs_the_hooks(self):
        from stellarhub.engine import autopilot
        ran = []

        def bad():
            ran.append("bad")
            raise RuntimeError("boom")

        def good():
            ran.append("good")
        with mock.patch.object(autopilot, "_TICK_HOOKS", []), \
                mock.patch.object(autopilot, "restore_mute", side_effect=lambda: ran.append("mute")), \
                mock.patch.object(autopilot, "_settings", return_value={"autopilotSchema": 99}):
            autopilot.on_tick(bad)
            autopilot.on_tick(good)
            autopilot.on_tick(good)                                    # once
            autopilot.on_tick("not callable")
            autopilot._tick_locked()
            self.assertEqual(autopilot._TICK_HOOKS, [bad, good])
        self.assertEqual(ran, ["mute", "bad", "good"])                 # after the mute is undone; an error stops nothing

    @windows_only   # 4.0.0: Profiles, Scheduled Tasks and Windows' session end
    def test_quit_and_session_end_restore_the_profile_first(self):
        from stellarhub import startup
        from stellarhub.api.main_window import MainWindowApi
        from stellarhub.engine import autopilot, profiles

        class W(MainWindowApi):
            def __init__(self):
                self._quitting = False
        order = []
        w = W()
        w._sampler = mock.Mock(stop=lambda: order.append("sampler"))
        w._panel = None
        w._tray = None
        w._visible = False
        w.widget_close = mock.Mock()
        w._window = mock.Mock()
        with mock.patch.object(profiles, "restore", side_effect=lambda **k: order.append("restore")), \
                mock.patch.object(autopilot, "stop", side_effect=lambda: order.append("autopilot")):
            self.assertTrue(w.quit(True))
        self.assertEqual(order[:2], ["restore", "sampler"])
        order.clear()
        with mock.patch.object(profiles, "restore", side_effect=lambda **k: order.append("restore")), \
                mock.patch.object(autopilot, "stop", side_effect=lambda: order.append("autopilot")):
            startup.session_ending(W(), after=60).cancel()
        self.assertEqual(order, ["restore", "autopilot"])
        with mock.patch.object(profiles, "restore", side_effect=OSError("held")), mock.patch.object(autopilot, "stop") as stop:
            startup.session_ending(W(), after=60).cancel()            # a failure there never stops the session end
        stop.assert_called_once()

    def test_every_telemetry_sample_feeds_the_health_history(self):
        from stellarhub.api.engine_api import EngineApi
        from stellarhub.engine import health

        class A(EngineApi):
            _visible = False
            _minimized = False
            _widget = None
            _panel = None
            _window = None
        a = A()
        with mock.patch.object(health, "feed") as feed:
            a._tele_push({"cpu": 7})
        feed.assert_called_once_with({"cpu": 7})
        with mock.patch.object(health, "feed", side_effect=ValueError("x")):
            a._tele_push({"cpu": 7})                                   # never holds up the live data
            a._tele_push({"cpu": 8})

    def test_feature_hooks(self):
        from stellarhub.api import Api
        api = Api()
        api._window, api._widget = "main", "widget"
        sent = []
        api._js = lambda code, target=None, lossy=False: sent.append((target, code))
        api._tray = mock.Mock()
        api.show_main = mock.Mock()
        h = api._feature_hooks()
        self.assertEqual(set(h), {"emit", "notify", "is_shown", "open_sheet"})
        h["emit"]("profile", {"active": "gaming"})
        code = 'window.SH && SH.emit && SH.emit("profile", {"active": "gaming"})'
        self.assertEqual(sent, [("main", code), ("widget", code)])        # every open window (no tray panel yet)
        cb = object()
        h["notify"]("6 apps updated", "Your week with StellarHub", on_click=cb)
        api._tray.notify.assert_called_once_with("6 apps updated", "Your week with StellarHub", on_click=cb)
        sent.clear()
        h["open_sheet"]("weekly")
        api.show_main.assert_called_once()
        self.assertEqual(sent, [(None, "window.SH && SH.emit && SH.emit('opensheet', {\"kind\": \"weekly\"})")])
        api._visible, api._minimized = True, True
        self.assertFalse(h["is_shown"]())
        api._minimized = False
        self.assertTrue(h["is_shown"]())

    def test_the_app_attaches_them(self):
        with open(os.path.join(ROOT, "stellarhub", "app.py"), encoding="utf-8") as fh:
            app = fh.read()
        self.assertIn("for m in (health, profiles, weekly):\n            m.attach(**hooks)\n            if not ISOLATED:\n"
                      "                autopilot.on_tick(m.tick)\n        profiles.restore_left_over()", app)
        self.assertLess(app.index("profiles.restore_left_over()"), app.index("webview.start("))   # before the window shows


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class WhatsNew(unittest.TestCase):
    """The first start after updating to 3.0.0 shows its five points once, in a mini sheet, in the interface language
    (instead of the toast that links to GitHub); a version without its own points keeps the toast."""

    def run_su(self, note, body):
        from tests.test_ui_dialogs import DOM
        setup = r"""
          const bus = {}, toasts = [], opened = [];
          const on = (e, f) => { (bus[e] ||= new Set()).add(f); return () => bus[e].delete(f); };
          const emit = (e, d) => (bus[e] || []).forEach(f => f(d));
          Object.assign(SH, { $, $$, anim, EASE, ic, esc, on, emit, state: { codename: 'ORION', settings: { autoUpdate: false } },
            engine: async (m, f) => f === 'after_update' ? NOTE : null, toast: (x, o) => toasts.push([x, o && o.kind]), go: noop, MODS: [{ id: 'drivers' }],
            call: async () => true, i18n: { locale: 'en-US' }, activity: { list: () => [] },
            minisheet: { open: o => { const b = new El('div'); o.body(b); opened.push({ id: o.id, title: o.title, sub: o.sub, icon: o.icon,
              items: b.querySelectorAll('li').length, first: b.querySelector('li b').textContent, acts: o.actions.map(a => a.label) }); return {}; } } });
          globalThis.setInterval = () => 0;
          eval(require('fs').readFileSync(process.env.SU_JS, 'utf8'));
        """
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        src = os.path.join(d, "t.js")
        with open(src, "w", encoding="utf-8") as fh:
            fh.write(DOM + f"const NOTE = {json.dumps(note)};\n" + setup + "(async () => {\n" + body
                     + "\n})().catch(e => { console.log(String(e && e.stack || e)); process.exit(3); });")
        env = dict(os.environ, SU_JS=os.path.join(UI, "js", "selfupdate.js"))
        r = subprocess.run(["node", src], capture_output=True, text=True, encoding="utf-8", timeout=60, env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return json.loads(r.stdout)

    def test_once_in_a_mini_sheet(self):
        out = self.run_su({"ok": True, "to": "3.0.0", "from": "2.1.1", "route": "home"},
                          "emit('shown', { shown: true }); emit('boot'); await tick(1100); out({ opened, toasts, sounds });")
        self.assertEqual(len(out["opened"]), 1)
        o = out["opened"][0]
        self.assertEqual((o["id"], o["icon"], o["title"], o["sub"], o["items"], o["first"]),
                         ("whatsnew", "sparkle", "StellarHub 3.0.0 is here", "ORION · What's new", 5, "Light mode"))
        self.assertEqual(o["acts"], ["See the full release notes", "Close"])
        self.assertEqual(out["toasts"], [])
        self.assertEqual(out["sounds"], ["update_installed"])

    def test_it_waits_for_the_window_and_other_versions_keep_the_toast(self):
        out = self.run_su({"ok": True, "to": "3.0.0"},
                          "emit('shown', { shown: false }); emit('boot'); await tick(1100); const before = opened.length;"
                          "emit('window', { shown: true }); await tick(500); out({ before, after: opened.length });")
        self.assertEqual(out, {"before": 0, "after": 1})
        out = self.run_su({"ok": True, "to": "3.1.0"}, "emit('boot'); await tick(1100); out({ opened, toasts });")
        self.assertEqual(out["opened"], [])
        self.assertEqual(out["toasts"], [["StellarHub was updated to 3.1.0", "update_installed"]])


@windows_only   # 4.0.0: administrator mode and the splash are Windows'
class AdminRelaunch(unittest.TestCase):
    def test_an_isolated_test_copy_never_asks_windows(self):
        from stellarhub import config, elevation
        from stellarhub.api.main_window import MainWindowApi

        class W(MainWindowApi):
            def __init__(self):
                self._quitting = False
        with mock.patch.object(config, "ISOLATED", True), mock.patch.object(config, "is_admin", return_value=False), \
                mock.patch.object(elevation, "relaunch_elevated") as up, mock.patch("stellarhub.splash.show") as splash:
            self.assertEqual(W().relaunch_admin({"view": "drivers"}), "isolated")
        up.assert_not_called()
        splash.assert_not_called()
        msg = "A test copy of StellarHub doesn't open as administrator."
        self.assertIn("else if (r === 'isolated') toast(SH.t(\"" + msg + "\"), { kind: 'warning' });", read("js", "shell.js"))
        self.assertIn("if (r === 'isolated') { SH.toast(t(\"" + msg + "\"), { kind: 'warning' }); return false; }", read("js", "admin-resume.js"))
        with open(os.path.join(ROOT, "stellarhub", "tray.py"), encoding="utf-8") as fh:
            self.assertIn('elif r == "isolated":', fh.read())


if __name__ == "__main__":
    unittest.main()
