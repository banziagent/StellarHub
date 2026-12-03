"""The first start after an install or update (3.1.1): what ships and what the start loads.

Measured on fresh unzips of the portable with Kaspersky: Windows let the 5 MB StellarHub.exe (PyInstaller's archive
appended) start only after a 9-16 s scan; with the archive in StellarHub.pkg beside a 0.4 MB exe the process starts
in 0.2 s. Only what runs ships (no UCRT forwarders, no bz2/lzma, the translations as one file per language), the
installer's --warm reads every file the start opens, the tray icon draws one frame without importing all of Pillow's
formats, and the page's files no longer stop in Python on their way to WebView2."""
import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

os.environ["STELLARHUB_NO_DIALOGS"] = "1"
os.environ["STELLARHUB_NO_SPLASH"] = "1"

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SPEC = os.path.join(ROOT, "packaging", "StellarHub.spec")
I18N = os.path.join(ROOT, "stellarhub", "ui", "i18n")

from stellarhub import i18n, startup  # noqa: E402


def read(*p):
    with open(os.path.join(ROOT, *p), encoding="utf-8") as fh:
        return fh.read()


def spec_function(name):
    """A function defined in the spec, compiled on its own (the spec itself only runs inside PyInstaller)."""
    tree = ast.parse(read("packaging", "StellarHub.spec"))
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    ns = {}
    exec(compile(ast.Module(body=[node], type_ignores=[]), SPEC, "exec"), ns)
    return ns[name]


class TestSpec(unittest.TestCase):
    def test_the_code_archive_sits_beside_the_exe(self):
        s = read("packaging", "StellarHub.spec")
        self.assertRegex(s, r"\n    append_pkg=False,")
        exe = s[s.index("exe = EXE("):s.index("coll = COLLECT(")]
        self.assertIn("append_pkg=False", exe)  # in the EXE, not somewhere else

    def test_bz2_and_lzma_stay_out(self):
        s = read("packaging", "StellarHub.spec")
        excl = s[s.index("excludes=["):s.index("noarchive=")]
        for m in ("bz2", "_bz2", "lzma", "_lzma"):
            self.assertIn(f'"{m}"', excl)
        # and nothing StellarHub runs needs them
        for base, _dirs, files in os.walk(os.path.join(ROOT, "stellarhub")):
            for f in files:
                if f.endswith(".py"):
                    with open(os.path.join(base, f), encoding="utf-8") as fh:
                        src = fh.read()
                    self.assertIsNone(re.search(r"^\s*(import|from)\s+(bz2|lzma|tarfile)\b", src, re.M), f)

    def test_what_ships(self):
        ships = spec_function("_ships")
        keep = ["python313.dll", "VCRUNTIME140.dll", "libcrypto-3.dll", "PIL/_imaging.cp313-win_amd64.pyd",
                "stellarhub/ui/index.html", "stellarhub/ui/js/core.js", "stellarhub/ui/fonts/OFL.txt",
                "stellarhub/ui/i18n/_bundle/ru.json", "stellarhub/ui/i18n/_bundle/ru.py.json",
                "stellarhub\\ui\\i18n\\_bundle\\uk.json", "stellarhub/project_stats.json",
                "webview/lib/runtimes/win-x64/native/WebView2Loader.dll"]
        drop = ["api-ms-win-crt-runtime-l1-1-0.dll", "api-ms-win-core-file-l1-1-0.dll", "ucrtbase.dll",
                "stellarhub/ui/i18n/ru/common.json", "stellarhub\\ui\\i18n\\es\\remover.json",
                "stellarhub/ui/i18n/README.md"]
        for d in keep:
            self.assertTrue(ships(d), d)
        for d in drop:
            self.assertFalse(ships(d), d)

    def test_a_missing_bundle_stops_the_build(self):
        s = read("packaging", "StellarHub.spec")
        self.assertLess(s.index("build_bundles("), s.index("_missing = "))
        self.assertLess(s.index("raise SystemExit"), s.index("a = Analysis("))


