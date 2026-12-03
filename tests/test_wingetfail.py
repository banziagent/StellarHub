"""Why a winget install or update failed, in plain words (stellarhub/engine/wingetfail.py, used by Program Updater and
App Hangar): winget's return codes and the installer's exit codes, the installer's log (a trimmed copy of a real MSI
log, tests/fixtures/winget_msi_1603_foxit.log: Foxit PDF Editor's update that failed with 1603 while its PDF printer
was set up, with its update service holding a file), the safety rules for "Close X and retry" and the translations.
Nothing here runs winget, installs anything or closes a process."""
import json
import os
import re
import shutil
import tempfile
import unittest

from stellarhub import i18n
from stellarhub.engine import hangar as h
from stellarhub.engine import updater as u
from stellarhub.engine import wingetfail as w

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURE = os.path.join(ROOT, "tests", "fixtures", "winget_msi_1603_foxit.log")
MSI_FAILED = 0x8A150049 - (1 << 32)   # winget's exit code as the process returns it (a negative int)
LOG_LINE = "Installer log is available at: {}"
LOG_LINE_ES = "El registro del instalador está disponible en: {}"


def any_log(_path):
    return True


class English(unittest.TestCase):
    def setUp(self):
        self._lang = i18n.language()
        i18n.set_language("en")

    def tearDown(self):
        i18n.set_language(self._lang)


class Codes(English):
    def test_the_table_follows_the_official_list(self):
        for code in w.WINGET_CODES:
            self.assertRegex(code, r"^0x8A15[0-9A-F]{4}$|^0x80073D02$")
        # the meanings returnCodes.md gives them
        self.assertIn("download", w.WINGET_CODES["0x8A150008"])            # DOWNLOAD_FAILED
        self.assertIn("administrator", w.WINGET_CODES["0x8A150019"])       # COMMAND_REQUIRES_ADMIN
        self.assertIn("policies", w.WINGET_CODES["0x8A15003A"])            # BLOCKED_BY_POLICY
        self.assertIn("policies", w.WINGET_CODES["0x8A15010F"])            # INSTALL_BLOCKED_BY_POLICY
        self.assertIn("Another installation", w.WINGET_CODES["0x8A150102"])
        self.assertIn("disk space", w.WINGET_CODES["0x8A150105"])
        self.assertIn("hash", w.WINGET_CODES["0x8A150011"])
        self.assertIn("cancelled", w.WINGET_CODES["0x8A15010C"])
        self.assertIn("0x8A150049", w.INSTALLER_FAILED)                     # MSI_INSTALL_FAILED: the log says more
        self.assertIs(u.WINGET_CODES, w.WINGET_CODES)                       # one table for both modules

    def test_hexcode(self):
        self.assertEqual(w.hexcode(MSI_FAILED), "0x8A150049")
        self.assertEqual(w.hexcode(None), "?")

    def test_winget_codes_become_sentences(self):
        for code, words in ((0x8A150102, "Another installation is running"), (0x8A15010F, "policies"),
                            (0x8A150008, "download failed"), (0x8A150105, "disk space"), (0x8A150014, "can't find"),
                            (0x8A150101, "close it")):
            info = w.describe(code - (1 << 32), "", "App")
            self.assertIn(words, info["text"], hex(code))
            self.assertNotIn("0x", info["text"])
        self.assertFalse(w.describe(0x8A150102 - (1 << 32), "", "App")["interactive"])  # opening it would not help

    def test_installer_exit_codes_winget_passed_through(self):
        def say(n, code=0x8A150006):
            return w.describe(code - (1 << 32), f"Starting package install...\nInstaller failed with exit code: {n}", "App")
        self.assertIn("Another installation is running", say(1618)["text"])
        self.assertIn("policies", say(1625)["text"])
        self.assertIn("Another version", say(1638)["text"])
        self.assertIn("cancelled", say(1602)["text"])
        self.assertFalse(say(1618)["interactive"])
        self.assertEqual(say(1603)["icode"], 1603)
        self.assertIn("App's own installer failed and undid the changes", say(1603)["text"])
        self.assertTrue(say(1603)["interactive"])
        r = say(3010)
        self.assertTrue(r["reboot"])                                       # installed: a restart finishes it
        self.assertIn("Restart the PC", r["msg"])

    def test_an_unknown_failure_offers_the_installer(self):
        r = w.describe(0x8A150006 - (1 << 32), "Installer failed with exit code: 5", "Some App")
        self.assertEqual(r["msg"], "Some App's own installer stopped with an error.")
        self.assertEqual(r["hint"], "Try again, or open the installer to see what it says.")
        self.assertTrue(r["interactive"])
        store = w.describe(0x8A150006 - (1 << 32), "", "Store App", interactive_ok=False)
        self.assertFalse(store["interactive"])

    def test_no_name_still_reads_well(self):
        self.assertTrue(w.describe(MSI_FAILED, "", "")["msg"].startswith("The app's own installer"))


