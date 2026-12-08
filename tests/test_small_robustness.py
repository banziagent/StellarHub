"""Small error paths: a stuck Task Scheduler, the driver rollback's error code, winget's progress numbers and a
settings file that is not an object. Nothing real is created, installed or changed."""
import json
import os
import shutil
import subprocess
import tempfile
import types
import unittest
from unittest import mock

from stellarhub import i18n, schtask
from stellarhub.engine import drivers as D
from stellarhub.engine import hangar as H
from stellarhub.engine import updater as U


class StuckTaskScheduler(unittest.TestCase):
    def test_create_gives_up_instead_of_waiting_forever(self):
        seen = {}

        def run(cmd, **kw):
            seen["timeout"] = kw.get("timeout")
            seen["xml"] = cmd[cmd.index("/xml") + 1]
            raise subprocess.TimeoutExpired(cmd, kw.get("timeout") or 0)
        with mock.patch.object(schtask.subprocess, "run", side_effect=run):
            self.assertFalse(schtask.create(r"StellarHubTest\never", "C:\\x.exe"))
        self.assertTrue(seen["timeout"])
        self.assertFalse(os.path.exists(seen["xml"]))  # the temp XML is still removed


    def test_the_task_is_for_the_tokens_account_not_the_environments(self):
        with mock.patch.dict(os.environ, {"USERDOMAIN": "EVIL", "USERNAME": "someone"}):
            user = schtask._user()
        self.assertNotEqual(user, "EVIL" + chr(92) + "someone")
        self.assertIn(chr(92), user)


class _FakeDll:
    """A setupapi/newdev stand-in: records each call; every function succeeds unless named in fail."""
    def __init__(self, log, fail=(), ret=None):
        self._log, self._fail, self._ret = log, set(fail), ret or {}

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)

        def fn(*args):
            self._log.append((name, args))
            if name in self._fail:
                return 0
            return self._ret.get(name, 1)
        fn.argtypes, fn.restype = None, None
        setattr(self, name, fn)
        return fn


