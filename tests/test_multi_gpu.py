"""Several graphics cards (issues #10 and #33): each card is told apart by its place on the PCI bus, never by its order
in a list or its name. A PC with an RX 7900 XTX and an RX 6900 XT showed the 6900 XT's name with the 7900 XTX's 24 GB
and no temperature for either. Here: two AMD cards, AMD + NVIDIA, NVIDIA + Intel graphics (the usual laptop) and the
same model twice. Windows, ADL and NVML are stood in for by plain Python: nothing touches the system."""
import ctypes
import time
import unittest
from unittest import mock

from stellarhub.engine import adl, system, telemetry

GB = 1024 ** 3
XTX, XT = "AMD Radeon RX 7900 XTX", "AMD Radeon RX 6900 XT"
RTX, UHD = "NVIDIA GeForce RTX 5070 Laptop GPU", "Intel(R) UHD Graphics"
# LUID key, D3DKMT name, PCI place, dedicated memory. Windows lists the 6900 XT first on this PC
K_XT, K_XTX, K_BASIC = "00000000000111aa", "00000000000122bb", "00000000000133cc"
AMD_PC = {"adapters": [(K_XT, XT), (K_XTX, XTX), (K_BASIC, "")],
          "addr": {K_XT: (12, 0, 0), K_XTX: (3, 0, 0)},
          "vram": {K_XT: 16 * GB - 300 * 2 ** 20, K_XTX: 24 * GB - 400 * 2 ** 20},
          "devices": [{"id": "PCI\\VEN_1002&DEV_73BF&SUBSYS_0E3A1002\\6&1", "name": XT, "loc": (12, 0, 0), "state": 1},
                      {"id": "PCI\\VEN_1002&DEV_744C&SUBSYS_0E3B1002\\6&2", "name": XTX, "loc": (3, 0, 0), "state": 1}]}


class FakeAdl:
    """atiadlxx.dll as ctypes sees it. adapters: (index, name, bus, vendor, present); each card is listed once per
    display output, as ADL does."""

    def __init__(self, adapters, pmlog, od=None, supported=True):
        self.adapters, self.pmlog, self.od, self.supported = adapters, pmlog, od or {}, supported

    def ADL2_Main_Control_Create(self, cb, enum, pctx):
        pctx.contents.value = 0x1234
        return 0

    def ADL2_Main_Control_Destroy(self, ctx):
        return 0

    def ADL2_Adapter_NumberOfAdapters_Get(self, ctx, pn):
        pn.contents.value = len(self.adapters)
        return 0

    def ADL2_Adapter_AdapterInfo_Get(self, ctx, parr, size):
        for i, (idx, name, bus, vendor, present) in enumerate(self.adapters):
            a = parr[i]
            a.iAdapterIndex, a.iBusNumber, a.iVendorID, a.iPresent = idx, bus, vendor, present
            a.strAdapterName = name.encode()
        return 0

    def ADL2_Overdrive_Caps(self, ctx, idx, psup, pen, pver):
        psup.contents.value = int(self.supported)  # RDNA cards can say "not supported" while Overdrive is off
        pver.contents.value = self.od.get(idx, 8)
        return 0

    def ADL2_New_QueryPMLogData_Get(self, ctx, idx, pdata):
        if idx not in self.pmlog:
            return -1
        for k, v in self.pmlog[idx].items():
            pdata.contents.sensors[k].supported = 1
            pdata.contents.sensors[k].value = v
        return 0


def pm(temp, power, clock):
    return {adl.PMLOG["temp"]: temp, adl.PMLOG["boardPower"]: power, adl.PMLOG["clock"]: clock, adl.PMLOG["fanPct"]: 30}


# the 6900 XT on bus 12 (outputs 0-5), the 7900 XTX on bus 3 (outputs 6-11); vendor given as 1002 (decimal) by this
# driver, some outputs marked not present, Overdrive "not supported"
AMD_ADL = [(i, XT, 12, 1002, int(i == 2)) for i in range(6)] + [(i, XTX, 3, 1002, int(i == 6)) for i in range(6, 12)]
AMD_PM = {**{i: pm(48, 41, 500) for i in range(6)}, **{i: pm(63, 288, 2500) for i in range(6, 12)}}


