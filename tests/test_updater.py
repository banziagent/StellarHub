"""Program Updater: winget table parsing, return codes and silent uninstall switches. They never run winget."""
import os
import unittest

from stellarhub.engine import updater as u
from stellarhub.engine.removal import programs as pm

TABLE_ES = (
    "Nombre        Id          Versión   Disponible  Origen\n"
    "------------------------------------------------------\n"
    "日本語アプリ  Foo.Bar     1.0       2.0         winget\n"
    "Plain App     Plain.App   Unknown   3.1         winget\n"
    "2 actualizaciones disponibles.\n"
)


class WingetTable(unittest.TestCase):
    def test_wide_characters_keep_columns_aligned(self):
        rows = u.parse_table(TABLE_ES)
        self.assertEqual([r["id"] for r in rows], ["Foo.Bar", "Plain.App"])
        self.assertEqual(rows[0]["name"], "日本語アプリ")
        self.assertEqual(rows[0]["available"], "2.0")
        self.assertEqual(rows[1]["version"], "Unknown")

    def test_summary_line_is_not_a_row(self):
        self.assertEqual(len(u.parse_table(TABLE_ES)), 2)


class WingetCodes(unittest.TestCase):
    def test_codes_match_the_official_meanings(self):
        # these four were mapped to the wrong meaning before (returnCodes.md in microsoft/winget-cli)
        self.assertIn("hash", u.WINGET_CODES["0x8A150011"])
        self.assertIn("administrator", u.WINGET_CODES["0x8A150056"])
        self.assertIn("cancelled", u.WINGET_CODES["0x8A15010C"])
        self.assertIn("sign-in", u.WINGET_CODES["0x8A150077"])

    def test_restart_codes_count_as_installed(self):
        self.assertEqual(u.WINGET_REBOOT_OK, {"0x8A150109", "0x8A15010B"})


class SilentSwitches(unittest.TestCase):
    def test_squirrel_uninstalls_silently(self):
        cmd, quiet = pm.uninstall_command({"kind": "squirrel", "uninstall": r'"C:\x\Update.exe" --uninstall'}, quiet=True)
        self.assertTrue(quiet)
        self.assertTrue(cmd.endswith("--uninstall -s"))
        self.assertTrue(pm.can_quiet({"kind": "squirrel"}))


if __name__ == "__main__":
    unittest.main()


class StreamEnds(unittest.TestCase):
    """winget can start an installer that leaves a process holding the output pipe (Foxit's update service):
    the read must end when the command ends, not when the pipe closes."""

    def test_returns_when_command_exits_even_if_a_child_keeps_the_pipe(self):
        import sys
        import time
        code = ("import subprocess,sys;print('Starting package install...',flush=True);"
                "subprocess.Popen([sys.executable,'-c','import time;time.sleep(25)']);print('Successfully installed',flush=True)")
        t = time.monotonic()
        rc, out = u._stream([sys.executable, "-c", code])
        self.assertLess(time.monotonic() - t, 10)
        self.assertEqual(rc, 0)
        self.assertIn("Successfully installed", out)

    def test_timeout_kills(self):
        import sys
        import time
        t = time.monotonic()
        u._stream([sys.executable, "-c", "import time;time.sleep(30)"], timeout=2)
        self.assertLess(time.monotonic() - t, 8)


class WingetLanguages(unittest.TestCase):
    """winget prints its table headers in the Windows display language."""

    def test_headers_in_other_languages(self):
        fr = ("Nom                      ID                 Version Disponible Source\n" + "-" * 70 + "\n"
              "Git                      Git.Git            2.50.0  2.51.0     winget\n2 mises à niveau disponibles.\n")
        de = fr.replace("Nom ", "Name").replace("Disponible", "Verfügbar ").replace("Source", "Quelle")
        zh = "名称  ID       版本    可用    源\n" + "-" * 40 + "\nGit   Git.Git  2.50.0  2.51.0  winget\n1 升级可用。\n"
        ru = "Имя   ИД       Версия  Доступно Источник\n" + "-" * 40 + "\nGit   Git.Git  2.50.0  2.51.0   winget\nДоступно обновлений: 1.\n"
        for text in (fr, de, zh, ru):
            rows = u.parse_table(text)
            self.assertEqual(len(rows), 1, text)
            self.assertEqual((rows[0]["name"], rows[0]["id"], rows[0]["available"], rows[0]["source"]), ("Git", "Git.Git", "2.51.0", "winget"))


