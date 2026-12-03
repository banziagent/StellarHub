"""Privacy > Protection, optimization round 1 (3.1.1): Windows' update list (Win32_QuickFixEngineering, 1-5 s) is
kept until Windows installs or removes an update (secstatus.updates / servicing_stamp), and Security Center,
Defender, the firewall and BitLocker are read at the same time. The answer is the same; anything unexpected still
falls back to the PowerShell script."""
import json
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

from stellarhub.engine import privacy, secstatus

WIN = os.name == "nt"
ROWS = [{"HotFixID": "KB1", "Description": "Update", "InstalledOn": "11/23/2026"},
        {"HotFixID": "KB2", "Description": "Security Update", "InstalledOn": "11/11/2026"}]
WANT = {"sec": {"kb": "KB2", "d": "2026-11-11T00:00:00.0000000"}, "any": {"kb": "KB1", "d": "2026-11-23T00:00:00.0000000"}}


class UpdatesCache(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="upd_")
        self.cache = os.path.join(self.d, "sub", "updates.json")

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def run_updates(self, stamp="1:a", now=1000.0):
        with mock.patch.object(secstatus.wmi, "query", return_value=ROWS) as q, \
                mock.patch.object(secstatus, "servicing_stamp", side_effect=stamp if isinstance(stamp, type) else None,
                                  return_value=stamp):
            got = secstatus.updates(self.cache, now=now)
        return got, q.call_count

    def test_kept_until_servicing_changes(self):
        self.assertEqual(self.run_updates(), (WANT, 1))
        self.assertEqual(self.run_updates(now=1500.0), (WANT, 0))           # same stamp: WMI isn't asked
        self.assertEqual(self.run_updates(stamp="1:b", now=1600.0), (WANT, 1))   # an update installed or removed
        self.assertEqual(self.run_updates(stamp="1:b", now=1700.0), (WANT, 0))

    def test_read_again_after_three_days(self):
        self.run_updates(now=1000.0)
        self.assertEqual(self.run_updates(now=1000.0 + 3 * 86400 - 1)[1], 0)
        self.assertEqual(self.run_updates(now=1000.0 + 3 * 86400 + 1)[1], 1)
        self.assertEqual(self.run_updates(now=10.0)[1], 1)                  # a clock set back: not trusted

    def test_no_stamp_no_cache(self):
        for _ in range(2):
            self.assertEqual(self.run_updates(stamp=OSError), (WANT, 1))
        self.assertFalse(os.path.exists(self.cache))

    def test_broken_cache_file(self):
        os.makedirs(os.path.dirname(self.cache))
        for text in ("{not json", "[]", json.dumps({"stamp": "1:a", "t": 1000.0, "data": "x"})):
            with open(self.cache, "w", encoding="utf-8") as fh:
                fh.write(text)
            self.assertEqual(self.run_updates(), (WANT, 1))

    def test_wmi_failure_still_reaches_the_caller(self):
        with mock.patch.object(secstatus.wmi, "query", side_effect=secstatus.wmi.WmiError("x")), \
                mock.patch.object(secstatus, "servicing_stamp", return_value="1:a"):
            with self.assertRaises(secstatus.wmi.WmiError):     # privacy then runs the PowerShell script
                secstatus.updates(self.cache)

    def test_qfe_with_and_without_cache(self):
        with mock.patch.object(secstatus.wmi, "query", return_value=ROWS), \
                mock.patch.object(secstatus, "servicing_stamp", return_value="1:a"), \
                mock.patch.object(secstatus, "_tpm", return_value=[{"n": "TPM 2.0", "st": "OK"}]):
            a = secstatus.qfe()
            b = secstatus.qfe(cache=self.cache)
            c = secstatus.qfe(cache=self.cache)
        self.assertEqual(a, {**WANT, "tpm": [{"n": "TPM 2.0", "st": "OK"}]})
        self.assertEqual(a, b)
        self.assertEqual(a, c)

    def test_privacy_keeps_it_per_user(self):
        with mock.patch.object(privacy, "DATA", self.d), mock.patch.object(secstatus, "qfe", return_value={"x": 1}) as q:
            self.assertEqual(privacy._native_or_ps("qfe", privacy._QFE_PS), {"x": 1})
        self.assertTrue(q.call_args.kwargs["cache"].startswith(self.d))
        self.assertRegex(os.path.basename(q.call_args.kwargs["cache"]), r"^updates-.+\.json$")

    @unittest.skipUnless(WIN, "Windows")
    def test_real_stamp_is_stable_and_cheap(self):
        try:
            a = secstatus.servicing_stamp()
        except OSError:
            self.skipTest("servicing keys not readable")
        t = time.perf_counter()
        b = secstatus.servicing_stamp()
        self.assertEqual(a, b)
        self.assertRegex(a, r"^1:[0-9a-f]{40}$")
        self.assertLess(time.perf_counter() - t, 1.0)


class Sc2AtOnce(unittest.TestCase):
    def fakes(self, fw_error=None):
        rows = {"AntiVirusProduct": [{"displayName": "AV", "productState": 266240, "pathToSignedProductExe": "x.exe"}],
                "FirewallProduct": [{"displayName": "FW", "productState": 266240}],
                "MSFT_NetFirewallProfile": [{"Name": "Public", "Enabled": 1, "DefaultInboundAction": 4}]}

        def rows_of(ns, cls, props):
            if fw_error and cls == "MSFT_NetFirewallProfile":
                raise fw_error
            return rows[cls]
        return [mock.patch.object(secstatus.wmi, "_dotnet"), mock.patch.object(secstatus, "_rows", side_effect=rows_of),
                mock.patch.object(secstatus, "_mp", return_value={"mode": "Normal"}),
                mock.patch.object(secstatus, "bitlocker", return_value=2)]

    def test_same_answer(self):
        ps = self.fakes()
        for p in ps:
            p.start()
        try:
            got = secstatus.sc2()
        finally:
            for p in ps:
                p.stop()
        self.assertEqual(got, {"mp": {"mode": "Normal"}, "av": [{"n": "AV", "s": 266240, "p": "x.exe"}],
                               "fwp": [{"n": "FW", "s": 266240}], "fw": [{"n": "Public", "on": True, "inb": "Block"}],
                               "bl": 2})

    def test_an_unexpected_error_still_falls_back(self):
        ps = self.fakes(fw_error=RuntimeError("x"))
        for p in ps:
            p.start()
        try:
            with mock.patch.object(privacy, "ps_json", return_value={"ps": 1}) as pj:
                self.assertEqual(privacy._native_or_ps("sc2", privacy._SC2_PS), {"ps": 1})
        finally:
            for p in ps:
                p.stop()
        self.assertEqual(pj.call_args.args[0], privacy._SC2_PS)

    def test_bitlocker_error_is_the_scripts_catch(self):
        with mock.patch.object(secstatus, "bitlocker", side_effect=OSError):
            self.assertIsNone(secstatus._bl())


if __name__ == "__main__":
    unittest.main()
