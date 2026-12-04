"""Readings that used to start PowerShell, now taken inside the process (Live Monitor's Disks and Health, the startup
list's Store apps, Privacy > Protection): the same rows the scripts give, written the same way (enum names, dates,
Sort-Object's order of equal dates, Get-WinEvent's time window), and the script again whenever the new way fails.
The comparisons with PowerShell itself run on Windows only."""
import datetime
import os
import re
import subprocess
import unittest
from unittest import mock

from stellarhub.engine import monitor, optimizer, privacy, secstatus

WIN = os.name == "nt"


def _ps(script, timeout=120):
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=timeout, creationflags=0x08000000)
    except (OSError, subprocess.TimeoutExpired):
        raise unittest.SkipTest("no PowerShell")
    return r.stdout


class SortObject(unittest.TestCase):
    """Windows PowerShell 5.1's Sort-Object is .NET's unstable DepthLimitedQuickSort: these orders are what
    powershell.exe printed for the same keys (index lists), and for the 8 updates of the owner's PC."""

    def order(self, keys, desc):
        items = [(i + 1, k) for i, k in enumerate(keys)]
        sign = -1 if desc else 1
        secstatus.net_sort(items, lambda a, b: sign * ((a[1] > b[1]) - (a[1] < b[1])))
        return [i for i, _ in items]

    def test_orders_powershell_printed(self):
        k8 = [2, 1, 1, 1, 2, 1, 3, 3]
        self.assertEqual(self.order(k8, True), [7, 8, 5, 1, 2, 4, 3, 6])
        self.assertEqual(self.order(k8, False), [3, 6, 4, 2, 5, 1, 8, 7])
        self.assertEqual(self.order([i % 3 for i in range(1, 21)], True),
                         [8, 17, 11, 14, 5, 2, 20, 19, 13, 16, 1, 4, 10, 7, 18, 3, 6, 9, 15, 12])

    def test_newest_update_with_equal_dates(self):
        rows = [{"HotFixID": k, "Description": d, "InstalledOn": t} for k, d, t in (
            ("KB5127694", "Update", "11/23/2026"), ("KB5050575", "Update", "10/1/2026"), ("KB5054156", "Update", "10/1/2026"),
            ("KB5054273", "Update", "10/1/2026"), ("KB5121794", "Update", "11/23/2026"), ("KB5128942", "Update", "10/1/2026"),
            ("KB5132061", "Security Update", "11/11/2026"), ("KB5132688", "Security Update", "11/11/2026"),
            ("KB0000001", "Update", ""))]
        with mock.patch.object(secstatus.wmi, "query", return_value=rows), mock.patch.object(secstatus, "_tpm", return_value=[]):
            got = secstatus.qfe()
        self.assertEqual(got, {"sec": {"kb": "KB5132061", "d": "2026-11-11T00:00:00.0000000"},
                               "any": {"kb": "KB5121794", "d": "2026-11-23T00:00:00.0000000"}, "tpm": []})

    def test_sorted_for_real(self):
        import random
        rnd = random.Random(5)
        for n in (0, 1, 2, 3, 17, 200):
            keys = [rnd.randrange(6) for _ in range(n)]
            self.assertEqual([keys[i - 1] for i in self.order(keys, True)], sorted(keys, reverse=True))


class Formats(unittest.TestCase):
    def test_dates_as_dotnet_writes_them(self):
        self.assertEqual(secstatus.dt_o(secstatus.qfe_date("1/2/2026")), "2026-01-02T00:00:00.0000000")
        self.assertEqual(secstatus.qfe_date("11/23/2026 3:04:05 PM"), datetime.datetime(2026, 11, 23, 15, 4, 5))
        self.assertIsNone(secstatus.qfe_date(""))
        with self.assertRaises(ValueError):
            secstatus.qfe_date("23.11.2026")
        o = secstatus.cim_o("20261202000354.270801+060")
        self.assertRegex(o, r"^2026-12-0[12]T\d\d:03:54\.2708010[+-]\d\d:\d\d$")
        self.assertIsNone(secstatus.cim_o(None))
        ft = 134406399900747788
        self.assertRegex(monitor._filetime_iso(ft), r"^2026-12-0[12]T\d\d:06:30\.0747788[+-]\d\d:\d\d$")

    def test_storage_names_as_the_type_data_shows_them(self):
        self.assertEqual(monitor._op_status([2]), "OK")
        self.assertEqual(monitor._op_status([2, 53285, 999]), "Unknown OK Threshold Exceeded")
        self.assertEqual(monitor._op_status(None), "")
        self.assertEqual(monitor._partition_type(None, "{EBD0A0A2-B9E5-4433-87C0-68B6B72699C7}"), "Basic")
        self.assertEqual(monitor._partition_type(7, None), "IFS")
        self.assertEqual(monitor._partition_type(0, "{e3c9e316-0b5c-4db8-817d-f92df00215ae}"), "Reserved")

    def test_event_window_is_the_last_7_days(self):
        import datetime
        x = monitor._events_xpath()
        m = re.search(r"@SystemTime>='(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)\.000Z'", x)
        self.assertTrue(m, x)
        start = datetime.datetime.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S").replace(tzinfo=datetime.timezone.utc)
        age = datetime.datetime.now(datetime.timezone.utc) - start
        self.assertLess(abs(age - datetime.timedelta(days=7)), datetime.timedelta(minutes=1), x)   # 24-hour clock
        self.assertIn("((System/Level=1) or (System/Level=2))", x)