class TestTranslationBundles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.ui = os.path.join(self.tmp, "ui")
        os.makedirs(os.path.join(self.ui, "js"))
        shutil.copy(os.path.join(ROOT, "stellarhub", "ui", "js", "i18n.js"), os.path.join(self.ui, "js"))
        shutil.copytree(I18N, os.path.join(self.ui, "i18n"), ignore=shutil.ignore_patterns("_bundle"))
        self.base = os.path.join(self.ui, "i18n")
        i18n.build_bundles(self.base)

    def test_the_bundle_gives_the_engine_the_same_text_as_the_area_files(self):
        for lang in i18n.CODES[1:]:
            with self.subTest(lang=lang):
                folder = i18n._read_folder(os.path.join(self.base, lang))
                self.assertGreater(len(folder), 1000)
                self.assertEqual(i18n._read_bundle(self.base, lang), folder)

    def test_the_page_bundle_is_the_areas_in_i18n_js_order(self):
        src = read("stellarhub", "ui", "js", "i18n.js")
        areas = re.findall(r"'([\w-]+)'", re.search(r"const AREAS = \[(.*?)\];", src, re.S).group(1))
        for lang in ("es", "ru", "uk"):
            merged = {}
            for a in areas:
                p = os.path.join(self.base, lang, a + ".json")
                if os.path.isfile(p):
                    with open(p, encoding="utf-8") as fh:
                        merged.update(json.load(fh))
            with open(os.path.join(self.base, "_bundle", lang + ".json"), encoding="utf-8") as fh:
                self.assertEqual(json.load(fh), merged)

    def test_a_changed_area_file_rewrites_both_bundles(self):
        p = os.path.join(self.base, "es", "common.json")
        with open(p, encoding="utf-8") as fh:
            d = json.load(fh)
        d["Open"] = "Abrir (prueba)"
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(d, fh, ensure_ascii=False)
        for f in os.listdir(os.path.join(self.base, "_bundle")):  # the bundles are older than the change
            q = os.path.join(self.base, "_bundle", f)
            past = os.path.getmtime(p) - 100
            os.utime(q, (past, past))
        self.assertGreaterEqual(i18n.build_bundles(self.base), 1)
        self.assertEqual(i18n._read_bundle(self.base, "es"), i18n._read_folder(os.path.join(self.base, "es")))
        self.assertEqual(i18n.build_bundles(self.base), 0)  # up to date now

    def test_the_installed_layout_reads_the_bundle(self):
        """The frozen app ships only _bundle: set_language reads it when the area folder is not there."""
        installed = os.path.join(self.tmp, "installed", "stellarhub", "ui", "i18n")
        shutil.copytree(os.path.join(self.base, "_bundle"), os.path.join(installed, "_bundle"))
        expect = i18n._read_folder(os.path.join(self.base, "ru"))
        old = (i18n._lang, i18n._dict)
        try:
            with mock.patch.object(i18n, "_ui_dir", return_value=installed):
                i18n._lang = None
                self.assertEqual(i18n.set_language("ru"), "ru")
                self.assertEqual(i18n._dict, expect)
                self.assertEqual(i18n.tr("Settings"), expect["Settings"])
                i18n._lang = None
                i18n.set_language("en")
                self.assertEqual(i18n._dict, {})
        finally:
            i18n._lang, i18n._dict = old

    def test_the_installed_program_prefers_its_bundle(self):
        """Even with area folders next to it (nothing should leave any, but the bundle is what the build made)."""
        base = self.base
        stale = os.path.join(base, "ru", "common.json")
        with open(stale, "w", encoding="utf-8") as fh:
            json.dump({"Settings": "stale"}, fh)
        old = (i18n._lang, i18n._dict)
        try:
            with mock.patch.object(i18n, "_ui_dir", return_value=base), mock.patch.object(sys, "frozen", True, create=True):
                i18n._lang = None
                i18n.set_language("ru")
                self.assertNotEqual(i18n.tr("Settings"), "stale")
                self.assertEqual(i18n._dict, i18n._read_bundle(base, "ru"))
        finally:
            i18n._lang, i18n._dict = old

    def test_the_source_still_reads_the_area_files(self):
        old = (i18n._lang, i18n._dict)
        try:
            with mock.patch.object(i18n, "_ui_dir", return_value=self.base), \
                    mock.patch.object(i18n, "_read_bundle", side_effect=AssertionError("bundle read")):
                i18n._lang = None
                i18n.set_language("fr")
                self.assertEqual(i18n._dict, i18n._read_folder(os.path.join(self.base, "fr")))
        finally:
            i18n._lang, i18n._dict = old


