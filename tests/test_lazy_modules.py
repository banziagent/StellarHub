"""The modules' own files load right after the window shows (3.1.1, optimization round 2).

js/modules/*.js and css/modules/*.css (1.3 MB of script, 0.37 MB of style) were read and run before the boot at
every start. Without WebView2's cache (the first start after an install or an update, every isolated test copy) that
held the window back ~0.3 s: isolated copies built here, alternating, n=6, interface ready 1.68 -> 1.31 s median
(page loaded -> ready 0.51 -> 0.22 s). Home never needed them; whatever needs a module before its file is in waits
for SH.modulesReady()."""
import os
import re
import subprocess
import textwrap
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UI = os.path.join(ROOT, "stellarhub", "ui")
ORDER = ["monitor", "drivers", "remover", "updater", "storage", "optimizer", "tester", "autopilot", "hangar", "privacy",
         "benchmark"]


def read(*p):
    with open(os.path.join(UI, *p), encoding="utf-8") as fh:
        return fh.read()


class Page(unittest.TestCase):
    def test_no_module_file_on_the_starts_path(self):
        html = read("index.html")
        self.assertNotRegex(html, r'<script src="js/modules/')
        self.assertNotRegex(html, r'<link rel="stylesheet" href="css/modules/')

    def test_every_module_file_is_listed_once_in_the_old_order(self):
        html = read("index.html")
        m = re.search(r'<meta name="sh-modules" content="([^"]+)">', html)
        self.assertTrue(m)
        ids = m.group(1).split()
        self.assertEqual(ids, ORDER)
        on_disk = sorted(f[:-3] for f in os.listdir(os.path.join(UI, "js", "modules")) if f.endswith(".js"))
        self.assertEqual(sorted(ids), on_disk)
        self.assertEqual(sorted(f[:-4] for f in os.listdir(os.path.join(UI, "css", "modules")) if f.endswith(".css")), on_disk)

    def test_their_stylesheets_keep_their_place_in_the_cascade(self):
        """Where the module stylesheets were: after Home's, before backups.css and the rest."""
        html = read("index.html")
        meta = html.index('<meta name="sh-modules"')
        self.assertLess(html.index('href="css/home/model3d.css"'), meta)
        self.assertLess(meta, html.index('href="css/backups.css"'))
        shell = read("js", "shell.js")
        self.assertIn("modMeta.parentNode.insertBefore(css(id), modMeta)", shell)  # 4.0.1: made by css(), which retries
        self.assertIn("sc.async = false", shell)  # run in the listed order, as the <script> tags did


class Shell(unittest.TestCase):
    def setUp(self):
        self.shell = read("js", "shell.js")

    def test_loaded_once_the_window_is_on_screen_and_never_later_than_3_s(self):
        self.assertIn("SH.call('ui_ready').then(v => { SH.emit('shown', { shown: v !== false, late: v === 'late' }); idle(afterShown); })", self.shell)  # in the first idle moment after (round 3)
        self.assertIn("const afterShown = () => { if (SH.i18n && SH.i18n.cleanUrl) SH.i18n.cleanUrl(); SH.modulesReady(); };", self.shell)
        self.assertIn("setTimeout(afterShown, 3000)", self.shell)
        self.assertIn("SH.emit('modules:loaded')", self.shell)

    def test_what_needs_a_module_waits_for_it(self):
        go = self.shell[self.shell.index("function go(name, opts = {}) {"):]
        go = go[:go.index("\n}\n")]
        self.assertRegex(go, r"if \(SH\.modulesPending && name !== 'home' && !registry\.modules\[name\]\) \{ SH\.modulesReady\(\)\.then\(\(\) => go\(name, opts\)\); return; \}")
        # before anything else of go() runs (sounds, closing the sheet, the view switch)
        self.assertLess(go.index("SH.modulesPending"), go.index("const quiet"))
        self.assertIn("if (SH.modulesPending) SH.modulesReady().then(() => { if (state.palOpen) renderPal(inp.value); });", self.shell)
        self.assertIn("SH.modulesReady().then(() => { if (state.setOpen && SH.settingsSections[secOn]) showSection(secOn); })", self.shell)
        self.assertIn("SH.modulesReady().then(() => SH.resume.restore(resumeT))", self.shell)

    def test_home_redraws_what_autopilot_js_writes(self):
        self.assertIn("SH.on('modules:loaded', renderNext)", read("js", "home.js"))


@unittest.skipUnless(subprocess.run(["node", "--version"], capture_output=True, shell=True).returncode == 0, "needs Node")
class LateBootListener(unittest.TestCase):
    def test_a_boot_listener_added_after_the_boot_still_runs_once(self):
        core = read("js", "core.js")
        bus = core[core.index("const bus = {};"):core.index("const emit = ")]
        bus += core[core.index("const emit = "):].split("\n", 1)[0]
        js = textwrap.dedent("""
            const window = { SH: {} }; const SH = window.SH; const out = [];
            %s
            on('boot', () => out.push('early'));
            emit('boot'); SH.booted = true;
            on('boot', () => out.push('late'));
            on('view', () => out.push('never'));
            setTimeout(() => console.log(JSON.stringify(out)), 10);
        """) % bus
        r = subprocess.run(["node", "-e", js], capture_output=True, text=True, shell=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), '["early","late"]')


if __name__ == "__main__":
    unittest.main()