class RollbackError(unittest.TestCase):
    def _run(self, fail=(), instance="PCI\\VEN_1&DEV_2\\3&ABC&0&08", err=0xE000020B):
        log = []
        dlls = {"setupapi": _FakeDll(log, fail, {"SetupDiCreateDeviceInfoList": 1234}), "newdev": _FakeDll(log, fail)}
        with mock.patch.object(D, "_need_admin", return_value=None), mock.patch.object(D.os.path, "isfile", return_value=True), \
                mock.patch.object(D, "_restore_point", return_value={"ok": True}), \
                mock.patch.object(D.ctypes, "WinDLL", side_effect=lambda name, **kw: dlls[name]) as windll, \
                mock.patch.object(D.ctypes, "get_last_error", return_value=err):
            r = D.rollback(types.SimpleNamespace(progress=lambda *a, **k: None), instance, "oem12.inf", "PCI\\VEN_1&DEV_2")
        return r, log, windll

    def test_the_error_is_the_one_windows_gave_for_the_call(self):
        r, log, windll = self._run(fail={"DiInstallDevice"})
        self.assertFalse(r["ok"])
        self.assertIn("0xE000020B", r["msg"])
        self.assertIn(mock.call("newdev", use_last_error=True), windll.call_args_list)
        self.assertIn(mock.call("setupapi", use_last_error=True), windll.call_args_list)

    def test_only_the_chosen_device_is_switched_not_every_identical_one(self):
        # UpdateDriverForPlugAndPlayDevices takes a hardware ID and installs on ALL devices that match it (Microsoft
        # docs): two identical devices would both be rolled back. Now: open that one instance, list the drivers of
        # that one INF, install on that one device.
        r, log, _ = self._run()
        self.assertTrue(r["ok"])
        names = [n for n, _a in log]
        self.assertNotIn("UpdateDriverForPlugAndPlayDevicesW", names)
        opened = [a for n, a in log if n == "SetupDiOpenDeviceInfoW"]
        self.assertEqual(opened[0][1], "PCI\\VEN_1&DEV_2\\3&ABC&0&08")
        params = [a for n, a in log if n == "SetupDiSetDeviceInstallParamsW"][0][2]._obj
        self.assertTrue(params.Flags & D._DI_ENUMSINGLEINF)
        self.assertEqual(params.DriverPath, os.path.join(D.INF_DIR, "oem12.inf"))
        self.assertLess(names.index("SetupDiBuildDriverInfoList"), names.index("DiInstallDevice"))
        self.assertEqual(names[-1], "SetupDiDestroyDeviceInfoList")  # the list is always freed

    def test_a_device_that_is_not_there_changes_nothing(self):
        r, log, _ = self._run(fail={"SetupDiOpenDeviceInfoW"}, err=0xE000020B)
        self.assertFalse(r["ok"])
        self.assertNotIn("DiInstallDevice", [n for n, _a in log])
        r, log, _ = self._run(instance="")
        self.assertFalse(r["ok"])
        self.assertEqual(log, [])

    def test_reinstalling_the_installed_driver_says_so_and_makes_a_restore_point(self):
        # (3.4, #45) the installed package itself, installed again on the device to repair it: the same path as a
        # rollback (one device, a restore point first), only the words change
        seen, steps = [], []
        log = []
        dlls = {"setupapi": _FakeDll(log, (), {"SetupDiCreateDeviceInfoList": 1234}), "newdev": _FakeDll(log)}
        with mock.patch.object(D, "_need_admin", return_value=None), mock.patch.object(D.os.path, "isfile", return_value=True), \
                mock.patch.object(D, "_restore_point", side_effect=lambda d: seen.append(d) or {"ok": True}), \
                mock.patch.object(D.ctypes, "WinDLL", side_effect=lambda name, **kw: dlls[name]):
            r = D.rollback(types.SimpleNamespace(progress=lambda p, text, **k: steps.append(text)), "PCI\\VEN_1&DEV_2\\3&A&0&08",
                           "oem41.inf", None, True)
        self.assertTrue(r["ok"])
        self.assertEqual(seen, ["StellarHub: before reinstalling a driver"])
        self.assertIn("Installing the driver again", steps)
        self.assertIn("DiInstallDevice", [n for n, _a in log])

    def test_the_setupapi_structures_have_the_windows_sizes(self):
        import ctypes
        if ctypes.sizeof(ctypes.c_void_p) == 8:  # sizes from the x64 SDK headers
            self.assertEqual(ctypes.sizeof(D._SP_DEVINSTALL_PARAMS_W), 0x248)
            self.assertEqual(ctypes.sizeof(D._SP_DRVINFO_DATA_V2_W), 0x620)
            self.assertEqual(ctypes.sizeof(D._SP_DEVINFO_DATA_P), 32)


class DriverBackupRestore(unittest.TestCase):
    def test_a_restore_point_comes_before_pnputil(self):
        order = []
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        with mock.patch.object(D, "_need_admin", return_value=None), \
                mock.patch.object(D, "_restore_point", side_effect=lambda d: order.append(("rp", d)) or {"ok": True}), \
                mock.patch.object(D, "run", side_effect=lambda cmd, **kw: order.append(("run", cmd[:2])) or (0, "Added driver packages: 3")):
            r = D.restore_backup(types.SimpleNamespace(progress=lambda *a, **k: None), folder)
        self.assertTrue(r["ok"])
        self.assertEqual(order[0], ("rp", "StellarHub: before reinstalling drivers from a backup"))
        self.assertEqual(order[1], ("run", ["pnputil", "/add-driver"]))
        self.assertEqual(r["restorePoint"], {"ok": True})