def sampler(pc, amd=None, nv=None):
    s = telemetry.Sampler.__new__(telemetry.Sampler)
    s._adapters, s._adapters_at = pc["adapters"], time.monotonic()
    s._pdh = mock.Mock(array=mock.Mock(side_effect=lambda k, nonzero=False: pc.get("pdh", {}).get(k, [])))
    s._devs, s._pstate, s._pstate_at = pc["devices"], {d["name"]: d["state"] for d in pc["devices"]}, time.monotonic()
    s._nv = nv or mock.Mock(read=mock.Mock(return_value=None))
    s._nv_last, s._dgpu_quiet_since, s.gpu_wanted = {}, None, True
    s._amd = amd
    return s


def patched(pc):
    return mock.patch.multiple(telemetry, ADDR=dict(pc["addr"]), VRAM=dict(pc["vram"]))


def luid(k):
    return f"luid_0x{int(k[:8], 16):08x}_0x{int(k[8:], 16):08x}"


class TwoAmdCards(unittest.TestCase):
    def test_adl_lists_each_card_once_by_its_place(self):
        a = adl.Adl(lib=FakeAdl(AMD_ADL, AMD_PM))
        self.assertTrue(a.open())
        self.assertEqual([(n, loc) for _i, n, loc in a.adapters], [(XTX, (3, 0, 0)), (XT, (12, 0, 0))])
        self.assertEqual([i for i, _n, _l in a.adapters], [6, 2])  # the output marked present stands for the card

    def test_each_card_reads_its_own_sensors_even_with_overdrive_not_supported(self):
        a = adl.Adl(lib=FakeAdl(AMD_ADL, AMD_PM, supported=False))
        self.assertEqual(a.read(XTX, (3, 0, 0))["temp"], 63)
        self.assertEqual(a.read(XT, (12, 0, 0))["temp"], 48)
        self.assertEqual(a.read(None, (3, 0, 0))["power"], 288)  # the place alone is enough

    def test_the_sampler_shows_the_7900_xtx_and_both_cards(self):
        pc = dict(AMD_PC, pdh={"eng": [(luid(K_XTX) + "_phys_0_eng_0_engtype_3D", 71.0), (luid(K_XT) + "_phys_0_eng_0_engtype_3D", 4.0)],
                               "ded": [(luid(K_XTX) + "_phys_0", 6.1 * GB), (luid(K_XT) + "_phys_0", 1.2 * GB)]})
        s = sampler(pc, amd=adl.Adl(lib=FakeAdl(AMD_ADL, AMD_PM)))
        with patched(pc):
            g = s._gpu(on_battery=False)
        self.assertEqual((g["gpu"], g["temp"], g["power"], g["vram"], g["vramTotal"]), (71.0, 63, 288, 6.1, 24))
        self.assertEqual([(c["name"], c["temp"], c["vramTotal"], c["gpu"], c["loc"]) for c in g["gpus"]],
                         [(XTX, 63, 24, 71.0, [3, 0, 0]), (XT, 48, 16, 4.0, [12, 0, 0])])

    def test_a_sleeping_second_card_is_not_read(self):
        pc = dict(AMD_PC, devices=[dict(AMD_PC["devices"][0], state=4), AMD_PC["devices"][1]])
        lib = FakeAdl(AMD_ADL, AMD_PM)
        asked = []
        real = lib.ADL2_New_QueryPMLogData_Get
        lib.ADL2_New_QueryPMLogData_Get = lambda ctx, idx, p: (asked.append(idx), real(ctx, idx, p))[1]
        s = sampler(pc, amd=adl.Adl(lib=lib))
        with patched(pc):
            g = s._gpu(on_battery=False)
        self.assertEqual(g["gpus"][1]["state"], "asleep")
        self.assertEqual(g["gpus"][1]["vramTotal"], 16)
        self.assertTrue(asked and all(i >= 6 for i in asked))  # only the 7900 XTX's outputs

    def test_home_names_the_card_whose_memory_it_shows(self):
        r = raw([(XT, AMD_PC["devices"][0]["id"]), (XTX, AMD_PC["devices"][1]["id"])])
        with patched(AMD_PC), mock.patch.object(telemetry, "_adapters", return_value=AMD_PC["adapters"]), \
                mock.patch.object(telemetry, "_display_devices", return_value=AMD_PC["devices"]):
            gpu = build(r)["gpu"]
        self.assertEqual((gpu["title"], gpu["vram"], gpu["loc"]), (XTX, 24, [3, 0, 0]))
        self.assertEqual([v for k, v in gpu["rows"] if k == "Other graphics"], [XT + " · 16 GB"])
        self.assertEqual([(o["name"], o["vram"], o["loc"], o["kind"]) for o in gpu["others"]], [(XT, 16, [12, 0, 0], "discrete")])


