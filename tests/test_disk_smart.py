"""Live Monitor > Disks shows SMART only when a drive really reports it (issue #28).

- USB flash drives: Get-StorageReliabilityCounter answers with every counter at 0, which read as "Good, 100% of its
  lifespan left, 0 °C". Now: noSmart, and the card says the drive does not report SMART.
- A WD PC SN5000S got Wear 0 and no power-on hours from Windows where CrystalDiskInfo showed 82 % health (18 % used):
  NVMe drives are now read from their own health log, which works without administrator mode."""
import struct
import unittest
from unittest import mock

from stellarhub.engine import monitor as M
from tests import windows_only


def counters(**kw):
    base = {"id": "1", "name": "Kingston DataTraveler 3.0", "media": "Unspecified", "bus": "USB", "size": 30943995904,
            "health": "Healthy", "op": "OK", "fw": "PMAP", "spindle": 0, "temp": 0, "tempMax": 0, "wear": 0, "hours": None,
            "starts": None, "readErr": None, "writeErr": None, "smart": True}
    base.update(kw)
    return base


def health_log(kelvin=317, spare=100, spare_min=10, used=18, units_written=110_200_000, cycles=941, hours=6780,
               unsafe=52, media=0, crit=0):
    d = bytearray(512)
    d[0] = crit
    struct.pack_into("<H", d, 1, kelvin)
    d[3], d[4], d[5] = spare, spare_min, used
    for off, v in ((48, units_written), (112, cycles), (128, hours), (144, unsafe), (160, media)):
        d[off:off + 16] = int(v).to_bytes(16, "little")
    return bytes(d)


def identify(wctemp=357, cctemp=361):
    d = bytearray(4096)
    struct.pack_into("<HH", d, 266, wctemp, cctemp)
    return bytes(d)


class TidyCounters(unittest.TestCase):
    def test_a_flash_drive_with_all_zero_counters_reports_no_smart(self):
        x = M._tidy_smart(counters())
        self.assertFalse(x["smart"])
        self.assertTrue(x["noSmart"])
        self.assertIsNone(x["temp"])
        self.assertIsNone(x["wear"])

    def test_zero_degrees_is_not_a_reading(self):
        x = M._tidy_smart(counters(bus="SATA", temp=0, wear=3, hours=12000, starts=900, readErr=0, writeErr=0))
        self.assertTrue(x["smart"])
        self.assertIsNone(x["temp"])
        self.assertEqual(x["wear"], 3)

    def test_wear_zero_without_power_on_hours_is_not_trusted(self):
        # the reporter's SN5000S through Windows: 44 °C, "max 101 °C", Wear 0, nothing else
        x = M._tidy_smart(counters(id="0", name="WD PC SN5000S SDEQNSJ-1T00-1002", bus="NVMe", media="SSD", temp=44, tempMax=101))
        self.assertTrue(x["smart"])
        self.assertIsNone(x["wear"])
        self.assertEqual(x["temp"], 44)

    def test_a_real_new_drive_keeps_its_zero_wear(self):
        x = M._tidy_smart(counters(bus="NVMe", temp=38, wear=0, hours=37, starts=12))
        self.assertEqual(x["wear"], 0)

    def test_no_counters_at_all_is_left_alone(self):
        x = M._tidy_smart(counters(smart=False, temp=None, tempMax=None, wear=None))
        self.assertFalse(x["smart"])
        self.assertNotIn("noSmart", x)  # unknown (normal mode): the card asks for administrator mode instead


