"""Home > Displays names each live picture after the monitor Windows shows on it (issue #29). On the reporter's PC
WmiMonitorID listed the Samsung first and EnumDisplayMonitors the Xiaomi first, and the names were paired by order, so
the 2560 x 1440 primary Xiaomi was called "Samsung S24F350" and the other way round. Now both sides carry the
monitor's PnP instance id and the pairing is by id."""
import ctypes
import json
import os
import shutil
import subprocess
import tempfile
import unittest

from stellarhub.engine import system as S
from tests.test_ui_dialogs import js_function, read
from tests import windows_only

XIAOMI = "DISPLAY\\XMIB015\\5&2E0F3C7A&0&UID4353"
SAMSUNG = "DISPLAY\\SAM0D20\\5&2E0F3C7A&0&UID4354"


class InstanceIds(unittest.TestCase):
    def test_both_spellings_become_one(self):
        wmi = "DISPLAY\\XMIB015\\5&2e0f3c7a&0&UID4353_0"
        iface = "\\\\?\\DISPLAY#XMIB015#5&2e0f3c7a&0&UID4353#{e6f07b5f-ee97-4a90-b076-33f57bf4eaa7}"
        self.assertEqual(S.monitor_instance(wmi), XIAOMI)
        self.assertEqual(S.monitor_instance(iface), XIAOMI)
        self.assertEqual(S.monitor_instance(None), "")

    def test_monitors_of_a_display_from_enum_display_devices(self):
        ids = {"\\\\.\\DISPLAY1": [("\\\\?\\DISPLAY#XMIB015#5&2e0f3c7a&0&UID4353#{e6f07b5f-ee97-4a90-b076-33f57bf4eaa7}", 3)],
               "\\\\.\\DISPLAY2": [("\\\\?\\DISPLAY#SAM0D20#5&2e0f3c7a&0&UID4354#{e6f07b5f-ee97-4a90-b076-33f57bf4eaa7}", 3),
                                   ("\\\\?\\DISPLAY#DEL4321#5&2e0f3c7a&0&UID4355#{e6f07b5f-ee97-4a90-b076-33f57bf4eaa7}", 0)]}

        def fake_enum(device, i, pdd, flags):
            self.assertEqual(flags, 1)  # EDD_GET_DEVICE_INTERFACE_NAME: the id, not "MONITOR\\..."
            rows = ids.get(device, [])
            if i >= len(rows):
                return 0
            dd = ctypes.cast(pdd, ctypes.POINTER(S._DISPLAY_DEVICEW)).contents
            dd.DeviceID, dd.StateFlags = rows[i]
            return 1
        self.assertEqual(S._monitors_of("\\\\.\\DISPLAY1", fake_enum), [XIAOMI])
        self.assertEqual(S._monitors_of("\\\\.\\DISPLAY2", fake_enum), [SAMSUNG])  # the inactive one is left out
        self.assertEqual(S._monitors_of("\\\\.\\DISPLAY9", fake_enum), [])

    @windows_only
    def test_pc_info_keeps_the_monitor_ids(self):
        raw = {"maker": "Micro-Star", "model": "MS-7D75", "chassis": [3], "pcType": 1, "os": "Microsoft Windows 11 Pro",
               "cpu": {"name": "CPU"}, "gpus": [], "ram": [], "disks": [], "nets": [], "audio": [],
               "monitors": [{"inst": "DISPLAY\\SAM0D20\\5&2e0f3c7a&0&UID4354_0", "name": "S24F350", "maker": "SAM", "code": "D20"},
                            {"inst": "DISPLAY\\XMIB015\\5&2e0f3c7a&0&UID4353_0", "name": "Mi monitor", "maker": "XMI", "code": "B015"}],
               "monSizes": [], "monConn": []}
        from unittest import mock
        with mock.patch.object(S, "_query", return_value=raw), mock.patch.object(S, "_programs_count", return_value=0), \
                mock.patch("psutil.sensors_battery", return_value=None):
            info = S._build()
        d = next(c for c in info["components"] if c["id"] == "display")
        self.assertEqual([m["inst"] for m in d["monitors"]], [SAMSUNG, XIAOMI])


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class SheetPairsByInstance(unittest.TestCase):
    def run_sheet(self, monitors, displays):
        fn = js_function(read("js", "component-sheet.js"), "displaysHTML")
        code = r"""
const esc = s => String(s == null ? '' : s);
const t = (s, v) => v ? s.replace(/\{(\w+)\}/g, (m, k) => k in v ? v[k] : m) : s;
const MONS = %s, DISP = %s;
const comp = () => ({ monitors: MONS });
globalThis.SH = { engine: async () => DISP };
%s
displaysHTML().then(h => {
  const out = [...h.matchAll(/<figcaption><b>[^<]*<\/b><span>([^<]*)<\/span>\s*<span>([^<]*)<\/span>/g)].map(m => [m[1], m[2]]);
  process.stdout.write(JSON.stringify(out));
});
""" % (json.dumps(monitors), json.dumps(displays), fn)
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        src = os.path.join(d, "t.js")
        with open(src, "w", encoding="utf-8") as fh:
            fh.write(code)
        r = subprocess.run(["node", src], capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_the_reporters_two_monitors_keep_their_own_names(self):
        mons = [{"vendor": "Samsung", "name": "S24F350", "inches": 23, "internal": False, "inst": SAMSUNG},
                {"vendor": "Xiaomi", "name": "Mi monitor", "inches": 27, "internal": False, "inst": XIAOMI}]
        disp = [{"w": 2560, "h": 1440, "hz": 100, "primary": True, "mons": [XIAOMI]},
                {"w": 1920, "h": 1080, "hz": 60, "primary": False, "mons": [SAMSUNG.lower()]}]
        out = self.run_sheet(mons, disp)
        self.assertEqual(out[0][0], 'Xiaomi Mi monitor, 27"')
        self.assertTrue(out[0][1].startswith("2560 ") and "1440, 100 Hz" in out[0][1])
        self.assertEqual(out[1][0], 'Samsung S24F350, 23"')
        self.assertTrue(out[1][1].startswith("1920 ") and "1080, 60 Hz" in out[1][1])

    def test_a_saved_sheet_without_ids_still_pairs_by_order(self):
        mons = [{"vendor": "BOE", "name": "NE160QDM", "inches": 16, "internal": True},
                {"vendor": "HKC", "name": "24E4", "inches": 24, "internal": False}]
        disp = [{"w": 2560, "h": 1600, "hz": 165, "primary": False}, {"w": 1920, "h": 1080, "hz": 144, "primary": True}]
        out = self.run_sheet(mons, disp)
        self.assertEqual(out[0][0], 'BOE NE160QDM, 16"')
        self.assertEqual(out[1][0], 'HKC 24E4, 24"')

    def test_a_display_whose_monitor_has_no_id_takes_the_one_left(self):
        """WmiMonitorID may leave out the laptop panel's instance: the external monitor pairs by id and the panel, with
        no id, is still the laptop screen with its name and size (it read "External monitor, Monitor")."""
        mons = [{"vendor": "BOE", "name": "NE160QDM", "inches": 16, "internal": True},
                {"vendor": "Samsung", "name": "S24F350", "inches": 23, "internal": False, "inst": SAMSUNG}]
        disp = [{"w": 2560, "h": 1600, "hz": 165, "primary": True, "mons": []},
                {"w": 1920, "h": 1080, "hz": 60, "primary": False, "mons": [SAMSUNG]}]
        out = self.run_sheet(mons, disp)
        self.assertEqual(out[0][0], 'BOE NE160QDM, 16"')
        self.assertEqual(out[1][0], 'Samsung S24F350, 23"')


if __name__ == "__main__":
    unittest.main()
