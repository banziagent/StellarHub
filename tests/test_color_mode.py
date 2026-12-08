"""Light mode (3.0.0): SH.tone(), SH.resolveMode() and SH.applyMode() in core.js (run in Node with a small stand-in for the
page, like test_activity.py), and the engine side: Windows' apps theme, the window frame and the live theme watcher
(registry and events simulated: the PC's own Windows theme is never read for a decision nor changed)."""
import json
import os
import random
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from tests import windows_only

os.environ["STELLARHUB_NO_DIALOGS"] = "1"
os.environ["STELLARHUB_NO_SPLASH"] = "1"

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UI = os.path.join(ROOT, "stellarhub", "ui")
PRESETS = [("#FF7A66", "#9ED6FF"), ("#9ED6FF", "#FF9E7A"), ("#F4C26B", "#8FD3E8"), ("#7FE0B4", "#FFB08A"),
           ("#FF8FB1", "#A6E3FF"), ("#C9D4E8", "#FF7A66")]

# window, document, matchMedia (controllable: MQ.light, MQ.forced, MQ.fire()), localStorage and the Python API recorded
PRELUDE = r"""
const calls = [], store = {}, styles = {}, looks = [];
globalThis.window = globalThis;
const noop = () => {};
const MQ = globalThis.MQ = { light: !!START.light, forced: !!START.forced, fns: [], fire() { this.fns.forEach(f => f()); } };
globalThis.matchMedia = q => ({ get matches() { return q.includes('forced') ? MQ.forced : q.includes('color-scheme: light') ? MQ.light : false; },
  addEventListener: (ev, f) => { if (q.includes('color-scheme')) MQ.fns.push(f); } });
const root = { dataset: {}, style: { setProperty: (k, v) => { styles[k] = v; }, removeProperty: k => { delete styles[k]; } },
  animate: () => ({ finished: Promise.resolve(), cancel: noop }), classList: { add: noop, remove: noop, toggle: noop } };
globalThis.document = { documentElement: root, hidden: false, addEventListener: noop, querySelector: () => null, querySelectorAll: () => [] };
globalThis.localStorage = { getItem: k => k in store ? store[k] : null, setItem: (k, v) => { store[k] = String(v); }, removeItem: k => { delete store[k]; } };
globalThis.location = { search: START.search || '' };
globalThis.addEventListener = noop; globalThis.requestAnimationFrame = noop; globalThis.setInterval = () => 0;
globalThis.MutationObserver = class { observe() {} };
globalThis.chrome = { webview: {} };
const api = new Proxy({}, { get: (_, name) => name === 'then' ? undefined : (...a) => { calls.push([name, ...a]);
  return name === 'info' ? { version: '3.0.0', appsLight: START.appsLight } : name === 'settings_get' ? (START.saved || {}) : true; } });
globalThis.pywebview = { api };
globalThis.SH = { t: s => s };
eval(require('fs').readFileSync(process.env.CORE_JS, 'utf8'));
SH.on('look', () => looks.push(root.dataset.mode));
const tick = ms => new Promise(r => setTimeout(r, ms));
const out = x => { process.stdout.write(JSON.stringify(x)); process.exit(0); };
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


def lum(h):
    h = h.lstrip("#")
    c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    c = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in c]
    return .2126 * c[0] + .7152 * c[1] + .0722 * c[2]


def contrast(a, b):
    x, y = sorted((lum(a), lum(b)), reverse=True)
    return (x + .05) / (y + .05)


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class Tone(unittest.TestCase):
    def test_every_preset_and_200_custom_colors_read_in_light_mode(self):
        rnd = random.Random(30)
        colors = [c for p in PRESETS for c in p] + ["#%06X" % rnd.randrange(0x1000000) for _ in range(200)]
        out = run(f"out({json.dumps(colors)}.map(c => [SH.tone(c, 'light'), SH.tone(c, 'dark')]));")
        from tests.test_contrast_tokens import light_grounds
        grounds = {"#E9EDF4", "#FFFFFF"} | {"#%02X%02X%02X" % tuple(round(v) for v in g[:3]) for th in ("deep", "dusk", "eclipse") for g in light_grounds(th).values()}
        for c, (light, dark) in zip(colors, out):
            self.assertEqual(dark, c)                                              # dark mode: the color as chosen
            self.assertGreaterEqual(contrast(light, "#FFFFFF"), 4.5, (c, light))  # text and lines on the glass
            for ground in grounds:                                                # every light ground, Dawn's sky too
                self.assertGreaterEqual(contrast(light, ground), 4.5, (c, light, ground))
            self.assertGreaterEqual(contrast(light, "#FFFFFF"), 4.5)              # white text on the toned fill
        for a, b in PRESETS:                                                      # the presets already pass in dark
            for c in (a, b):
                self.assertGreaterEqual(contrast(c, "#060A14"), 4.5, c)

    def test_the_spec_values_and_colors_that_already_read(self):
        out = run("out(['#FF7A66', '#9ED6FF', '#F4C26B', '#7FE0B4', '#FF8FB1', '#C9D4E8', '#1A2B3C', '#bf3f2b', 'nonsense', '']"
                  ".map(c => SH.tone(c, 'light')));")
        coral, ice, amber, mint, pink, silver, deep, already, bad, empty = out
        self.assertLess(max(abs(int(coral[i:i + 2], 16) - int("BF3F2B"[i - 1:i + 1], 16)) for i in (1, 3, 5)), 12, coral)  # ≈ #BF3F2B
        self.assertLess(max(abs(int(ice[i:i + 2], 16) - int("1A6AAB"[i - 1:i + 1], 16)) for i in (1, 3, 5)), 24, ice)      # ≈ #1A6AAB
        for c in (amber, mint, pink, silver):
            self.assertRegex(c, r"^#[0-9A-F]{6}$")
        self.assertEqual(deep, "#1A2B3C")          # a custom color that is already dark is left alone
        self.assertEqual(already, "#bf3f2b")
        self.assertEqual([bad, empty], ["nonsense", ""])

    def test_hue_is_kept(self):
        import colorsys
        out = run("out(['#FF7A66', '#9ED6FF', '#7FE0B4'].map(c => SH.tone(c, 'light')));")
        for raw, toned in zip(("#FF7A66", "#9ED6FF", "#7FE0B4"), out):
            h1 = colorsys.rgb_to_hls(*[int(raw[i:i + 2], 16) / 255 for i in (1, 3, 5)])[0]
            h2 = colorsys.rgb_to_hls(*[int(toned[i:i + 2], 16) / 255 for i in (1, 3, 5)])[0]
            self.assertLess(min(abs(h1 - h2), 1 - abs(h1 - h2)), .05, (raw, toned))


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class Mode(unittest.TestCase):
    def test_resolve_order_setting_then_windows_then_media_query(self):
        out = run("""
          const r = [];
          SH.state.settings.colorMode = 'system'; r.push(SH.resolveMode());          // nothing known yet: prefers-color-scheme (dark)
          MQ.light = true; r.push(SH.resolveMode());                                // the page's media query says light
          SH.state.appsLight = false; r.push(SH.resolveMode());                     // the engine read Windows: it wins
          SH.state.settings.colorMode = 'light'; r.push(SH.resolveMode());          // the user's choice wins over both
          SH.state.settings.colorMode = 'dark'; SH.state.appsLight = true; r.push(SH.resolveMode());
          SH.state.settings.colorMode = 'system'; MQ.forced = true; r.push(SH.resolveMode());  // high contrast: dark tokens
          out(r);""")
        self.assertEqual(out, ["dark", "light", "dark", "light", "dark", "dark"])

    def test_the_query_forces_the_mode_for_previews(self):
        out = run("SH.state.settings.colorMode = 'dark'; out([SH.resolveMode(), SH.applyMode()]);", search="?mode=light")
        self.assertEqual(out, ["light", "light"])

    def test_a_bad_color_mode_is_rejected(self):
        out = run("out([SH.sanitizeSettings({ colorMode: 'auto' }), SH.sanitizeSettings({ colorMode: 1 }), SH.sanitizeSettings({ colorMode: 'light' }), SH.DEFAULTS.colorMode]);")
        self.assertEqual(out, [{}, {}, {"colorMode": "light"}, "system"])

    def test_apply_mode_sets_everything_and_tells_the_engine_once(self):
        out = run("""
          SH.state.settings.colorMode = 'light'; SH.state.settings.accent = '#FF7A66'; SH.state.settings.accent2 = '#9ED6FF';
          const m1 = SH.applyMode(); const s1 = { ...styles }; SH.applyMode();
          SH.state.settings.colorMode = 'dark'; const m2 = SH.applyMode(); const s2 = { ...styles };
          SH.applyMode({ noEngine: true, quiet: true }); await tick(30);   // call() answers asynchronously
          out({ m1, m2, s1, s2, store, mode: document.documentElement.dataset.mode, told: calls.filter(c => c[0] === 'set_color_mode'), looks });""")
        self.assertEqual([out["m1"], out["m2"], out["mode"]], ["light", "dark", "dark"])
        self.assertEqual(out["s1"]["--brand"], "#FF7A66")          # the raw pair, for the logo, the 3D lights and the sky
        self.assertEqual(out["s1"]["--brand2"], "#9ED6FF")
        self.assertEqual(out["s1"]["--accent"], "#BE3F2F")         # toned in light
        self.assertNotEqual(out["s1"]["--accent2"], "#9ED6FF")
        self.assertEqual([out["s2"]["--accent"], out["s2"]["--accent2"]], ["#FF7A66", "#9ED6FF"])  # untouched in dark
        self.assertEqual(out["store"], {"sh.mode": "dark", "sh.cmode": "dark", "sh.theme": "deep"})  # the head scripts' cache
        self.assertEqual(out["told"], [["set_color_mode", True], ["set_color_mode", False]])        # only on a change
        self.assertEqual(out["looks"], ["light", "light", "dark"])                                  # quiet: no 'look'

    def test_match_windows_follows_the_engine_event_live(self):
        out = run("""
          await SH.loadSettings(); await tick(20);
          const seen = [SH.applyMode()];
          SH.emit('systheme', { light: true }); seen.push(document.documentElement.dataset.mode);
          SH.emit('systheme', { light: false }); seen.push(document.documentElement.dataset.mode);
          SH.state.settings.colorMode = 'dark'; SH.emit('systheme', { light: true }); seen.push(document.documentElement.dataset.mode);  // a chosen Dark stays
          SH.emit('systheme', { light: 'yes' }); seen.push(SH.state.appsLight);                                     // a broken event changes nothing
          await tick(30);
          out({ seen, told: calls.filter(c => c[0] === 'set_color_mode').map(c => c[1]) });""", appsLight=False)
        self.assertEqual(out["seen"], ["dark", "light", "dark", "dark", True])
        self.assertEqual(out["told"], [False, True, False])

    def test_match_windows_follows_the_media_query_when_the_engine_is_silent(self):
        out = run("""
          SH.state.settings.colorMode = 'system'; const a = SH.applyMode();
          MQ.light = true; MQ.fire(); const b = document.documentElement.dataset.mode;
          MQ.light = false; MQ.fire(); const c = document.documentElement.dataset.mode;
          out([a, b, c]);""")
        self.assertEqual(out, ["dark", "light", "dark"])

    def test_the_first_read_of_windows_comes_from_info(self):
        out = run("await SH.loadSettings(); await tick(30); out([SH.state.appsLight, document.documentElement.dataset.mode]);",
                  appsLight=True)
        self.assertEqual(out, [True, "light"])


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class ThemeNames(unittest.TestCase):
    """One theme choice for both modes; each theme has a dark and a light name (SH.themeName), translated everywhere."""
    LIGHT = {"deep": "Star chart", "dusk": "Dawn", "eclipse": "Zenith"}
    DARK = {"deep": "Deep space", "dusk": "Dusk", "eclipse": "Eclipse"}

    def test_names_per_mode(self):
        out = run("""
          const ids = ['deep', 'dusk', 'eclipse', 'bogus', undefined];
          const r = { light: ids.map(i => SH.themeName(i, 'light')), dark: ids.map(i => SH.themeName(i, 'dark')), themes: SH.THEMES };
          SH.state.settings.colorMode = 'light'; SH.applyMode(); r.now = SH.THEMES.map(i => SH.themeName(i));   // the mode in use
          SH.state.settings.colorMode = 'dark'; SH.applyMode(); r.after = SH.THEMES.map(i => SH.themeName(i));
          out(r);""")
        self.assertEqual(out["themes"], ["deep", "dusk", "eclipse"])
        self.assertEqual(out["light"], ["Star chart", "Dawn", "Zenith", "Star chart", "Star chart"])  # unknown: the default theme
        self.assertEqual(out["dark"], ["Deep space", "Dusk", "Eclipse", "Deep space", "Deep space"])
        self.assertEqual(out["now"], ["Star chart", "Dawn", "Zenith"])
        self.assertEqual(out["after"], ["Deep space", "Dusk", "Eclipse"])

    def test_names_go_through_the_translation(self):
        out = run("""SH.t = s => '<' + s + '>'; out(SH.THEMES.map(i => [SH.themeName(i, 'light'), SH.themeName(i, 'dark')]));""")
        self.assertEqual(out, [[f"<{self.LIGHT[i]}>", f"<{self.DARK[i]}>"] for i in ("deep", "dusk", "eclipse")])

    def test_every_language_has_its_own_six_names(self):
        from tests.test_i18n_keys import LANGS, dictionary
        for lang in LANGS:
            d = dictionary(lang)
            light = [d.get(self.LIGHT[i]) for i in ("deep", "dusk", "eclipse")]
            dark = [d.get(self.DARK[i]) for i in ("deep", "dusk", "eclipse")]
            self.assertTrue(all(light) and all(dark), lang)
            self.assertEqual(len(set(light + dark)), 6, (lang, light, dark))   # six different names in every language
            for k in ("Each theme has a light and a dark version. In light mode they are {a}, {b} and {c}.",
                      "Each theme has a light and a dark version. In dark mode they are {a}, {b} and {c}."):
                self.assertIn(k, d, lang)

    def test_settings_shows_both_names_and_the_line_for_each_mode(self):
        with open(os.path.join(UI, "js", "shell.js"), encoding="utf-8") as fh:
            src = fh.read()
        self.assertIn("seg('theme', SH.THEMES.map(id => [id, both(id)]))", src)
        self.assertIn("<span class=\"dm-only\">${tn(id, 'dark')}</span><span class=\"lm-only\">${tn(id, 'light')}</span>", src)
        self.assertNotIn("In light mode, Dusk is softer", src)


class HeadScripts(unittest.TestCase):
    """index.html, tray.html and widget.html set html[data-mode] before the first paint, the same way."""
    def test_same_head_script_before_the_stylesheets(self):
        import re
        scripts = []
        for name in ("index.html", "tray.html", "widget.html"):
            with open(os.path.join(UI, name), encoding="utf-8") as fh:
                src = fh.read()
            m = re.search(r"<script>\s*/\* light or dark before the first paint.*?</script>", src, re.S)
            self.assertIsNotNone(m, name)
            self.assertLess(m.start(), src.index('href="css/base.css"'), name)
            scripts.append(m.group(0))
        self.assertEqual(len(set(scripts)), 1)

    @unittest.skipUnless(shutil.which("node"), "needs Node.js")
    def test_head_script_choices(self):
        import re
        with open(os.path.join(UI, "index.html"), encoding="utf-8") as fh:
            js = re.search(r"<script>(.*?)</script>", fh.read(), re.S).group(1)
        cases = [({}, "", False, False, "dark"), ({}, "", True, False, "light"), ({}, "?mode=light", False, False, "light"),
                 ({"sh.cmode": "dark"}, "", True, False, "dark"), ({"sh.cmode": "light"}, "", False, False, "light"),
                 ({"sh.cmode": "system", "sh.mode": "dark"}, "", True, False, "light"), ({"sh.mode": "light"}, "", False, False, "light"),
                 ({"sh.cmode": "light"}, "", True, True, "dark"), ({"sh.cmode": "light"}, "?mode=dark", False, False, "dark")]
        prog = "const out = [];\n" + "\n".join(
            f"""(() => {{ const store = {json.dumps(st)}; const document = {{ documentElement: {{ dataset: {{}} }} }};
              const localStorage = {{ getItem: k => k in store ? store[k] : null }}; const location = {{ search: {json.dumps(q)} }};
              const matchMedia = q => ({{ matches: q.includes('forced') ? {json.dumps(hc)} : {json.dumps(light)} }});
              {js}
              out.push(document.documentElement.dataset.mode); }})();""" for st, q, light, hc, _ in cases) + "\nconsole.log(JSON.stringify(out));"
        r = subprocess.run(["node", "-e", prog], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), [c[-1] for c in cases])

    @unittest.skipUnless(shutil.which("node"), "needs Node.js")
    def test_head_script_sets_the_last_theme(self):
        import re
        with open(os.path.join(UI, "index.html"), encoding="utf-8") as fh:
            js = re.search(r"<script>(.*?)</script>", fh.read(), re.S).group(1)
        cases = [({}, "deep"), ({"sh.theme": "dusk"}, "dusk"), ({"sh.theme": "eclipse"}, "eclipse"), ({"sh.theme": "<b>"}, "deep")]
        prog = "const out = [];\n" + "\n".join(
            f"""(() => {{ const store = {json.dumps(st)}; const document = {{ documentElement: {{ dataset: {{ theme: 'deep' }} }} }};
              const localStorage = {{ getItem: k => k in store ? store[k] : null }}; const location = {{ search: '' }};
              const matchMedia = q => ({{ matches: false }});
              {js}
              out.push(document.documentElement.dataset.theme); }})();""" for st, _ in cases) + "\nconsole.log(JSON.stringify(out));"
        r = subprocess.run(["node", "-e", prog], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), [c[-1] for c in cases])


class Engine(unittest.TestCase):
    def test_apps_light_reads_the_apps_theme(self):
        from stellarhub import winmgr

        class Key:
            def __init__(self, v): self.v = v
            def __enter__(self): return self
            def __exit__(self, *a): return False
        for value, want in ((1, True), (0, False)):
            fake = mock.MagicMock()
            fake.HKEY_CURRENT_USER = "HKCU"
            fake.OpenKey.return_value = Key(value)
            fake.QueryValueEx.side_effect = lambda k, name: (k.v, 4) if name == "AppsUseLightTheme" else (None, 0)
            with mock.patch.dict("sys.modules", {"winreg": fake}):
                self.assertIs(winmgr.apps_light(), want)
            self.assertEqual(fake.OpenKey.call_args[0][1], r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
        broken = mock.MagicMock(); broken.OpenKey.side_effect = OSError("no key")
        with mock.patch.dict("sys.modules", {"winreg": broken}):
            self.assertIsNone(winmgr.apps_light())

    def test_mode_light_from_the_setting_and_windows(self):
        from stellarhub import winmgr
        for apps, mode, want in ((True, "system", True), (False, "system", False), (None, "system", False),
                                 (True, "dark", False), (False, "light", True), (True, "bogus", True)):
            with mock.patch.object(winmgr, "system_light", return_value=apps):
                self.assertIs(winmgr.mode_light({"colorMode": mode}), want, (apps, mode))

    @windows_only
    def test_on_windows_the_system_mode_is_the_apps_theme(self):
        """Match Windows reads the apps theme, as it always did (platform shell.system_dark asks apps_light)."""
        from stellarhub import winmgr
        for apps in (True, False, None):
            with mock.patch.object(winmgr, "apps_light", return_value=apps):
                self.assertIs(winmgr.system_light(), apps)
                self.assertIs(winmgr.mode_light({"colorMode": "system"}), apps is True)

    def test_window_background(self):
        """The color behind the page (while it loads or the window resizes) is the --void of the theme and mode in use,
        as base.css has them: it was #F3F6FB for every light theme (none has it) and Deep space's for Dusk and Eclipse,
        a band of another tone at every resize (#26)."""
        import re as _re
        from stellarhub import config
        with open(os.path.join(UI, "css", "base.css"), encoding="utf-8") as fh:
            css = fh.read()

        def void(sel):
            return _re.search(_re.escape(sel) + r"\{[^}]*?--void:(#[0-9A-Fa-f]{6})", css).group(1).upper()
        want = {("deep", False): void(":root"), ("dusk", False): void("html[data-theme=dusk]"),
                ("eclipse", False): void("html[data-theme=eclipse]"), ("deep", True): void("html[data-mode=light]"),
                ("dusk", True): void("html[data-mode=light][data-theme=dusk]"),
                ("eclipse", True): void("html[data-mode=light][data-theme=eclipse]")}
        for (theme, light), color in want.items():
            self.assertEqual(config.bg(light, theme).upper(), color, (theme, light))
        self.assertEqual(config.bg(False), want["deep", False])          # no theme or an unknown one: Deep space's
        self.assertEqual(config.bg(True, "bogus"), want["deep", True])

    def test_window_background_follows_the_theme(self):
        """Every window is made with its theme's color, and a theme chosen in Settings repaints the open ones."""
        from stellarhub import settings, winmgr
        from stellarhub.api import Api
        with mock.patch.object(settings, "get", return_value={"theme": "dusk"}):
            self.assertEqual(winmgr.theme(), "dusk")
        with mock.patch.object(settings, "get", return_value={"theme": 5}):
            self.assertEqual(winmgr.theme(), "deep")
        for f in ("app.py", os.path.join("api", "tray_panel.py"), os.path.join("api", "widget.py")):
            with open(os.path.join(ROOT, "stellarhub", f), encoding="utf-8") as fh:
                src = fh.read()
            self.assertIn("winmgr.theme())", src, f)
        api = Api()
        api._window, api._widget, api._panel, api._chrome = object(), object(), None, None
        api._light = True
        with mock.patch.object(settings, "update", return_value=True), \
                mock.patch.object(winmgr, "apply_color_mode") as acm, mock.patch.object(api, "_js"):
            api.settings_set({"theme": "eclipse"})
            self.assertEqual([c.args[1] for c in acm.call_args_list], [True, True])     # both windows, same mode
            acm.reset_mock()
            api.settings_set({"accent": "#FF0000"})
            acm.assert_not_called()

    def test_set_color_mode_reaches_every_window_and_the_frame(self):
        from stellarhub import winmgr
        from stellarhub.api import Api
        api = Api()
        api._window, api._widget, api._panel = object(), object(), None
        api._chrome = mock.MagicMock()
        with mock.patch.object(winmgr, "apply_color_mode") as acm:
            self.assertTrue(api.set_color_mode(True))
        self.assertEqual([(c.args[1], c.kwargs["edge"]) for c in acm.call_args_list], [(True, False), (True, True)])
        api._chrome.set_light.assert_called_once_with(True)
        self.assertTrue(winmgr.is_light() and api._light)
        with mock.patch.object(winmgr, "apply_color_mode"):
            api.set_color_mode(False)
        self.assertFalse(winmgr.is_light())

    @windows_only  # (chrome.py: StellarHub's own frame, Windows only: caps customChrome)
    def test_chrome_edge_follows_the_mode(self):
        from stellarhub import chrome
        c = chrome.Chrome(window=None)
        self.assertEqual(c.border, chrome.BORDER)
        c.set_light(True)                      # not set up yet: only remembered
        self.assertEqual(c.border, chrome.BORDER_LIGHT)

    def test_windows_switching_is_told_once_and_the_frame_put_back(self):
        from stellarhub import startup, winmgr
        api = mock.MagicMock()
        api._light = False                     # the interface resolved Dark (chosen in Settings)
        seen = {"light": False}
        with mock.patch.object(winmgr, "apps_light", return_value=True):
            self.assertTrue(startup.system_theme_changed(api, seen, settle=0))
            self.assertFalse(startup.system_theme_changed(api, seen, settle=0))   # another preference changed: nothing to tell
        api._emit_all.assert_called_once_with("systheme", {"light": True})
        self.assertEqual([c.args for c in api.set_color_mode.call_args_list], [(False,), (False,)])  # a chosen Dark stays dark
        api.reset_mock()
        with mock.patch.object(winmgr, "apps_light", return_value=None):
            self.assertFalse(startup.system_theme_changed(api, seen, settle=0))
        api._emit_all.assert_not_called()

    def test_watcher_subscribes_and_survives_without_dotnet(self):
        from stellarhub import startup
        api = mock.MagicMock()
        with mock.patch.dict("sys.modules", {"clr": None}):
            startup.watch_system_theme(api)    # no pythonnet: logged, never raised

    def test_info_says_the_apps_theme(self):
        from stellarhub import winmgr
        from stellarhub.api import Api
        with mock.patch.object(winmgr, "system_light", return_value=True):
            self.assertIs(Api().info()["appsLight"], True)


if __name__ == "__main__":
    unittest.main()
