"""Optimization round 3 (3.1.1), the start: the first start after an install opens in the saved language, mode and
theme without reloading the page, Live Monitor's counters open from more of the places it is opened from, and the
modules' files wait for the first idle moment after the window shows. (App Hangar's search: test_hangar_search_parallel.)"""
import json
import os
import re
import shutil
import subprocess
import unittest
from unittest import mock


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UI = os.path.join(ROOT, "stellarhub", "ui")


def read(*p):
    with open(os.path.join(ROOT, *p), encoding="utf-8") as fh:
        return fh.read()


def _app():
    """What page_url() puts first outside WebView2 (macOS, Linux): ?app=1 (core.js SH.inApp); nothing on Windows."""
    from stellarhub import startup
    return "" if startup.windows_desktop() else "app=1&"


class FirstStartAddress(unittest.TestCase):
    def url(self, s, light=None):
        from stellarhub import startup, winmgr
        # Match Windows reads the system's mode through winmgr.system_light (Windows: apps_light; macOS/Linux: the
        # platform layer's shell.system_dark)
        with mock.patch.object(winmgr, "apps_light", return_value=light), \
                mock.patch.object(winmgr, "system_light", return_value=light):
            return startup.page_url(s=s)

    def test_language_mode_and_theme_from_the_settings(self):
        u = self.url({"language": "ru", "colorMode": "light", "theme": "dusk"})
        self.assertTrue(u.endswith(f"index.html?{_app()}lang=ru&look=light&theme=dusk"), u)
        self.assertTrue(self.url({}).endswith(f"index.html?{_app()}lang=auto"))
        self.assertIn("look=dark", self.url({"colorMode": "system"}, light=False))
        self.assertIn("look=light", self.url({"colorMode": "system"}, light=True))
        self.assertIn("look=dark", self.url({"colorMode": "dark"}, light=True))

    def test_what_is_not_known_is_left_out(self):
        self.assertNotIn("look=", self.url({"colorMode": "system"}, light=None))  # the page asks prefers-color-scheme
        u = self.url({"language": "../x", "theme": "<b>"})
        self.assertNotIn("lang=", u)
        self.assertNotIn("theme=", u)
        from stellarhub import startup
        with mock.patch.object(startup.settings, "get", side_effect=RuntimeError("unreadable")):
            self.assertTrue(startup.page_url().endswith("index.html" + ("?app=1" if _app() else "")))

    def test_the_main_window_opens_it(self):
        src = read("stellarhub", "app.py")
        self.assertIn("url=startup.page_url(), js_api=api", src)

    def test_pywebview_keeps_the_query_in_the_address(self):
        """pywebview serves the folder of a local path and turns the path into server address + relative path."""
        from urllib.parse import urljoin
        from stellarhub import startup
        u = self.url({"language": "ru", "colorMode": "light"})
        common = os.path.dirname(u.split("#")[0])  # http.start_server: not a folder -> its dirname
        self.assertEqual(os.path.normcase(common), os.path.normcase(startup.config.UI_DIR))
        self.assertEqual(urljoin("http://127.0.0.1:5000/", os.path.relpath(u, common)), f"http://127.0.0.1:5000/index.html?{_app()}lang=ru&look=light")

    @unittest.skipUnless(shutil.which("node"), "needs Node.js")
    def test_i18n_takes_the_language_and_cleans_the_address_later(self):
        prog = r"""
        const run = (search, stored, after) => {
          const store = stored ? { 'sh.lang': stored } : {}; const calls = [];
          const ctx = { window: {}, navigator: { languages: ['es-ES'] }, location: { search, pathname: '/index.html', hash: '#storage/big' },
            history: { state: null, replaceState: (s, t, u) => calls.push(u) },
            localStorage: { getItem: k => k in store ? store[k] : null, setItem: (k, v) => { store[k] = String(v); } },
            document: { readyState: 'complete', documentElement: {}, querySelectorAll: () => [] },
            XMLHttpRequest: function () { this.open = () => {}; this.overrideMimeType = () => {}; this.send = () => {}; this.status = 404; } };
          const f = new Function(...Object.keys(ctx), require('fs').readFileSync(process.env.I18N, 'utf8') + '; return window.SH;');
          const SH = f(...Object.values(ctx));
          const loading = calls.slice();
          if (after === 'shown') { SH.i18n.cleanUrl(); SH.i18n.cleanUrl(); }
          if (after === 'remember') SH.i18n.remember('fr');
          return { pref: SH.i18n.pref, lang: SH.i18n.lang, stored: store['sh.lang'] || null, loading, url: calls };
        };
        console.log(JSON.stringify([
          run('?lang=ru&look=light&theme=dusk', 'es', 'shown'),
          run('?mode=dark&lang=uk', null, 'shown'),
          run('', 'ru', 'shown'),
          run('?lang=xx&look=dark', 'fr', 'shown'),
          run('?lang=auto', 'ru', ''),
          run('?lang=ru&look=dark', null, 'remember'),
        ]));"""
        r = subprocess.run(["node", "-e", prog], capture_output=True, text=True, timeout=30,
                           env=dict(os.environ, I18N=os.path.join(UI, "js", "i18n.js")))
        self.assertEqual(r.returncode, 0, r.stderr)
        a, b, c, d, e, f = json.loads(r.stdout)
        self.assertEqual((a["pref"], a["lang"], a["stored"]), ("ru", "ru", "ru"))  # before the old local copy, and kept
        for x in (a, b, c, d, e, f):
            self.assertEqual(x["loading"], [])  # never while the page loads (it held the first frame back)
        self.assertEqual(a["url"], ["/index.html#storage/big"])  # out of the address once, the deep link kept
        self.assertEqual((b["pref"], b["url"]), ("uk", ["/index.html?mode=dark#storage/big"]))  # a preview's ?mode= stays
        self.assertEqual((c["pref"], c["url"]), ("ru", []))  # no query: as before
        self.assertEqual((d["pref"], d["url"]), ("fr", ["/index.html#storage/big"]))  # an unknown code is ignored
        self.assertEqual((e["pref"], e["lang"], e["stored"], e["url"]), ("auto", "es", "auto", []))
        self.assertEqual((f["url"], f["stored"]), (["/index.html#storage/big"], "fr"))  # a reload after remember() never reads ?lang=

    @unittest.skipUnless(shutil.which("node"), "needs Node.js")
    def test_head_script_takes_look_and_theme_from_the_address(self):
        with open(os.path.join(UI, "index.html"), encoding="utf-8") as fh:
            js = re.search(r"<script>(.*?)</script>", fh.read(), re.S).group(1)
        # (cache, query, windows light, forced colors) -> (mode, theme)
        cases = [({"sh.cmode": "dark", "sh.theme": "deep"}, "?look=light&theme=dusk", False, False, ["light", "dusk"]),
                 ({"sh.mode": "light", "sh.theme": "eclipse"}, "?look=dark&theme=deep", True, False, ["dark", "deep"]),
                 ({}, "?look=light", False, True, ["dark", "deep"]),           # high contrast keeps the dark tokens
                 ({}, "?mode=dark&look=light", False, False, ["dark", "deep"]),  # a preview's ?mode= first
                 ({"sh.cmode": "light"}, "?look=bogus&theme=<b>", False, False, ["light", "deep"]),
                 ({"sh.theme": "dusk"}, "", False, False, ["dark", "dusk"])]
        prog = "const out = [];\n" + "\n".join(
            f"""(() => {{ const store = {json.dumps(st)}; const document = {{ documentElement: {{ dataset: {{ theme: 'deep' }} }} }};
              const localStorage = {{ getItem: k => k in store ? store[k] : null }}; const location = {{ search: {json.dumps(q)} }};
              const matchMedia = q => ({{ matches: q.includes('forced') ? {json.dumps(hc)} : {json.dumps(light)} }});
              {js}
              out.push([document.documentElement.dataset.mode, document.documentElement.dataset.theme]); }})();"""
            for st, q, light, hc, _ in cases) + "\nconsole.log(JSON.stringify(out));"
        r = subprocess.run(["node", "-e", prog], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), [c[-1] for c in cases])

    def test_settings_still_switch_once_when_they_differ(self):
        """The reload stays for a language that really changed (core.js), and never loops."""
        core = read("stellarhub", "ui", "js", "core.js")
        self.assertIn("if (ok && L.resolve(pref) !== L.lang) location.reload();", core)


