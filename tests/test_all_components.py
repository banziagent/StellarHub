"""Home's PC sheet names every graphics card and every drive (issue #33: a PC with two graphics cards and several
drives showed one of each). The engine's answers are mocked: nothing touches the system."""
import unittest
from unittest import mock

from stellarhub.engine import system as S
from tests import windows_only


def raw(gpus, disks, sysdisk="0"):
    return {"maker": "Micro-Star International Co., Ltd.", "model": "MS-7E26", "chassis": [3], "pcType": 1,
            "os": "Microsoft Windows 11 Pro", "cpu": {"name": "AMD Ryzen 7 9700X 8-Core Processor"},
            "gpus": [{"name": n, "driver": "32.0.21013.1000"} for n in gpus], "ram": [], "disks": disks, "sysDisk": sysdisk,
            "nets": [], "audio": [], "monitors": [], "monSizes": [], "monConn": []}


def build(r):
    with mock.patch.object(S, "_query", return_value=r), mock.patch.object(S, "_programs_count", return_value=0), \
            mock.patch.object(S, "_gpu_vram", return_value=16), mock.patch("psutil.sensors_battery", return_value=None), \
            mock.patch.object(S, "_gpu_places", side_effect=lambda gpus: [{"loc": None, "vram": None} for _g in gpus]):
        return {c["id"]: c for c in S._build()["components"]}


@windows_only
class EveryComponent(unittest.TestCase):
    def test_every_graphics_card_is_named(self):
        c = build(raw(["AMD Radeon RX 7800 XT", "AMD Radeon(TM) Graphics", "NVIDIA GeForce GTX 1060 6GB", "Microsoft Basic Display Adapter"], []))
        gpu = c["gpu"]
        self.assertEqual(gpu["title"], "NVIDIA GeForce GTX 1060 6GB")  # NVIDIA first among dedicated cards, as before
        rows = dict((k, v) for k, v in gpu["rows"] if k != "Other graphics")
        self.assertEqual(rows["Integrated"], "AMD Radeon Graphics")
        # not the virtual adapter; each other card with its own memory (issue #10)
        self.assertEqual([v for k, v in gpu["rows"] if k == "Other graphics"], ["AMD Radeon RX 7800 XT · 16 GB"])

    def test_every_drive_is_named(self):
        disks = [{"id": "1", "name": "Samsung SSD 990 PRO 2TB", "media": "SSD", "bus": "NVMe", "size": 2_000_398_934_016},
                 {"id": "0", "name": "WDC WD40EZAZ-00SF3B0", "media": "HDD", "bus": "SATA", "size": 4_000_787_030_016},
                 {"id": "2", "name": "Crucial MX500 500GB", "media": "SSD", "bus": "SATA", "size": 500_107_862_016}]
        ssd = build(raw(["AMD Radeon RX 7800 XT"], disks, sysdisk="1"))["ssd"]
        self.assertEqual(ssd["title"], "Samsung SSD 990 PRO 2TB 2 TB")
        self.assertEqual([v for k, v in ssd["rows"] if k == "Other drive"], ["WDC WD40EZAZ-00SF3B0 4 TB", "Crucial MX500 500GB 500 GB"])
        self.assertEqual(dict(ssd["rows"])["Disks"], "3")

    def test_one_of_each_adds_nothing(self):
        c = build(raw(["NVIDIA GeForce RTX 5070 Laptop GPU", "Intel(R) UHD Graphics"],
                      [{"id": "0", "name": "WD PC SN5000S SDEQNSJ-1T00-1002", "media": "SSD", "bus": "NVMe", "size": 1_024_209_543_168}]))
        self.assertNotIn("Other graphics", dict(c["gpu"]["rows"]))
        self.assertNotIn("Other drive", dict(c["ssd"]["rows"]))
        self.assertEqual(c["ssd"]["title"], "WD PC SN5000S SDEQNSJ-1T00-1002 1 TB")


if __name__ == "__main__":
    unittest.main()