class Defender(unittest.TestCase):
    """Defender's definitions update and its running mode, in any language. Nothing runs: the command is mocked."""

    class Job:
        cancelled = False

        def log(self, line):
            pass

    def update(self, code, out):
        from unittest import mock
        with mock.patch.object(u, "_stream", return_value=(code, out)):
            return u._defender_update(self.Job(), {}, lambda *a, **k: None)[0]

    def test_an_error_that_contains_ok_is_not_a_success(self):
        err = ("Update-MpSignature : Virus and spyware definitions update was completed with errors.\n"
               "    + CategoryInfo          : NotSpecified: (MSFT_MpSignature:ROOT\Microsoft\...MSFT_MpSignature) [Update-MpSignature], CimException\n"
               "    + FullyQualifiedErrorId : HRESULT 0x8050a004,Update-MpSignature\n"
               "At line:1 char:1 + Update-MpSignature -ErrorAction Stop; 'ok' (Invoke)\n")
        self.assertEqual(self.update(1, err), "fail")
        self.assertEqual(self.update(0, "ok\n"), "done")

    def test_running_mode_in_other_languages(self):
        for mode in ("Normal", "ejecución normal", "Normale", "EDR Block Mode", "Обычный режим"):
            self.assertTrue(u.defender_running(mode), mode)
        for mode in ("", None, "Passive Mode", "SxS Passive Mode", "Modo pasivo", "Modalità passiva", "Mode passif",
                     "Passiver Modus", "Not running", "No se está ejecutando", "Non in esecuzione",
                     "Пассивный режим", "Не выполняется", "Отключено", "Остановлено"):
            self.assertFalse(u.defender_running(mode), mode)


class PinnedApps(unittest.TestCase):
    """winget upgrade leaves pinned packages out unless asked: an app kept on its version vanished from Ignored and
    pinned at the next check and could never be unpinned. Nothing runs: winget is mocked."""

    def test_the_check_lists_pinned_packages(self):
        from unittest import mock
        with mock.patch.object(u, "_winget_ex", return_value=(0, "table")) as w:
            self.assertEqual(u._upgrade_list(None), (0, "table"))
        self.assertEqual(w.call_count, 1)
        self.assertIn("--include-pinned", w.call_args[0][0])

    def test_an_old_winget_is_asked_again_without_it(self):
        from unittest import mock
        answers = iter([(0x8A150002 - (1 << 32), "Argument not recognized: --include-pinned"), (0, "table")])
        with mock.patch.object(u, "_winget_ex", side_effect=lambda *a, **k: next(answers)) as w:
            self.assertEqual(u._upgrade_list(None), (0, "table"))
        self.assertEqual(w.call_count, 2)
        self.assertNotIn("--include-pinned", w.call_args[0][0])

    def test_stay_on_version_is_ok_only_when_winget_pinned_it(self):
        """pin() said ok whatever winget answered: the page said "stays on" and the next check, Update all or a
        scheduled run updated the app all the same."""
        from unittest import mock
        bad = 0x8A150002 - (1 << 32)
        with mock.patch.object(u, "_winget_ex", return_value=(bad, "Argument not recognized: pin\nError")), \
                mock.patch.object(u, "_pins", return_value={}):
            r = u.pin("Mozilla.Firefox")
        self.assertFalse(r["ok"])
        self.assertEqual(r["error"], "Error")
        with mock.patch.object(u, "_winget_ex", return_value=(0, "Pin added")):
            self.assertTrue(u.pin("Mozilla.Firefox")["ok"])
        with mock.patch.object(u, "_winget_ex", return_value=(bad, "A pin already exists")), \
                mock.patch.object(u, "_pins", return_value={"Mozilla.Firefox": "139.0"}):
            self.assertTrue(u.pin("Mozilla.Firefox")["ok"])          # already pinned: it is
        with mock.patch.object(u, "_winget_ex", return_value=None):
            self.assertFalse(u.pin("Mozilla.Firefox")["ok"])         # no winget

    def test_the_page_says_when_it_could_not_pin(self):
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "stellarhub", "ui", "js",
                               "modules", "updater.js"), encoding="utf-8") as fh:
            self.assertIn("r = await SH.engine(ID, 'pin', it.wid); if (r && r.ok === false) throw new Error(", fh.read())

    def test_pinned_items_stay_out_of_the_scheduled_updates(self):
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "stellarhub", "engine",
                               "autopilot.py"), encoding="utf-8") as fh:
            self.assertIn('if not i.get("pinned") and not i.get("optional")', fh.read())   # (test_autopilot_apps)