class NvmeHealthLog(unittest.TestCase):
    def query(self, log, ident=None):
        def q(disk, data_type, value, length):
            self.assertEqual(disk, 0)
            return log if data_type == M._NVME_LOG_PAGE and value == M._NVME_LOG_HEALTH and length == 512 else ident
        return q

    def test_the_reporters_drive_shows_what_crystaldiskinfo_shows(self):
        x = M._tidy_smart(counters(id="0", name="WD PC SN5000S SDEQNSJ-1T00-1002", bus="NVMe", media="SSD", temp=44, tempMax=101))
        x = M._with_nvme(x, self.query(health_log(), identify()))
        self.assertEqual(x["src"], "nvme")
        self.assertEqual(x["wear"], 18)            # 82 % left, as CrystalDiskInfo says
        self.assertEqual(x["temp"], 44)
        self.assertEqual(x["hours"], 6780)
        self.assertEqual(x["starts"], 941)
        self.assertEqual(x["tempLimit"], 84)       # the drive's own warning threshold, not an unexplained "max 101"
        self.assertIsNone(x["tempMax"])
        self.assertEqual(x["written"], 110_200_000 * 512000)
        self.assertEqual(x["health"], "Healthy")

    def test_without_administrator_mode_an_nvme_drive_still_gets_its_smart(self):
        x = {"id": "0", "name": "Samsung SSD 980 PRO 1TB", "bus": "NVMe", "media": "SSD", "health": "Healthy", "smart": False}
        x = M._with_nvme(M._tidy_smart(x), self.query(health_log(used=4, hours=3100), None))
        self.assertTrue(x["smart"])
        self.assertEqual(x["wear"], 4)
        self.assertNotIn("tempLimit", x)  # identify not answered: no threshold, no error

    def test_the_drives_own_warnings_turn_the_health_to_warning(self):
        for log in (health_log(crit=0x04), health_log(used=100), health_log(spare=5, spare_min=10)):
            x = M._with_nvme({"id": "0", "bus": "NVMe", "health": "Healthy", "smart": False}, self.query(log))
            self.assertEqual(x["health"], "Warning")

    def test_other_buses_and_failures_are_left_as_they_were(self):
        sata = {"id": "1", "bus": "SATA", "health": "Healthy", "smart": False}
        self.assertEqual(M._with_nvme(dict(sata), self.query(health_log())), sata)
        nvme = {"id": "0", "bus": "NVMe", "health": "Healthy", "smart": False}
        self.assertEqual(M._with_nvme(dict(nvme), lambda *a: None), nvme)

        def boom(*a):
            raise OSError("no access")
        self.assertEqual(M._with_nvme(dict(nvme), boom), nvme)
        self.assertEqual(M._with_nvme({"id": "", "bus": "NVMe"}, self.query(health_log())), {"id": "", "bus": "NVMe"})

    def test_short_answers_are_ignored(self):
        self.assertIsNone(M._parse_nvme_health(b"\0" * 10))
        self.assertEqual(M._parse_nvme_identify(b""), {})
        self.assertIsNone(M._parse_nvme_health(health_log(kelvin=0))["temp"])


@windows_only
class DisksEndToEnd(unittest.TestCase):
    def test_disks_tidies_every_drive(self):
        """The PowerShell way (used when WMI can't answer) gives tidy rows; WMI's own rows are in test_native_reads."""
        phys = [counters(), counters(id="0", name="WD PC SN5000S SDEQNSJ-1T00-1002", bus="NVMe", media="SSD", temp=44, tempMax=101)]

        def fake_ps(script, timeout=None, as_list=False):
            return [dict(p) for p in phys] if script is M._PHYS_PS else []
        with mock.patch.object(M, "ps_json", side_effect=fake_ps), \
                mock.patch.object(M, "_phys_wmi", side_effect=OSError("no WMI in tests")), \
                mock.patch.object(M, "_vols_wmi", side_effect=OSError("no WMI in tests")), \
                mock.patch.object(M, "_trim_reg", side_effect=OSError("no registry in tests")), \
                mock.patch.object(M, "_nvme_query", side_effect=lambda n, t, v, l: health_log() if v == M._NVME_LOG_HEALTH else identify()), \
                mock.patch.object(M.subprocess, "run", side_effect=OSError("no fsutil in tests")), \
                mock.patch.object(M, "_admin", return_value=True):
            d = M.disks()
        usb, wd = d["physical"]
        self.assertTrue(usb["noSmart"])
        self.assertEqual(wd["wear"], 18)
        self.assertIsNone(d["trim"])


if __name__ == "__main__":
    unittest.main()
