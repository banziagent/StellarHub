"""Round 10 (D, "use it your way"): the whole app in Russian with a controller on a small screen, Settings, first run,
the tray and the toasts. The interface pieces are taken from the real files and run in Node (no DOM needed here), or
checked in the CSS they live in.

- Home in a narrow compact window (1160 x 610 and 1050 x 610 CSS px, a handheld at a high scaling) cut the live
  values ("Температура видео..."), the component names ("GeForce RTX 50...", "WD SN50...") and, in English too, most
  tiles: the third column now goes under the other two as a row of three panels.
- The mode pill read "Обычный реж..." below 1280 px: its text may now be as wide as the longest translation
  ("Режим администратора"); the top bar's right column takes the room it needs.
- A module's dialog in a short window (Mark as safe in Russian at 1280 x 672) had its buttons under the controller's
  hint bar and the dock: the dialogs centre their box above both.
- Settings with a controller: the hint bar sat half off the left edge of the window (its entrance animation held
  translateX(-50%) over the corner placement's transform: none), and at 1240 px or less, where it sits in the sheet's
  bottom corner, the last setting of a section could take the focus under it.
- Import settings applied the file's values unchecked until the next start (a volume of "loud", an intensity of
  "turbo"), and a language it brought was saved but the interface stayed in the old one (Settings > Language showed
  the new one selected); the row now also says what an import leaves as it is (IMPORT_SKIP).
- A module or quick action from the tray panel or menu (or a notification, a toast's View) while Settings was open in
  the main window switched the module under the sheet: the window came up still showing Settings.
- The tray panel's tiles read "Процесс...", "Видеокар..." (and "Carte graph..." in French): a name that does not fit
  its quarter takes the widget's short one (CPU, GPU), the full name as the tooltip.
- In Settings, X ran the newest toast's action (Undo after Reset settings) but the hint bar did not show it."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

from tests.test_ui_dialogs import js_function, read

LANGS = ["es", "pt", "it", "fr", "zh", "ja", "ru", "uk"]


def node(test, code):
    d = tempfile.mkdtemp()
    test.addCleanup(shutil.rmtree, d, True)
    src = os.path.join(d, "t.js")
    with open(src, "w", encoding="utf-8") as fh:
        fh.write("(async () => {\n" + code + "\n})().catch(e => { console.log(String(e && e.stack || e)); process.exit(3); });")
    r = subprocess.run(["node", src], capture_output=True, text=True, timeout=60)
    test.assertEqual(r.returncode, 0, r.stdout + r.stderr)
    return json.loads(r.stdout)


def dictionary(lang):
    d = {}
    folder = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "stellarhub", "ui", "i18n", lang)
    for f in sorted(os.listdir(folder)):
        if f.endswith(".json"):
            with open(os.path.join(folder, f), encoding="utf-8") as fh:
                d.update(json.load(fh))
    return d


class NarrowHome(unittest.TestCase):
    def test_the_third_column_goes_under_the_others(self):
        css = read("css", "home.css")
        m = re.search(r"@media \(max-width:1199px\)\{(.*?)\n\}", css, re.S)
        self.assertTrue(m, "no narrow block for Home")
        block = m.group(1)
        self.assertRegex(block, r"html\[data-layout=scroll\] \.home-grid\{[^}]*grid-template-columns:var\(--lw\) minmax\(0,1fr\);"
                                r"grid-template-rows:auto minmax\(0,1fr\) 236px")
        # the grid grows by the new row (236 px and its 14 px gap), so the first two rows keep their height
        self.assertIn("calc(var(--fit-h) - 8px - var(--dockspace) + 250px)", block)
        self.assertIn("html[data-layout=scroll] .home-grid>.h-col:last-child{grid-column:1 / -1;flex-direction:row}", block)
        self.assertIn("html[data-layout=scroll] .home-grid>.h-col:last-child>.pan{flex:1 1 0;min-width:0}", block)


class ModePill(unittest.TestCase):
    def test_the_longest_mode_fits(self):
        css = read("css", "base.css")
        caps = [int(x) for x in re.findall(r"\.mode #modeTxt\{[^}]*max-width:(\d+)px", css)]
        self.assertTrue(caps)
        # "Режим администратора" is 144 px at 12.5 px, the widest of the eight languages (measured in Edge; Italian's
        # "Modalità amministratore" is 140)
        self.assertGreaterEqual(min(caps), 150, caps)


class DialogsClearTheDock(unittest.TestCase):
    def test_module_dialogs_centre_above_the_dock_and_hints(self):
        css = read("css", "base.css")
        m = re.search(r"^html :is\(([^)]*)\)\{padding-bottom:var\(--dockspace\)\}$", css, re.M)
        self.assertTrue(m, "no rule keeps the module dialogs above the dock")
        sels = {s.strip() for s in m.group(1).split(",")}
        self.assertEqual(sels, {"#v-monitor .mdlg", "#v-drivers .dq-o", "#v-hangar .hg-dlg", "#v-updater .u-confirm", "#v-privacy .pv-tdlg"})
        # html in front: it outranks a module's own padding shorthand (privacy.css: padding:var(--sp-lg)), which loads later
        self.assertIn("#v-privacy .pv-tdlg{position:absolute;inset:0;z-index:50;visibility:hidden;display:grid;place-items:center;padding:var(--sp-lg)}",
                      read("css", "modules", "privacy.css"))
        # the controller's hint bar raises --dockspace while it is up
        self.assertIn("html.pad-hints{--dockspace:138px}", read("css", "gamepad.css"))


class HintBarInSettings(unittest.TestCase):
    def test_the_entrance_leaves_the_transform_alone(self):
        src = read("js", "gamepad.js")
        calls = re.findall(r"anim\(hints, \[(.*?)\]\s*,", src)
        self.assertTrue(calls)
        for c in calls:
            self.assertNotIn("transform", c)
        css = read("css", "gamepad.css")
        self.assertIn("#padHints.in-sheet{left:24px;bottom:98px;transform:none;z-index:120}", css)
        self.assertIn("html.pad-hints .sheet .body{padding-bottom:84px}", css)

    def test_the_settings_hints_offer_the_toast_action(self):
        body = js_function(read("js", "gamepad.js"), "hintItems")
        line = next(l for l in body.splitlines() if "state.setOpen && sc.id === 'setO'" in l)
        self.assertIn("...x,", line)

    def test_the_settings_floor_is_the_hint_bar_in_the_sheet(self):
        src = read("js", "gamepad.js")
        code = r"""