class WingetBusy(unittest.TestCase):
    """Program Updater runs several winget updates at once; one that Windows refuses because another installation is
    running waits and runs again, any other failure does not. Nothing runs: the command is mocked."""

    class Job:
        cancelled = False

        def log(self, line):
            pass

    def upgrade(self, codes, out=""):
        from unittest import mock
        calls = iter(codes)
        with mock.patch.object(u, "_exe", return_value="winget.exe"), \
                mock.patch.object(u, "_stream", side_effect=lambda *a, **k: (next(calls), out)) as st, \
                mock.patch.object(u, "_BUSY_WAIT", 0):
            r = u._winget_upgrade(self.Job(), {"wid": "Foo.Bar"}, lambda *a, **k: None)
        return r[0], st.call_count

    def test_busy_then_installed(self):
        self.assertEqual(self.upgrade([0x8A150102, 0x8A150102, 0]), ("done", 3))

    def test_other_failures_are_not_retried(self):
        self.assertEqual(self.upgrade([0x8A150101]), ("fail", 1))

    def test_gives_up_after_the_last_try(self):
        self.assertEqual(self.upgrade([0x8A150102] * u._BUSY_TRIES), ("fail", u._BUSY_TRIES))

    def test_the_wait_and_the_install_phase_reach_the_ui(self):
        """jobs.Job sends progress at most every 0.1 s: the start and end of a busy wait and the switch to installing
        must still be sent (they were dropped, so the row never said "Waiting for another installation to finish")."""
        from unittest import mock
        from stellarhub.engine import jobs
        sent = []
        self.addCleanup(jobs.set_emitter, jobs._emit)
        jobs.set_emitter(lambda ev, m: sent.append([dict(s) for s in m["data"].get("items", [])]))
        runs = iter([(0x8A150102, ["  ██  1.0 MB / 2.0 MB", "Another installation is already in progress."]),
                     (0, ["  ████  2.0 MB / 2.0 MB", "Starting package install...", "Successfully installed"])])

        def stream(cmd, on_text=None, job=None, **k):
            code, lines = next(runs)
            for ln in lines:
                on_text(ln)
            return code, "\n".join(lines)
        with mock.patch.object(u, "_exe", return_value="winget.exe"), mock.patch.object(u, "_stream", side_effect=stream), \
                mock.patch.object(u, "_BUSY_WAIT", 0):
            r = u.install(jobs.Job("t"), [{"kind": "winget", "wid": "Foo.Bar", "name": "Foo"}])
        self.assertEqual(r["items"][0]["st"], "done")
        seen = [(s[0]["st"], bool(s[0].get("wait"))) for s in sent if s]
        self.assertIn(("down", True), seen)
        self.assertIn(("inst", False), seen)
        self.assertLess(seen.index(("down", True)), seen.index(("inst", False)))

    def test_the_installers_own_busy_code_is_retried_too(self):
        # an installer whose manifest does not map MSI's 1618: winget says it failed and passes the code on
        self.assertEqual(self.upgrade([0x8A150006, 0x8A150006, 0], "Installer failed with exit code: 1618"), ("done", 3))
        self.assertEqual(self.upgrade([0x8A150006], "Installer failed with exit code: 1603")[1], 1)
