"""The Start menu apps (Startup's Store app names, Performance's background apps), optimization round 1 (3.1.1):
the shell's Applications folder read in the process (startapps.py) instead of Get-StartApps, sorted the way the
cmdlet sorts; the cmdlet again when that fails."""
import os
import unittest
from unittest import mock

from stellarhub.engine import optimizer, secstatus, startapps

WIN = os.name == "nt"


class StartApps(unittest.TestCase):
    def test_sorted_like_the_cmdlet(self):
        rows = [{"Name": n, "AppID": i} for n, i in (("b", "1"), ("A", "2"), ("a", "3"), ("Manual", "4"), ("Manual", "5"))]
        cmp = lambda x, y: (x["Name"].lower() > y["Name"].lower()) - (x["Name"].lower() < y["Name"].lower())
        with mock.patch.object(startapps, "enumerate_apps", return_value=list(rows)), \
                mock.patch.object(startapps, "_culture_compare", return_value=cmp):
            got = startapps.start_apps()
        want = secstatus.net_sort(list(rows), cmp)
        self.assertEqual(got, want)
        self.assertEqual([r["Name"].lower() for r in got], ["a", "a", "b", "manual", "manual"])

    def test_falls_back_to_the_cmdlet(self):
        optimizer._SA["t"] = 0
        try:
            with mock.patch.object(startapps, "start_apps", side_effect=OSError("no shell")), \
                    mock.patch.object(optimizer, "ps_json", return_value=[{"Name": "x", "AppID": "y"}]) as pj:
                self.assertEqual(optimizer._start_apps(), [{"Name": "x", "AppID": "y"}])
            self.assertIn("Get-StartApps", pj.call_args.args[0])
            with mock.patch.object(startapps, "start_apps", return_value=[{"Name": "n", "AppID": "a"}]), \
                    mock.patch.object(optimizer, "ps_json", side_effect=AssertionError):
                optimizer._SA["t"] = 0
                self.assertEqual(optimizer._start_apps(), [{"Name": "n", "AppID": "a"}])
        finally:
            optimizer._SA["t"] = 0

    @unittest.skipUnless(WIN, "Windows")
    def test_culture_compare(self):
        cmp = startapps._culture_compare()
        self.assertLess(cmp({"Name": "apple"}, {"Name": "Banana"}), 0)
        self.assertEqual(cmp({"Name": "x"}, {"Name": "x"}), 0)

    @unittest.skipUnless(WIN, "Windows")
    def test_same_as_get_startapps(self):
        from stellarhub.engine.ps import ps_json
        try:
            mine = startapps.start_apps()
        except OSError:
            self.skipTest("no Applications folder (a service session)")
        theirs = ps_json("Get-StartApps | Select-Object Name, AppID", timeout=60, as_list=True)
        if not theirs:
            self.skipTest("Get-StartApps gave nothing")
        if mine != theirs:      # an app installed or removed between the two reads
            mine, theirs = startapps.start_apps(), ps_json("Get-StartApps | Select-Object Name, AppID", timeout=60, as_list=True)
        self.assertEqual(mine, theirs)


if __name__ == "__main__":
    unittest.main()
