"""Issue #45: a SATA SSD's real wear, and the GPU readings some drivers give beyond temperature and power.

- SATA SSDs: Windows' reliability counter "Wear" stays 0 on many of them (this PC's "M.2 SSD 256GB": Windows 0, the
  drive's own Device Statistics 1 % used). The drive's Device Statistics log (ATA log 04h: pages 1, 5 and 7) is read
  without administrator mode; where it has no wear, the maker's SMART attribute (as administrator), each one only on
  its own maker's drives. Nothing is made up: a statistic the drive marks unsupported or not valid is no reading.
- AMD (ADL): hot spot, memory temperature, core voltage and memory clock; NVIDIA (NVML): memory clock (NVML has no
  voltage). Each card keeps its own (issue #10's two Radeons), and a value a card does not give stays None.
The drive and the drivers are stood in for by plain bytes and Python: nothing touches the system."""
import struct
import unittest
from unittest import mock

from stellarhub.engine import adl, health, monitor as M, telemetry

V, S = 1 << 63, 1 << 62          # Device Statistics: supported, valid


def page(n, entries):
    d = bytearray(512)
    d[0], d[2] = 1, n            # revision 1, page number
    for off, q in entries.items():
        struct.pack_into("<Q", d, off, q)
    return bytes(d)


def page_list(*pages):
    d = bytearray(page(0, {}))
    d[8] = len(pages)
    d[9:9 + len(pages)] = bytes(pages)
    return bytes(d)


# what this PC's SATA SSD answers (read on it, read-only): pages 0, 1 and 7, 1 % used
P1 = page(1, {8: V | S | 354, 16: V | S | 1167, 24: V | S | 1_836_219_608})
P7 = page(7, {8: V | S | 1})


def drive(pages):
    asked = []

    def q(no, n):
        asked.append((no, n))
        return pages.get(n)
    return q, asked


def sata(**kw):
    x = {"id": "0", "name": "M.2 SSD 256GB", "media": "SSD", "bus": "SATA", "health": "Healthy", "temp": 40, "wear": 0,
         "hours": 1167, "starts": None, "smart": True}
    x.update(kw)
    return x


class SataDeviceStatistics(unittest.TestCase):
    def test_the_drives_own_wear_replaces_windows_zero(self):
        q, asked = drive({0: page_list(0, 1, 7), 1: P1, 7: P7})
        x = M._with_ata(sata(), query=q, sector=lambda n: 512, admin=False)
        self.assertEqual((x["wear"], x["hours"], x["starts"], x["src"]), (1, 1167, 354, "ata"))
        self.assertEqual(x["written"], 1_836_219_608 * 512)
        self.assertEqual(x["temp"], 40)                     # page 5 not listed: Windows' own reading stays
        self.assertEqual(sorted(n for _d, n in asked), [0, 1, 7])   # only the pages the drive lists

    def test_without_administrator_mode_a_sata_ssd_still_gets_its_wear(self):
        q, _ = drive({0: page_list(0, 1, 5, 7), 1: P1, 5: page(5, {8: V | S | 37}), 7: page(7, {8: V | S | 12})})
        x = M._with_ata({"id": "1", "name": "Crucial MX500", "media": "SSD", "bus": "SATA", "health": "Healthy", "smart": False},
                        query=q, sector=lambda n: 512, admin=False)
        self.assertTrue(x["smart"])
        self.assertEqual((x["wear"], x["temp"], x["hours"]), (12, 37, 1167))

    def test_unsupported_or_not_valid_statistics_are_no_reading(self):
        q, _ = drive({0: page_list(0, 7), 7: page(7, {8: V | 5})})      # supported, not valid
        x = M._with_ata(sata(), query=q, admin=False)
        self.assertEqual(x["wear"], 0)                       # left as it was
        self.assertNotIn("src", x)
        q, _ = drive({0: page_list(0, 7), 7: page(3, {8: V | S | 5})})  # a page that is not page 7
        self.assertNotIn("src", M._with_ata(sata(), query=q, admin=False))

    def test_worn_out_drive_turns_the_health_to_warning(self):
        q, _ = drive({0: page_list(0, 7), 7: page(7, {8: V | S | 103})})
        x = M._with_ata(sata(), query=q, admin=False)
        self.assertEqual((x["wear"], x["health"]), (103, "Warning"))

    def test_hard_disks_other_buses_and_failures_are_left_alone(self):
        q, asked = drive({0: page_list(0, 1, 7), 1: P1, 7: P7})
        for x in (sata(media="HDD"), sata(bus="NVMe"), sata(bus="USB"), sata(id="")):
            self.assertEqual(M._with_ata(dict(x), query=q, admin=False), x)
        self.assertEqual(asked, [])

        def boom(*a):
            raise OSError("no access")
        self.assertEqual(M._with_ata(sata(), query=boom, admin=False), sata())