class SameModelTwice(unittest.TestCase):
    PC = {"adapters": [("0000000000000a01", XT), ("0000000000000a02", XT)],
          "addr": {"0000000000000a01": (9, 0, 0), "0000000000000a02": (4, 0, 0)},
          "vram": {"0000000000000a01": 16 * GB, "0000000000000a02": 16 * GB},
          "devices": [{"id": "PCI\\A", "name": XT, "loc": (9, 0, 0), "state": 1}, {"id": "PCI\\B", "name": XT, "loc": (4, 0, 0), "state": 1}]}
    ADL = [(0, XT, 9, 0x1002, 1), (1, XT, 9, 0x1002, 1), (2, XT, 4, 0x1002, 1), (3, XT, 4, 0x1002, 1)]
    PM = {0: pm(70, 250, 2300), 1: pm(70, 250, 2300), 2: pm(41, 30, 500), 3: pm(41, 30, 500)}

    def test_a_name_alone_never_picks_one_of_two(self):
        a = adl.Adl(lib=FakeAdl(self.ADL, self.PM))
        self.assertIsNone(a.read(XT))
        with patched(self.PC):
            self.assertIsNone(telemetry.adapter_key(self.PC["adapters"], XT))
            self.assertEqual(telemetry.adapter_key(self.PC["adapters"], XT, (9, 0, 0)), "0000000000000a01")

    def test_each_card_keeps_its_own_values(self):
        s = sampler(self.PC, amd=adl.Adl(lib=FakeAdl(self.ADL, self.PM)))
        with patched(self.PC):
            g = s._gpu(on_battery=False)
        # same model and memory: the lower bus is the main one, and the values are never swapped
        self.assertEqual([(c["loc"], c["temp"]) for c in g["gpus"]], [([4, 0, 0], 41), ([9, 0, 0], 70)])
        self.assertEqual(g["temp"], 41)


class AmdAndNvidia(unittest.TestCase):
    PC = {"adapters": [("0000000000000b01", XTX), ("0000000000000b02", "NVIDIA GeForce RTX 4090")],
          "addr": {"0000000000000b01": (3, 0, 0), "0000000000000b02": (1, 0, 0)},
          "vram": {"0000000000000b01": 24 * GB, "0000000000000b02": 24 * GB},
          "devices": [{"id": "PCI\\A", "name": XTX, "loc": (3, 0, 0), "state": 1},
                      {"id": "PCI\\B", "name": "NVIDIA GeForce RTX 4090", "loc": (1, 0, 0), "state": 1}]}

    def test_nvidia_is_the_main_card_and_the_radeon_has_its_own_values(self):
        nv = mock.Mock(read=mock.Mock(return_value={"gpu": 30, "temp": 55, "power": 120, "clock": 2.5, "fan": 40, "vramTotal": 24, "vramUsed": 3.0}))
        s = sampler(self.PC, amd=adl.Adl(lib=FakeAdl([(0, XTX, 3, 0x1002, 1)], {0: pm(60, 200, 2400)})), nv=nv)
        with patched(self.PC):
            g = s._gpu(on_battery=False)
        self.assertEqual((g["temp"], g["power"]), (55, 120))
        self.assertEqual([(c["name"], c["temp"]) for c in g["gpus"]], [("NVIDIA GeForce RTX 4090", 55), (XTX, 60)])
        nv.read.assert_called_once_with((1, 0, 0))  # NVML is asked for its own card, by place