const BODY = { id: 'body' }; const document = { body: BODY };
let SC = BODY; const scope = () => SC;
const cls = new Set(['on']); const hints = { classList: { contains: c => cls.has(c) } };
const R = { hints: { left: 700, right: 1130, top: 554, bottom: 592, height: 38 }, sheet: { left: 428, right: 1148, top: 12, bottom: 598, height: 586 },
  dock: { left: 200, right: 960, top: 520, bottom: 590, height: 70 } };
const EL = { '#sheet': { r: 'sheet' }, '#dock': { r: 'dock' } };
const $ = s => EL[s] || null; const rectOf = e => e === hints ? R.hints : R[e.r];
const state = { setOpen: true }; const innerHeight = 610;
""" + js_function(src, "floorY") + r"""
const out = {};
out.page = floorY();                                   // the page: the dock's top (above the hint bar here)
SC = { id: 'setO' }; out.noSheet = floorY();           // Settings, the hint bar not in its corner: the window
cls.add('in-sheet'); out.corner = floorY();            // in the sheet's corner (1240 px or less): the bar's top
R.hints = { left: 24, right: 478, top: 540, bottom: 574, height: 34 }; R.sheet = { left: 548, right: 1268 };
out.beside = floorY();                                 // beside the sheet, left of it (a wider window)
console.log(JSON.stringify(out));
"""
        self.assertEqual(node(self, code), {"page": 520, "noSheet": 610, "corner": 554, "beside": 610})


class ImportSettings(unittest.TestCase):
    def run_import(self, answer, pref="ru"):
        shell, core = read("js", "shell.js"), read("js", "core.js")
        start = shell.index("  else if (a === 'import') {")
        end = shell.index("  } else if (a === 'reset') {")
        branch = shell[start + len("  else "):end] + "  }"
        i = core.index("const RANGE = ")
        consts = core[i:core.index("\n", core.index("const isObj = "))]   # RANGE, ENUM, SHAPE and isObj
        code = r"""
const DEFAULTS = { theme: 'deep', intensity: 'max', soundVolume: .4, sounds: true, language: 'auto', widgetStats: ['cpu'] };
""" + consts + "\n" + js_function(core, "sanitizeSettings") + r"""
const state = { settings: { ...DEFAULTS, language: '""" + pref + r"""' } };
const log = { toasts: [], reload: 0, remember: [], reopen: null, applied: 0, emitted: [] };
const toast = m => log.toasts.push(m); const applyAll = () => log.applied++; const showSection = () => {}; const secOn = 'data';
const sessionStorage = { setItem: (k, v) => { log.reopen = v; } };
const location = { reload: () => log.reload++ };
const setTimeout = f => f();
const SH = { t: s => s, sanitizeSettings, emit: (n, d) => log.emitted.push([n, d]), call: async n => n === 'import_settings' ? """ + json.dumps(answer) + r""" : undefined,
  i18n: { pref: '""" + pref + r"""', lang: '""" + pref + r"""', resolve: c => c === 'auto' ? 'en' : c, remember: c => log.remember.push(c) } };