class MonitorPrepare(unittest.TestCase):
    def setUp(self):
        self.shell = read("stellarhub", "ui", "js", "shell.js")

    def test_one_throttled_way_in(self):
        f = self.shell[self.shell.index("function monPrep()"):]
        f = f[:f.index("\n}\n")]
        self.assertIn("performance.now() - monPrepAt < 30000", f)
        self.assertIn("state.view === 'monitor'", f)
        self.assertIn("SH.tele.simulated", f)
        self.assertIn("SH.engine('monitor', 'prepare')", f)
        self.assertEqual(self.shell.count("SH.engine('monitor', 'prepare')"), 1)

    def test_the_places_it_is_opened_from(self):
        s = self.shell
        self.assertIn("dock.addEventListener('pointerover', dockPrep); dock.addEventListener('focusin', dockPrep);", s)
        self.assertIn("#v-home [data-comp=\"cpu\"], #v-home [data-comp=\"ram\"]", s)  # Home's processor and memory
        self.assertIn("e.target.closest('[data-m=\"monitor\"]')", s)  # the component card's way to Live Monitor
        self.assertIn("homePrepT = setTimeout(monPrep, 150)", s)  # the pointer resting, not passing by
        self.assertIn("addEventListener('focusin', e => { if (toMonitor(e)) monPrep(); });", s)
        pal = s[s.index("function setPalIdx"):]
        pal = pal[:pal.index("\n}\n")]
        self.assertIn("it.go === 'monitor' && MON_PROC_TABS.has(it.tab || 'overview')", pal)
        self.assertIn("e.key === 'Control' && !e.repeat && !e.altKey && !e.shiftKey && ctrlNav", s)
        self.assertIn("ctrlNav = true; const id = dockIds[+k - 1]", s)
        self.assertIn("prepOn($('#v-home')); SH.on('boot', () => prepOn($('.cs-o')));", s)

    def test_no_hover_or_focus_listener_on_the_whole_window(self):
        """pointerover and focusin listeners on the window held the start's first frame (and so the reveal) back
        ~150 ms: isolated copies, in-page marks from the end of the boot to ui_ready's frame, 140-234 ms with them
        against 2-19 ms without."""
        self.assertNotRegex(self.shell, r"(?m)^\s*(window\.|document\.)?addEventListener\('(pointerover|pointerout|focusin)'")

    def test_only_tabs_that_read_the_process_list(self):
        mon = read("stellarhub", "ui", "js", "modules", "monitor.js")
        tabs = re.search(r"const PROC_TABS = new Set\((\[.*?\])\)", mon).group(1)
        self.assertIn(f"const MON_PROC_TABS = new Set({tabs});", self.shell)


class ModulesWhenIdle(unittest.TestCase):
    def test_after_the_window_shows_in_the_first_idle_moment(self):
        shell = read("stellarhub", "ui", "js", "shell.js")
        self.assertIn("requestIdleCallback(f, { timeout: 400 })", shell)
        self.assertIn("SH.call('ui_ready').then(v => { SH.emit('shown', { shown: v !== false, late: v === 'late' }); idle(afterShown); })", shell)
        self.assertIn("setTimeout(afterShown, 3000)", shell)  # and never later
        self.assertIn("const afterShown = () => { if (SH.i18n && SH.i18n.cleanUrl) SH.i18n.cleanUrl(); SH.modulesReady(); };", shell)
        i18n = read("stellarhub", "ui", "js", "i18n.js")
        self.assertIn("remember(p) { cleanUrl();", i18n)  # every reload for a language goes through remember()
        for f, line in (("core.js", "L.remember(pref);"), ("shell.js", "state.settings.language = code; L.remember(code);")):
            self.assertIn(line, read("stellarhub", "ui", "js", f))


if __name__ == "__main__":
    unittest.main()