def smart_sector(attrs):
    d = bytearray(512)
    for i, (a, norm, raw) in enumerate(attrs):
        e = struct.pack("<BHBB6sB", a, 0x32, norm, norm, raw.to_bytes(6, "little"), 0)
        d[2 + i * 12:14 + i * 12] = e
    return bytes(d)


class SataSmartWear(unittest.TestCase):
    """No page 7: as administrator, the maker's own wear attribute (its normalized value is the life left)."""
    NO_STATS = drive({0: page_list(0, 1), 1: P1})[0]

    def wear(self, name, attrs, admin=True):
        parsed = M._parse_smart(smart_sector(attrs))
        x = M._with_ata(sata(name=name), query=self.NO_STATS, smart=lambda n: parsed, sector=lambda n: 512, admin=admin)
        return x["wear"], x.get("wearSrc")

    def test_each_maker_by_its_own_attribute(self):
        self.assertEqual(self.wear("Samsung SSD 860 EVO 500GB", [(177, 93, 41), (231, 100, 0)]), (7, "smart"))
        self.assertEqual(self.wear("CT500MX500SSD1", [(202, 88, 12)]), (12, "smart"))
        self.assertEqual(self.wear("INTEL SSDSC2KW256G8", [(233, 97, 0)]), (3, "smart"))
        self.assertEqual(self.wear("KINGSTON SA400S37240G", [(231, 85, 85)]), (15, "smart"))

    def test_an_attribute_is_never_read_on_another_makers_drive(self):
        # this PC's drive lists 177 (normalized 100) and is not a Samsung: Windows' 0 stays
        self.assertEqual(self.wear("M.2 SSD 256GB", [(177, 60, 0), (202, 70, 0), (233, 80, 0)]), (0, None))

    def test_not_as_a_normal_user_and_not_out_of_range(self):
        self.assertEqual(self.wear("Samsung SSD 870 QVO 1TB", [(177, 93, 41)], admin=False), (0, None))
        self.assertEqual(self.wear("Samsung SSD 870 QVO 1TB", [(177, 0, 41)]), (0, None))
        self.assertEqual(self.wear("Samsung SSD 870 QVO 1TB", [(177, 253, 41)]), (0, None))


class HealthOverTime(unittest.TestCase):
    def test_a_sata_ssd_records_its_own_wear_without_administrator_mode(self):
        q, _ = drive({0: page_list(0, 1, 7), 1: P1, 7: P7})
        rows = [{"DeviceId": "0", "FriendlyName": "M.2 SSD 256GB", "BusType": 11, "MediaType": 4, "Size": 256060514304,
                 "HealthStatus": 0, "SerialNumber": "AA00"}]
        with mock.patch.object(M, "_sector_size", return_value=512):
            d = list(health.read_disks(rows, admin=False, ata=q).values())[0]
        self.assertEqual((d["w"], d["poh"]), (1, 1167))
        # elevated, a drive without the log falls back on Windows' counter as before
        q0, _ = drive({0: page_list(0)})
        d = list(health.read_disks(rows, admin=True, ata=q0, counters={"0": {"Wear": 4, "PowerOnHours": 900}}).values())[0]
        self.assertEqual(d["w"], 4)