class Fallbacks(unittest.TestCase):
    def test_disks(self):
        with mock.patch.object(monitor, "_phys_wmi", side_effect=OSError), mock.patch.object(monitor, "_vols_wmi", side_effect=OSError), \
                mock.patch.object(monitor, "_trim_reg", side_effect=OSError), mock.patch.object(monitor, "_trim_fsutil", return_value=True), \
                mock.patch.object(monitor, "ps_json", return_value=[]) as pj:
            d = monitor.disks()
        scripts = [c.args[0] for c in pj.call_args_list]
        self.assertIn(monitor._PHYS_PS, scripts)
        self.assertIn(monitor._VOLS_PS, scripts)
        self.assertTrue(d["trim"])

    def test_events(self):
        from stellarhub.engine import wevt
        with mock.patch.object(wevt, "events", side_effect=OSError), mock.patch.object(monitor, "ps_json", return_value=["x"]) as pj:
            self.assertEqual(monitor._events(), ["x"])
        self.assertEqual(pj.call_args.args[0], monitor._EVENTS_PS)

    def test_store_apps(self):
        from stellarhub.engine import appx
        with mock.patch.object(appx, "main_packages", side_effect=OSError), mock.patch.object(optimizer, "ps_json", return_value=["p"]) as pj:
            self.assertEqual(optimizer._main_packages(), ["p"])
        self.assertIn("Get-AppxPackage -PackageTypeFilter Main", pj.call_args.args[0])

    def test_protection(self):
        with mock.patch.object(secstatus, "qfe", side_effect=ImportError), mock.patch.object(privacy, "ps_json", return_value={"q": 1}) as pj:
            self.assertEqual(privacy._native_or_ps("qfe", privacy._QFE_PS), {"q": 1})
        self.assertEqual(pj.call_args.args[0], privacy._QFE_PS)
        with mock.patch.object(secstatus, "sc2", return_value={"mp": None}), mock.patch.object(privacy, "ps_json", side_effect=AssertionError):
            self.assertEqual(privacy._native_or_ps("sc2", privacy._SC2_PS), {"mp": None})


@unittest.skipUnless(WIN, "Windows")
class SameAsPowerShell(unittest.TestCase):
    def test_store_apps(self):
        from stellarhub.engine import appx
        # Windows' folder can be spelled C:\WINDOWS on one side and C:\Windows on the other (same folder), and a
        # package can update between the two reads (winget's source does it often): compare paths case-blind and
        # read both again once if they differ
        def both():
            mine = {(p["PackageFullName"], os.path.normcase(p["InstallLocation"] or "")) for p in appx.main_packages()}
            out = _ps("Get-AppxPackage -PackageTypeFilter Main | ForEach-Object { $_.PackageFullName + '|' + $_.InstallLocation }")
            theirs = {(n, os.path.normcase(loc)) for n, loc in (line.split("|", 1) for line in out.splitlines() if "|" in line)}
            return mine, theirs
        mine, theirs = both()
        if not theirs:
            self.skipTest("Get-AppxPackage gave nothing")
        if mine != theirs:
            mine, theirs = both()
        self.assertEqual(mine, theirs)

    def test_system_log_errors(self):
        from stellarhub.engine.ps import ps_json
        old = ps_json(monitor._EVENTS_PS, timeout=60, as_list=True)
        new = monitor._events()
        if len(new) != len(old):    # an error logged between the two reads
            old, new = ps_json(monitor._EVENTS_PS, timeout=60, as_list=True), monitor._events()
        # PowerShell 5.1's window edge depends on the time of day (it writes the hour on a 12-hour clock): compare
        # the events well inside both windows (both lists are newest first and capped at the same count)
        import datetime
        cut = (datetime.datetime.now() - datetime.timedelta(days=6, hours=12)).strftime("%Y-%m-%dT%H:%M:%S")
        inside = lambda rows: [r for r in rows if (r.get("t") or "")[:19] >= cut]
        self.assertEqual(inside(new), inside(old))
        self.assertLessEqual(len(new), 60)

    def test_updates_and_tpm(self):
        from stellarhub.engine.ps import ps_json
        self.assertEqual(secstatus.qfe(), ps_json(privacy._QFE_PS, 60))

    def test_disks(self):
        from stellarhub.engine.ps import ps_json
        vols = lambda rows: [{k: v for k, v in r.items() if k != "free"} for r in rows]
        self.assertEqual(vols(monitor._vols_wmi()), vols(ps_json(monitor._VOLS_PS, timeout=60, as_list=True)))
        live = ("temp", "tempMax", "hours", "starts", "wear", "readErr", "writeErr")
        phys = lambda rows: [{k: v for k, v in r.items() if k not in live} for r in rows]
        self.assertEqual(phys(monitor._phys_wmi()), phys(ps_json(monitor._PHYS_PS, timeout=60, as_list=True)))


if __name__ == "__main__":
    unittest.main()