class Output(unittest.TestCase):
    def test_exit_code_and_log_in_english_spanish_and_russian(self):
        p = r"C:\Users\user\AppData\Local\Packages\Microsoft.DesktopAppInstaller_8wekyb3d8bbwe\LocalState\DiagOutputDir\Foxit PDF.log"
        en = w.parse_output("Found Foxit [Foxit.X] Version 1.0\n  ██████  12.0 MB / 12.0 MB\nInstaller failed with exit code: 1603\n"
                            + LOG_LINE.format(p))
        self.assertEqual(en, {"log": p, "icode": 1603})
        es = w.parse_output("El instalador falló con el código de salida: 1603\r\n" + LOG_LINE_ES.format(p) + "\r\n")
        self.assertEqual(es, {"log": p, "icode": 1603})
        ru = w.parse_output("Сбой установщика с кодом выхода: 1603\r\n" + LOG_LINE.format(p) + "\r\n")
        self.assertEqual(ru, {"log": p, "icode": 1603})
        self.assertEqual(w.parse_output("Installer failed with exit code: 0x80070005")["icode"], 0x80070005 - (1 << 32))
        self.assertEqual(w.parse_output("Successfully verified installer hash"), {"log": None, "icode": None})


class MsiLog(unittest.TestCase):
    def test_the_real_foxit_log(self):
        r = w.parse_msi_log(w.read_log(FIXTURE))
        self.assertEqual(r["product"], "Foxit PDF Editor")
        self.assertEqual(r["action"], "InstallPDFPrinterWin8")             # not a step "translated to success"
        self.assertEqual(r["held"], [{"name": "FoxitPDFEditorUpdateService", "pid": 5400}])  # English and Spanish line: once
        self.assertTrue(r["failed"])
        self.assertEqual(w.step_kind(r["action"]), "pdfprinter")

    def test_a_verbose_log(self):
        text = "\n".join([
            "MSI (s) (10:20) [10:00:00:000]: Product: Some App -- Error 1925. You must be an administrator.",
            "Action ended 10:00:01: CostFinalize. Return value 1.",
            "RESTART MANAGER: Detected that application with id 812, friendly name 'Some App Helper', of type 'Service' and status 1 holds file[s] in use.",
            "Action ended 10:00:05: CA_InstallSomeDriver. Return value 3.",
            "Action ended 10:00:06: INSTALL. Return value 3.",
            "La acción terminó a las 10:00:07: INSTALL. Valor devuelto 3.",
        ])
        r = w.parse_msi_log(text)
        self.assertEqual(r["action"], "CA_InstallSomeDriver")
        self.assertEqual(r["held"], [{"name": "Some App Helper", "pid": 812}])
        self.assertIn(1925, r["errors"])
        self.assertEqual(w.step_kind("CA_InstallSomeDriver"), "driver")
        self.assertEqual(w.step_kind("StartFooSvc"), "service")
        self.assertEqual(w.step_kind("Install_VCRedist_x64"), "component")
        self.assertEqual(w.step_kind("CopyKeyFile"), "other")

    def test_encodings_and_a_huge_log(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        lines = ["Action ended 10:00:05: CA_Foo. Return value 1."] * 4000 + [
            "MSI (s) (1:2) [3:4:5:6]: Product: Big App -- Installation failed."]
        for enc, bom in (("utf-16-le", b"\xff\xfe"), ("utf-8", b""), ("cp1252", b"")):
            p = os.path.join(d, enc + ".log")
            with open(p, "wb") as fh:
                fh.write(bom + ("\r\n".join(lines) + "\r\nCaf\u00e9\r\n").encode(enc))
            self.assertEqual(w.parse_msi_log(w.read_log(p))["product"], "Big App", enc)
            # only the start and the end of a log bigger than the limit are read: the summary at the end still is
            self.assertEqual(w.parse_msi_log(w.read_log(p, limit=40000))["product"], "Big App", enc)
        self.assertEqual(w.read_log(os.path.join(d, "missing.log")), "")


class Describe(English):
    def foxit(self, code=MSI_FAILED, name="Foxit PDF Editor"):
        out = ("Found Foxit PDF Editor [Foxit.PhantomPDF.Subscription.MSI] Version 2026.2.1.39815\n"
               "Starting package install...\nInstaller failed with exit code: 1603\n" + LOG_LINE.format(FIXTURE))
        return w.describe(code, out, name, log_ok=any_log)

    def test_the_foxit_failure_in_plain_words(self):
        r = self.foxit()
        self.assertEqual(r["msg"], "Foxit PDF Editor's own installer failed while setting up its PDF printer and undid the changes.")
        self.assertEqual(r["hint"], "Close Foxit PDF Editor and FoxitPDFEditorUpdateService, then try again. "
                                    "Restarting the PC can also help.")
        self.assertEqual(r["text"], r["msg"] + " " + r["hint"])
        self.assertNotIn(":\\", r["text"])                                  # never the log's path in the row
        self.assertNotIn("0x", r["text"])
        self.assertEqual((r["code"], r["icode"], r["step"], r["held"], r["log"]),
                         ("0x8A150049", 1603, "InstallPDFPrinterWin8", ["FoxitPDFEditorUpdateService"], FIXTURE))
        self.assertTrue(r["interactive"])
        json.dumps(r)                                                       # goes to the page as is

    def test_the_foxit_failure_in_spanish(self):
        i18n.set_language("es")
        r = self.foxit()
        self.assertEqual(r["text"], "El propio instalador de Foxit PDF Editor falló al configurar su impresora PDF y deshizo "
                                    "los cambios. Cierra Foxit PDF Editor y FoxitPDFEditorUpdateService y vuelve a intentarlo. "
                                    "Reiniciar el PC también puede ayudar.")

    def test_the_log_names_the_app_when_the_queue_does_not(self):
        self.assertTrue(self.foxit(name="")["msg"].startswith("Foxit PDF Editor's own installer"))

    def test_a_log_outside_wingets_folders_is_not_read(self):
        out = "Installer failed with exit code: 1603\n" + LOG_LINE.format(FIXTURE)
        r = w.describe(MSI_FAILED, out, "Foxit PDF Editor", log_ok=lambda p: False)
        self.assertIsNone(r["log"])
        self.assertEqual(r["held"], [])
        self.assertEqual(r["msg"], "Foxit PDF Editor's own installer failed and undid the changes.")

    def test_log_errors(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        p = os.path.join(d, "a.log")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("MSI (s) [1]: Error 1925. You must be an administrator to install this.\n")
        r = w.describe(MSI_FAILED, "Installer failed with exit code: 1603\n" + LOG_LINE.format(p), "App", log_ok=any_log)
        self.assertEqual(r["msg"], "App's installer needs administrator rights.")
        self.assertEqual(r["hint"], "Open StellarHub as administrator and try again.")
        self.assertFalse(r["interactive"])


class Modules(English):
    """The queues get the sentence and the details (App Hangar's runs on a fake winget)."""
    def setUp(self):
        super().setUp()
        self.dir = tempfile.mkdtemp(prefix="wingetfail_")
        self._env = os.environ.get("STELLARHUB_HANGAR_DATA")
        os.environ["STELLARHUB_HANGAR_DATA"] = self.dir
        self._ok = w.allowed_log
        w.allowed_log = any_log

    def tearDown(self):
        w.allowed_log = self._ok
        h.RUNNER = None
        if self._env is None:
            os.environ.pop("STELLARHUB_HANGAR_DATA", None)
        else:
            os.environ["STELLARHUB_HANGAR_DATA"] = self._env
        shutil.rmtree(self.dir, ignore_errors=True)
        super().tearDown()

    def test_app_hangar_row_and_history(self):
        cmds = []

        def run(cmd, on_text=None, job=None, timeout=None):
            cmds.append(cmd)
            lines = ["Starting package install...", "Installer failed with exit code: 1603", LOG_LINE.format(FIXTURE)]
            return MSI_FAILED, "\n".join(lines)
        h.RUNNER = run

        class Job:
            cancelled = False
            data = {}

            def progress(self, *a, **k):
                pass

            def log(self, s):
                pass
        r = h.install(Job(), [{"id": "Foxit.PhantomPDF.Subscription.MSI", "name": "Foxit PDF Editor"}], {"run": "r"})
        it = r["items"][0]
        self.assertEqual(it["st"], "fail")
        self.assertTrue(it["msg"].startswith("Foxit PDF Editor's own installer failed while setting up its PDF printer"))
        self.assertEqual(it["info"]["held"], ["FoxitPDFEditorUpdateService"])
        self.assertNotIn("--interactive", cmds[0])
        self.assertEqual(h.history()[0]["items"][0]["msg"], it["msg"])
        h.install(Job(), [{"id": "Foxit.PhantomPDF.Subscription.MSI", "name": "Foxit PDF Editor"}], {"interactive": True})
        self.assertIn("--interactive", cmds[1])                            # "Open the installer"
        self.assertNotIn("--silent", cmds[1])


class CloseRules(unittest.TestCase):
    HELD = [{"name": "FoxitPDFEditorUpdateService", "pid": 5400}]

    def ok(self, **proc):
        p = {"pid": 7000, "name": "FoxitPDFEditorUpdateService.exe",
             "exe": r"C:\Program Files\Common Files\Foxit\Foxit PDF Editor\FoxitPDFEditorUpdateService.exe", "created": 100.0}
        p.update(proc)
        return w.closable(p, self.HELD, own_pids={1234}, sys_root=r"C:\Windows",
                          self_dirs=[r"C:\Program Files\StellarHub"], log_time=200.0)

    def test_only_what_the_log_named(self):
        self.assertTrue(self.ok())
        self.assertFalse(self.ok(name="FoxitPDFEditor.exe"))               # not in the log
        self.assertTrue(self.ok(name="Other.exe", pid=5400))               # the pid the log gave, running since then
        self.assertFalse(self.ok(name="Other.exe", pid=5400, created=300.0))  # a new process that reused the pid

    def test_never_windows_security_or_stellarhub(self):
        self.assertFalse(self.ok(exe=r"C:\Windows\System32\FoxitPDFEditorUpdateService.exe"))
        self.assertFalse(self.ok(exe=""))                                   # Windows hides its path: not ours to close
        self.assertFalse(self.ok(pid=1234))                                 # StellarHub itself
        self.assertFalse(self.ok(pid=4))
        self.assertFalse(self.ok(exe=r"C:\Program Files\StellarHub\FoxitPDFEditorUpdateService.exe"))
        for name in ("MsMpEng.exe", "lsass.exe", "svchost.exe", "explorer.exe", "msiexec.exe", "avp.exe"):
            held = [{"name": os.path.splitext(name)[0], "pid": 1}]
            proc = {"pid": 9, "name": name, "exe": os.path.join("D:\\", "Tools", name), "created": 1.0}
            self.assertFalse(w.closable(proc, held, sys_root=r"C:\Windows", log_time=2.0), name)

    def test_logs_only_from_wingets_folders(self):
        d = tempfile.mkdtemp()                                              # the temp folder is one of them
        self.addCleanup(shutil.rmtree, d, True)
        p = os.path.join(d, "x.log")
        with open(p, "w") as fh:
            fh.write("x")
        self.assertTrue(w.allowed_log(p))
        self.assertFalse(w.allowed_log(FIXTURE))                           # inside the repository: not winget's
        self.assertFalse(w.allowed_log(os.path.join(d, "x.exe")))
        self.assertFalse(w.allowed_log(os.path.join(d, "missing.log")))
        self.assertFalse(w.allowed_log(None))
        self.assertFalse(w.open_log(FIXTURE))
        self.assertEqual(w.close_held(FIXTURE, ["FoxitPDFEditorUpdateService"])["closed"], [])

    def test_the_page_can_call_them(self):
        for m in (u, h):
            self.assertTrue({"open_log", "close_held"} <= m.EXPORTS)


class Translations(unittest.TestCase):
    def test_every_sentence_in_every_language(self):
        ui = os.path.join(ROOT, "stellarhub", "ui", "i18n")
        ph = lambda s: sorted(set(re.findall(r"\{(\w+)\}", s)))
        for lang in ("es", "pt", "it", "fr", "zh", "ja", "ru", "uk"):
            d = {}
            for f in os.listdir(os.path.join(ui, lang)):
                if f.endswith(".json"):
                    with open(os.path.join(ui, lang, f), encoding="utf-8") as fh:
                        d.update(json.load(fh))
            missing = [k for k in w.ALL_TEXT if not d.get(k)]
            self.assertEqual(missing, [], lang)
            self.assertEqual([k for k in w.ALL_TEXT if ph(k) != ph(d[k])], [], lang)


if __name__ == "__main__":
    unittest.main()