class AmdExtraReadings(unittest.TestCase):
    def test_hot_spot_memory_voltage_and_memory_clock(self):
        P = adl.PMLOG
        r = adl.pick({P["temp"]: 61, P["hotspot"]: 78, P["memTemp"]: 70, P["gfxVolt"]: 1087, P["memClock"]: 2487,
                      P["clock"]: 2430}, 8)
        self.assertEqual((r["hotspot"], r["memTemp"], r["volt"], r["memClock"], r["clock"]), (78, 70, 1.087, 2.49, 2.43))

    def test_values_a_card_does_not_give_stay_none(self):
        P = adl.PMLOG
        r = adl.pick({P["temp"]: 61, P["gfxVolt"]: 0, P["memTemp"]: 0, P["memClock"]: 0}, 8)
        self.assertEqual((r["volt"], r["memTemp"], r["memClock"]), (None, None, None))
        self.assertEqual(adl.pick({P["gfxVolt"]: 65535}, 8)["volt"], None)   # a placeholder, not 65 V

    def test_each_card_of_two_keeps_its_own_and_the_sample_carries_the_main_ones(self):
        from tests.test_multi_gpu import AMD_PC, AMD_ADL, FakeAdl, luid, patched, sampler, K_XT, K_XTX
        P = adl.PMLOG
        pm = {**{i: {P["temp"]: 48, P["boardPower"]: 41, P["clock"]: 500, P["gfxVolt"]: 750} for i in range(6)},
              **{i: {P["temp"]: 63, P["boardPower"]: 288, P["clock"]: 2500, P["gfxVolt"]: 1050, P["hotspot"]: 81}
                 for i in range(6, 12)}}
        pc = dict(AMD_PC, pdh={"eng": [(luid(K_XTX) + "_phys_0_eng_0_engtype_3D", 71.0), (luid(K_XT) + "_phys_0_eng_0_engtype_3D", 4.0)],
                               "ded": [(luid(K_XTX) + "_phys_0", 6.1 * 1024 ** 3)]})
        s = sampler(pc, amd=adl.Adl(lib=FakeAdl(AMD_ADL, pm)))
        with patched(pc):
            g = s._gpu(on_battery=False)
        self.assertEqual((g["volt"], g["hotspot"]), (1.05, 81))
        self.assertEqual([(c["volt"], c["hotspot"]) for c in g["gpus"]], [(1.05, 81), (0.75, None)])

    def test_the_sample_names_them(self):
        src = open(telemetry.__file__, encoding="utf-8").read()
        for k in ('"gpuHotspot": g.get("hotspot")', '"gpuMemTemp": g.get("memTemp")', '"gpuVolt": g.get("volt")',
                  '"gpuMemClock": g.get("memClock")'):
            self.assertIn(k, src)


class NvidiaMemoryClock(unittest.TestCase):
    def test_nvml_memory_clock_and_no_voltage(self):
        nv = telemetry._Nvml.__new__(telemetry._Nvml)
        import threading
        nv._lock, nv.by_loc = threading.Lock(), {}

        class L:
            def nvmlDeviceGetUtilizationRates(self, d, p): p._obj.gpu = 30; return 0
            def nvmlDeviceGetTemperature(self, d, k, p): p._obj.value = 55; return 0
            def nvmlDeviceGetPowerUsage(self, d, p): p._obj.value = 120000; return 0
            def nvmlDeviceGetClockInfo(self, d, k, p): p._obj.value = 2520 if k == 0 else 10501; return 0
            def nvmlDeviceGetFanSpeed(self, d, p): p._obj.value = 40; return 0
            def nvmlDeviceGetMemoryInfo(self, d, p): p._obj.total, p._obj.used = 12 * 1024 ** 3, 3 * 1024 ** 3; return 0
        nv.lib, nv.dev = L(), object()
        with mock.patch.object(nv, "init", return_value=True), mock.patch.object(telemetry.ctypes, "byref", side_effect=lambda o: type("P", (), {"_obj": o})()):
            r = nv.read()
        self.assertEqual((r["clock"], r["memClock"]), (2.52, 10.5))
        self.assertNotIn("volt", r)


if __name__ == "__main__":
    unittest.main()