class NvidiaAndIntel(unittest.TestCase):
    """The owner's kind of PC (an RTX laptop with Intel graphics): exactly as before, no list of cards."""
    PC = {"adapters": [("00000000000109c2", RTX), ("00000000000105cb", "Intel(R) RaptorLake-S Mobile Graphics Controller")],
          "addr": {"00000000000109c2": (1, 0, 0), "00000000000105cb": (0, 2, 0)},
          "vram": {"00000000000109c2": int(7.7 * GB), "00000000000105cb": 128 * 2 ** 20},
          "devices": [{"id": "PCI\\VEN_8086", "name": UHD, "loc": (0, 2, 0), "state": 1},
                      {"id": "PCI\\VEN_10DE", "name": RTX, "loc": (1, 0, 0), "state": 1}]}

    def test_one_dedicated_card_and_the_integrated_one(self):
        nv = mock.Mock(read=mock.Mock(return_value={"gpu": 10, "temp": 53, "power": 16, "clock": 2.0, "fan": None, "vramTotal": 8, "vramUsed": 2.4}))
        s = sampler(self.PC, nv=nv)
        with patched(self.PC):
            g = s._gpu(on_battery=False)
        self.assertEqual((g["state"], g["temp"], g["vramTotal"]), ("active", 53, 8))
        self.assertNotIn("gpus", g)
        self.assertIn("igpu", g)

    def test_asleep_on_battery_still_wakes_nothing(self):
        pc = dict(self.PC, devices=[self.PC["devices"][0], dict(self.PC["devices"][1], state=4)])
        nv = mock.Mock(read=mock.Mock(side_effect=AssertionError("NVML would wake the card")))
        s = sampler(pc, nv=nv)
        with patched(pc):
            g = s._gpu(on_battery=True)
        self.assertEqual((g["state"], g["vramTotal"]), ("asleep", 8))
        nv.shutdown.assert_called()

    def test_home_is_unchanged(self):
        r = raw([(RTX, "PCI\\VEN_10DE"), (UHD, "PCI\\VEN_8086")])
        with patched(self.PC), mock.patch.object(telemetry, "_adapters", return_value=self.PC["adapters"]), \
                mock.patch.object(telemetry, "_display_devices", return_value=self.PC["devices"]), \
                mock.patch.object(telemetry, "nvidia_asleep", return_value=False), \
                mock.patch.object(telemetry, "nvml_once", return_value={"vramTotal": 8}):
            gpu = build(r)["gpu"]
        self.assertEqual(gpu["title"], RTX)
        self.assertEqual(gpu["rows"][:2], [["Memory", "8 GB"], ["Integrated", "Intel UHD Graphics"]])
        self.assertEqual(gpu["others"], [])


class NvmlByPlace(unittest.TestCase):
    def test_strict_reads_never_fall_back_to_the_first_gpu(self):
        nv = telemetry._Nvml()
        nv.lib, nv.dev, nv.by_loc = mock.Mock(), ctypes.c_void_p(1), {}
        nv.init = lambda: True
        self.assertIsNone(nv.read((5, 0, 0), strict=True))
        nv.by_loc = {(5, 0): ctypes.c_void_p(2)}
        self.assertIsNone(nv.read((6, 0, 0)))  # a place NVML doesn't have: not another card's values


class FiveDrives(unittest.TestCase):
    def test_every_drive_appears(self):
        names = ["Samsung SSD 980 PRO 1TB", "ST4000DM004-2CV104", "CT1000P3SSD8", "Corsair MP400", "WDC WD20EZBX-00AYRA0"]
        disks = [{"id": str(i), "name": n, "media": "SSD", "bus": "NVMe", "size": 1_000_204_886_016} for i, n in enumerate(names)]
        r = dict(raw([(XTX, None)]), disks=disks, sysDisk="3")
        with mock.patch.object(system, "_gpu_places", return_value=[{"loc": None, "vram": None}]):
            ssd = build(r)["ssd"]
        self.assertTrue(ssd["title"].startswith("Corsair MP400"))
        self.assertEqual([v.split(" 1 TB")[0] for k, v in ssd["rows"] if k == "Other drive"], [n for n in names if n != "Corsair MP400"])
        self.assertEqual(dict(ssd["rows"])["Disks"], "5")


def raw(gpus):
    return {"maker": "Micro-Star International Co., Ltd.", "model": "MS-7C56", "chassis": [3], "pcType": 1,
            "os": "Microsoft Windows 11 Pro", "cpu": {"name": "AMD Ryzen 9 5900X 12-Core Processor"},
            "gpus": [{"name": n, "pnp": p, "driver": "32.0.21037.1004"} for n, p in gpus], "ram": [], "disks": [], "sysDisk": "0",
            "nets": [], "audio": [], "monitors": [], "monSizes": [], "monConn": []}


def build(r):
    with mock.patch.object(system, "_query", return_value=r), mock.patch.object(system, "_programs_count", return_value=0), \
            mock.patch("psutil.sensors_battery", return_value=None):
        return {c["id"]: c for c in system._build()["components"]}


if __name__ == "__main__":
    unittest.main()