class WingetProgressNumbers(unittest.TestCase):
    def test_sizes_in_any_format_and_never_an_error(self):
        self.assertEqual(U.download_sizes("  1.50 MB / 3.00 MB"), (1.5, 3.0))
        self.assertEqual(U.download_sizes("1,5 MB / 3 MB"), (1.5, 3.0))
        self.assertEqual(U.download_sizes("1.234,5 KB / 2.048,0 KB"), U.download_sizes("1,234.5 KB / 2,048.0 KB"))
        self.assertEqual(U.download_sizes("512 KB / 1 GB"), (0.5, 1024.0))
        for odd in (". MB / 3 MB", "1.2.3 MB / 4 MB", "", None, "Downloading https://x/y.exe"):
            self.assertIsNone(U.download_sizes(odd), odd)

    def test_an_odd_progress_line_does_not_stop_reading_winget(self):
        lines = ["Downloading", "  1.2.3 MB / 4 MB", "  2.0 MB / 4.0 MB", "Successfully installed"]

        def stream(cmd, on_text=None, job=None, timeout=None, **kw):
            for ln in lines:
                on_text(ln)
            return 0, "\n".join(lines)
        reports = []
        job = types.SimpleNamespace(cancelled=False, log=lambda s: None)
        with mock.patch.object(U, "_stream", side_effect=stream), mock.patch.object(U, "_exe", return_value="winget"):
            r = U._winget_upgrade(job, {"wid": "A.B"}, lambda *a, **k: reports.append((a, k)))
        self.assertEqual(r[0], "done")
        self.assertIn((("down", 0.5), {"mb": 4.0}), reports)
        with mock.patch.object(H, "_runner", return_value=stream), mock.patch.object(H.U, "_exe", return_value="winget"):
            st, _msg, extra = H._install_one(job, {"id": "A.B"}, {}, lambda *a, **k: None)
        self.assertEqual((st, extra["mb"]), ("done", 4.0))


class WingetExitCodeDecides(unittest.TestCase):
    """winget prints "Successfully installed" for each dependency before the package itself; a package that then
    fails (non-zero exit code) is not installed."""
    LINES = ["Installing dependencies:", "Microsoft.VCRedist.2015+.x64", "Successfully installed",
             "Starting package install...", "Installer failed with exit code: 1603"]

    def _stream(self, code):
        def stream(cmd, on_text=None, job=None, timeout=None, **kw):
            for ln in self.LINES:
                on_text(ln)
            return code, "\n".join(self.LINES)
        return stream

    def test_a_failed_package_after_a_dependency_is_a_failure(self):
        job = types.SimpleNamespace(cancelled=False, log=lambda s: None)
        with mock.patch.object(U, "_stream", side_effect=self._stream(0x8A150101)), mock.patch.object(U, "_exe", return_value="winget"):
            r = U._winget_upgrade(job, {"wid": "A.B", "name": "A"}, lambda *a, **k: None)
        self.assertEqual(r[0], "fail")
        with mock.patch.object(H, "_runner", return_value=self._stream(0x8A150101)), mock.patch.object(H.U, "_exe", return_value="winget"):
            st, _msg, _extra = H._install_one(job, {"id": "A.B"}, {}, lambda *a, **k: None)
        self.assertEqual(st, "fail")

    def test_the_text_only_counts_without_a_code(self):
        self.assertTrue(U.succeeded(0, ""))
        self.assertFalse(U.succeeded(1, "Successfully installed"))
        self.assertTrue(U.succeeded(None, "Successfully installed"))
        self.assertFalse(U.succeeded(None, "Installer failed"))


class SettingsThatAreNotAnObject(unittest.TestCase):
    def test_the_language_still_resolves(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        p = os.path.join(d, "settings.json")
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(["not", "an", "object"], fh)
        env = {k: v for k, v in os.environ.items() if k != "STELLARHUB_LANG"}
        with mock.patch.object(i18n, "_lang", None), mock.patch.object(i18n, "_dict", {}), \
                mock.patch.dict(os.environ, env, clear=True), \
                mock.patch("stellarhub.paths.settings_file", return_value=p):
            self.assertIn(i18n.language(), i18n.CODES)


if __name__ == "__main__":
    unittest.main()