const a = 'import';
if (a === 'x') {}
else """ + branch + r"""
console.log(JSON.stringify({ settings: state.settings, log }));
"""
        return node(self, code)

    def test_imported_values_are_checked_like_a_saved_file(self):
        r = self.run_import({"soundVolume": "loud", "intensity": "turbo", "theme": "dusk", "widgetStats": [1, "gpu"], "sounds": False})
        s = r["settings"]
        self.assertEqual(s["soundVolume"], 0.4)
        self.assertEqual(s["intensity"], "max")
        self.assertEqual(s["theme"], "dusk")
        self.assertEqual(s["sounds"], False)
        self.assertEqual(s["widgetStats"], ["gpu"])
        self.assertEqual(r["log"]["toasts"], ["Settings imported."])
        self.assertEqual(r["log"]["reload"], 0)
        self.assertEqual(r["log"]["remember"], [])

    def test_what_the_import_changed_is_told(self):
        """Round 6 (#38): the keys whose value the import changed go out with settings:imported (Adjust automatically
        then leaves them be, Scheduled Tasks reads its routines again); a file that could not be saved says so instead
        of "Settings imported." over values that were never saved."""
        r = self.run_import({"theme": "dusk", "intensity": "max", "sounds": False})
        self.assertEqual(r["log"]["emitted"], [["settings:imported", {"keys": ["theme", "sounds"]}]])
        r = self.run_import("notSaved")
        self.assertEqual(r["log"]["toasts"], ["The settings file can't be read right now, so nothing was imported. Try again in a moment."])
        self.assertEqual((r["log"]["applied"], r["log"]["emitted"]), (0, []))
        self.assertEqual(r["settings"]["theme"], "deep")

    def test_a_new_language_reloads_the_interface_in_it(self):
        r = self.run_import({"theme": "dusk", "language": "es"})
        self.assertEqual(r["settings"]["language"], "es")
        self.assertEqual(r["log"]["remember"], ["es"])
        self.assertEqual(r["log"]["reload"], 1)
        self.assertEqual(r["log"]["reopen"], "data")    # back in Settings > Data, in Spanish
        self.assertEqual(r["log"]["toasts"], ["Settings imported."])
        same = self.run_import({"language": "ru"})       # the language already in use: nothing to reload
        self.assertEqual((same["log"]["reload"], same["log"]["remember"]), (0, []))

    def test_the_row_says_what_an_import_leaves_alone(self):
        from stellarhub import settings
        self.assertEqual(set(settings.IMPORT_SKIP) & {"trustedAutostart", "startWithWindows", "alwaysAdmin"},
                         {"trustedAutostart", "startWithWindows", "alwaysAdmin"})
        key = ("From a file you exported before. What you marked as safe and the switches that belong to this PC (open "
               "when Windows starts, always open as administrator) stay as they are.")
        self.assertIn("t('" + key + "')", read("js", "shell.js"))
        for lang in LANGS:
            self.assertTrue(dictionary(lang).get(key), lang)


class GoClosesTheSheet(unittest.TestCase):
    def run_go(self, view, name, set_open=True, pal_open=False):
        shell = read("js", "shell.js")
        code = r"""
const state = { view: '""" + view + r"""', setOpen: """ + ("true" if set_open else "false") + r""", palOpen: """ + ("true" if pal_open else "false") + r""" };
const log = [];
const openSettings = s => log.push('open ' + s), askAdmin = () => log.push('admin');
const closeSettings = q => { state.setOpen = false; log.push('closeSettings ' + q); };
const closePal = q => { state.palOpen = false; log.push('closePal ' + q); };
const modById = id => ['home', 'monitor', 'drivers'].includes(id) ? { id } : null;
const setTab = (m, t) => log.push('tab ' + t); const viewEl = () => null; const SH = { booted: true, has: () => true }; let pendingGo = null;
""" + js_function(shell, "go") + r"""
go('""" + name + r"""', { tab: 'disks' });
console.log(JSON.stringify(log));
"""
        return node(self, code)

    def test_a_module_from_the_tray_closes_settings(self):
        # another module: the sheet closes quietly (the navigate sound speaks)
        self.assertEqual(self.run_go("home", "monitor"), ["closeSettings true"])
        # the module already under the sheet: it closes with its own sound, then the tab
        self.assertEqual(self.run_go("monitor", "monitor"), ["closeSettings false", "tab disks"])
        self.assertEqual(self.run_go("home", "drivers", set_open=False, pal_open=True), ["closePal true"])
        self.assertEqual(self.run_go("home", "settings"), ["open undefined"])
        self.assertEqual(self.run_go("home", "nothing"), [])


class TrayPanelTiles(unittest.TestCase):
    def test_a_long_name_takes_the_short_one(self):
        src = read("js", "tray-panel.js")
        self.assertIn("const SHORT = { cpu: 'CPU', gpu: 'GPU' };", src)
        body = js_function(src, "fitLabels")
        self.assertIn("document.createRange()", body)       # sub-pixel: scrollWidth rounds 56.6 px of text to 57
        self.assertIn("el.title = n", body)
        self.assertIn("fitLabels(); if (document.fonts) document.fonts.ready.then(fitLabels);", src)
        # the battery tile going away gives the others a third of the row: measured again
        self.assertRegex(src, r"vit.style.gridTemplateColumns = nb \? 'repeat\(3,1fr\)' : ''; fitLabels\(\);")


if __name__ == "__main__":
    unittest.main()
