"""The driver search reads every device (Get-PnpDevice) in a second runspace while Windows Update searches, instead of
after it: the devices it sends must be the ones the script read before, and a device list that can't be read must
still come out as an empty list. Windows Update is never asked here: its lines are replaced by an empty answer."""
import json
import re
import unittest

from stellarhub.engine import drivers, jobs

WU = re.compile(r"\$s = New-Object -ComObject Microsoft\.Update\.Session\n.*?\.Search\([^\n]*\)\n", re.S)
NO_WU = "$r = [pscustomobject]@{ Updates = @() }\n"
BEFORE = r"""
$dev = @(Get-PnpDevice -ErrorAction SilentlyContinue | Where-Object { $_.HardwareID -or $_.CompatibleID } | ForEach-Object {
  [pscustomobject]@{ p=[bool]$_.Present; n=[string]$_.FriendlyName; c=[string]$_.Class; hw=@($_.HardwareID); cid=@($_.CompatibleID) } })
ConvertTo-Json -InputObject ([pscustomobject]@{ u=@(); d=$dev }) -Depth 4 -Compress
"""


def run(script):
    out, err = drivers._ps_job(jobs.Job("test"), script, timeout=120)
    return out, err


class DevicesWhileSearching(unittest.TestCase):
    def script(self):
        s, n = WU.subn(NO_WU, drivers._SEARCH)
        self.assertEqual(n, 1)
        return s

    def test_the_devices_are_started_before_the_search_and_collected_after(self):
        s = drivers._SEARCH
        self.assertLess(s.index("$pp.BeginInvoke()"), s.index(".Search("))
        self.assertLess(s.index(".Search("), s.index("$pp.EndInvoke($ph)"))
        self.assertLess(s.index("$pp.EndInvoke($ph)"), s.index("ConvertTo-Json"))

    def test_same_devices_as_reading_them_after_the_search(self):
        new_out, err = run(self.script())
        ups, devs = drivers._parse_search(new_out)
        self.assertEqual(ups, [], err)
        ref_ups, ref = drivers._parse_search(run(BEFORE)[0])
        self.assertIsInstance(devs, list)
        key = lambda d: json.dumps(d, sort_keys=True)  # noqa: E731
        self.assertEqual(sorted(map(key, devs)), sorted(map(key, ref)))
        if devs:
            self.assertEqual(set(devs[0]), {"p", "n", "c", "hw", "cid"})
            self.assertIsInstance(devs[0]["hw"], list)

    def test_a_device_list_that_fails_is_an_empty_list(self):
        s = self.script().replace("Get-PnpDevice -ErrorAction SilentlyContinue", "throw 'no devices'", 1)
        ups, devs = drivers._parse_search(run(s)[0])
        self.assertEqual((ups, devs), ([], []))


if __name__ == "__main__":
    unittest.main()