class TestWarm(unittest.TestCase):
    """--warm reads what the first start opens: every library loaded once, every other file of the program read."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        prog = self.prog = os.path.join(self.tmp, "StellarHub")
        files = {"StellarHub.exe": b"MZ", "StellarHub.pkg": b"PKG" * 1000, "_internal/python313.dll": b"MZ",
                 "_internal/base_library.zip": b"PK", "_internal/PIL/_imaging.pyd": b"MZ",
                 "_internal/stellarhub/ui/js/core.js": b"x", "Data/settings.json": b"{}",
                 "Data/big.log": b"z", "update/new/StellarHub.exe": b"MZ"}
        for rel, data in files.items():
            p = os.path.join(prog, *rel.split("/"))
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as fh:
                fh.write(data)

    def run_warm(self):
        loaded, opened = [], []
        k32 = types.SimpleNamespace(LoadLibraryExW=lambda p, h, f: loaded.append(os.path.relpath(p, self.prog)) or 1,
                                    FreeLibrary=lambda h: 1)
        fake_ct = types.SimpleNamespace(windll=types.SimpleNamespace(kernel32=k32), c_void_p=lambda x: x)
        real_open = open

        def spy_open(path, *a, **kw):
            opened.append(os.path.relpath(path, self.prog))
            return real_open(path, *a, **kw)
        with mock.patch.object(startup, "ctypes", fake_ct), mock.patch.object(startup.config, "FROZEN", True), \
                mock.patch.object(startup.paths, "program_dir", return_value=self.prog), \
                mock.patch("builtins.open", spy_open), mock.patch("builtins.print"):
            startup.warm()
        return sorted(loaded), sorted(opened)

    def test_libraries_loaded_and_the_rest_read(self):
        loaded, opened = self.run_warm()
        self.assertEqual(loaded, [os.path.join("_internal", "PIL", "_imaging.pyd"), os.path.join("_internal", "python313.dll")])
        for rel in ("StellarHub.pkg", "StellarHub.exe", os.path.join("_internal", "base_library.zip"),
                    os.path.join("_internal", "stellarhub", "ui", "js", "core.js")):
            self.assertIn(rel, opened)

    def test_a_portable_copys_data_and_update_are_left_alone(self):
        loaded, opened = self.run_warm()
        for rel in loaded + opened:
            self.assertFalse(rel.lower().startswith(("data", "update")), rel)

    def test_the_installer_runs_it_after_every_install_and_update(self):
        iss = read("packaging", "StellarHub.iss")
        self.assertIn("Exec(Exe, '--warm'", iss)
        self.assertRegex(iss, r'Parameters: "--warm";[^\n]*Check: IsSelfUpdate')


class TestTrayIcon(unittest.TestCase):
    def test_saving_the_icon_does_not_import_every_image_format(self):
        code = ("import os, sys, tempfile; sys.path.insert(0, sys.argv[1]); from stellarhub import tray;"
                "fd, p = tempfile.mkstemp(suffix='.ico'); os.close(fd); tray.save_ico(p, {16});"
                "g, t = int('PIL.PdfImagePlugin' in sys.modules), int('PIL.TiffImagePlugin' in sys.modules);"
                "from PIL import Image; print(len(Image.open(p).info.get('sizes', ())), g, t); os.remove(p)")
        r = subprocess.run([sys.executable, "-c", code, ROOT], capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.split(), ["1", "0", "0"])

    def test_the_tray_draws_only_the_size_windows_asks_for(self):
        src = read("stellarhub", "tray.py")
        self.assertIn("save_ico(path, {px})", src)


class FakeEvent:
    def __init__(self, n=0):
        self.items = [None] * n

    def __len__(self):
        return len(self.items)


class FakeDotnetEvent:
    def __init__(self):
        self.added, self.removed = [], []

    def __iadd__(self, f):
        self.added.append(f)
        return self

    def __isub__(self, f):
        self.removed.append(f)
        return self


class TestRequestEvents(unittest.TestCase):
    def setUp(self):
        core_mod = types.ModuleType("Microsoft.Web.WebView2.Core")
        core_mod.CoreWebView2WebResourceContext = types.SimpleNamespace(All="ALL")
        mods = {"Microsoft": types.ModuleType("Microsoft"), "Microsoft.Web": types.ModuleType("Microsoft.Web"),
                "Microsoft.Web.WebView2": types.ModuleType("Microsoft.Web.WebView2"),
                "Microsoft.Web.WebView2.Core": core_mod}
        p = mock.patch.dict(sys.modules, mods)
        p.start()
        self.addCleanup(p.stop)
        self.browser = types.SimpleNamespace(on_web_resource_request=object(), on_web_resource_response=object())
        self.init = FakeDotnetEvent()
        form = types.SimpleNamespace(browser=self.browser, webview=types.SimpleNamespace(CoreWebView2InitializationCompleted=self.init))
        self.window = types.SimpleNamespace(native=form, events=types.SimpleNamespace(request_sent=FakeEvent(), response_received=FakeEvent()))

    def core(self):
        c = types.SimpleNamespace(WebResourceRequested=FakeDotnetEvent(), WebResourceResponseReceived=FakeDotnetEvent(), filters=[])
        c.RemoveWebResourceRequestedFilter = lambda uri, ctx: c.filters.append((uri, ctx))
        return c

    def test_filter_and_handlers_come_off_once_webview2_is_ready(self):
        self.assertTrue(startup.skip_request_events(self.window))
        self.assertEqual(len(self.init.added), 1)
        core = self.core()
        self.init.added[0](types.SimpleNamespace(CoreWebView2=core), types.SimpleNamespace(IsSuccess=True))
        self.assertEqual(core.filters, [("*", "ALL")])
        self.assertEqual(core.WebResourceRequested.removed, [self.browser.on_web_resource_request])
        self.assertEqual(core.WebResourceResponseReceived.removed, [self.browser.on_web_resource_response])

    def test_a_failed_start_is_left_to_pywebview(self):
        startup.skip_request_events(self.window)
        core = self.core()
        self.init.added[0](types.SimpleNamespace(CoreWebView2=core), types.SimpleNamespace(IsSuccess=False))
        self.assertEqual(core.filters, [])

    def test_nothing_changes_when_someone_listens(self):
        self.window.events.request_sent = FakeEvent(1)
        self.assertFalse(startup.skip_request_events(self.window))
        self.assertEqual(self.init.added, [])

    def test_never_raises(self):
        self.window.native = None
        with mock.patch("builtins.print"):
            self.assertFalse(startup.skip_request_events(self.window))
            self.assertFalse(startup.skip_request_events(types.SimpleNamespace(native=object(), events=self.window.events)))

    def test_main_wires_it_before_the_window_shows(self):
        src = read("stellarhub", "app.py")
        self.assertRegex(src, r"window\.events\.before_show \+= lambda: startup\.skip_request_events\(window\)")
        self.assertLess(src.index("skip_request_events"), src.index("webview.start("))


if __name__ == "__main__":
    unittest.main()
