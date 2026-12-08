"""4.0.0 phase 1 (WP-B): the macOS and Linux readers of the platform layer (hwinfo, sensors) parse what their tools and
files give (fixtures in tests/fixtures/platform/), and a missing tool or file gives None / [] / {} instead of an error.
Pure parsing: runs on every system."""
import json
import os
import plistlib
import shutil
import sys
import tempfile
import unittest
from unittest import mock

from stellarhub.platform.linux import hwinfo as lhw
from stellarhub.platform.linux import sensors as lsn
from stellarhub.platform.macos import hwinfo as mhw
from stellarhub.platform.macos import sensors as msn

FIX = os.path.join(os.path.dirname(__file__), "fixtures", "platform")
GB = 1024 ** 3


def fixture(*parts, mode="r"):
    with open(os.path.join(FIX, *parts), mode, **({} if "b" in mode else {"encoding": "utf-8"})) as fh:
        return fh.read()


def write(root, rel, text):
    path = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb" if isinstance(text, bytes) else "w", **({} if isinstance(text, bytes) else {"encoding": "ascii"})) as fh:
        fh.write(text)


def edid(vendor="DEL", code=0xD0B4, name="DELL U2720Q", w=60, h=34):
    raw = bytearray(128)
    raw[0:8] = b"\x00\xff\xff\xff\xff\xff\xff\x00"
    v = (ord(vendor[0]) - 64) << 10 | (ord(vendor[1]) - 64) << 5 | (ord(vendor[2]) - 64)
    raw[8], raw[9] = v >> 8, v & 0xFF
    raw[10], raw[11] = code & 0xFF, code >> 8
    raw[21], raw[22] = w, h
    raw[54:59] = b"\x00\x00\x00\xfc\x00"
    raw[59:72] = (name.encode() + b"\n" + b" " * 13)[:13]
    return bytes(raw)


class TempRoot(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="sh_plat_")
        self.addCleanup(shutil.rmtree, self.root, True)


# ============================================================================================ Linux: hwinfo
class LinuxHwinfo(TempRoot):
    def test_os_release(self):
        rel = lhw.os_release(fixture("linux", "os-release"))
        self.assertEqual(rel["PRETTY_NAME"], "Ubuntu 24.04.1 LTS")
        self.assertEqual(rel["VERSION_ID"], "24.04")
        self.assertEqual(rel["ID"], "ubuntu")

    def test_os_from_files(self):
        write(self.root, "etc/os-release", fixture("linux", "os-release"))
        write(self.root, "proc/sys/kernel/osrelease", "6.8.0-45-generic\n")
        with mock.patch.multiple(lhw, ETC=os.path.join(self.root, "etc"), PROC=os.path.join(self.root, "proc")):
            got = lhw._os()
        self.assertEqual(got, {"os": "Ubuntu 24.04.1 LTS", "osVer": "24.04", "build": "6.8.0-45-generic", "ubr": None})

    def test_cpuinfo(self):
        name, mhz, sockets = lhw.cpuinfo(fixture("linux", "cpuinfo.txt"))
        self.assertEqual(name, "12th Gen Intel(R) Core(TM) i7-12700H")
        self.assertEqual(mhz, 2688)
        self.assertEqual(sockets, 1)
        self.assertEqual(lhw.cpuinfo(""), (None, None, 1))

    def test_cpu_from_sysfs(self):
        write(self.root, "proc/cpuinfo", fixture("linux", "cpuinfo.txt"))
        cpu0 = "sys/devices/system/cpu/cpu0/"
        write(self.root, cpu0 + "cpufreq/cpuinfo_max_freq", "4700000\n")
        for idx, lvl, kind, size in (("index0", 1, "Data", "48K"), ("index2", 2, "Unified", "1280K"),
                                     ("index3", 3, "Unified", "24576K")):
            write(self.root, cpu0 + f"cache/{idx}/level", f"{lvl}\n")
            write(self.root, cpu0 + f"cache/{idx}/type", kind + "\n")
            write(self.root, cpu0 + f"cache/{idx}/size", size + "\n")
        with mock.patch.multiple(lhw, SYS=os.path.join(self.root, "sys"), PROC=os.path.join(self.root, "proc")):
            cpu = lhw._cpu()
            self.assertEqual(lhw.cpu_name(), "12th Gen Intel(R) Core(TM) i7-12700H")
        self.assertEqual(cpu["maxMhz"], 4700)
        self.assertEqual((cpu["l2"], cpu["l3"]), (1280, 24576))
        self.assertEqual(lhw._cache_kb("12M"), 12288)

    def test_lsblk(self):
        disks = lhw.lsblk_disks(json.loads(fixture("linux", "lsblk.json")))
        self.assertEqual([d["id"] for d in disks], ["sda", "sdb", "nvme0n1"])   # no loop, rom or zram
        sda, sdb, nvme = disks
        self.assertEqual((sda["media"], sda["bus"], sda["name"]), ("HDD", "SATA", "WDC WD10EZEX-08WN4A0"))
        self.assertEqual((sdb["media"], sdb["size"]), ("SSD", 500107862016))
        self.assertEqual((nvme["bus"], nvme["media"]), ("NVMe", "SSD"))
        self.assertEqual(lhw.lsblk_disks(None), [])

    def test_lspci(self):
        names = lhw.lspci_names(fixture("linux", "lspci.txt"))
        self.assertEqual(names["0000:00:02.0"], "Intel Iris Xe Graphics")
        self.assertEqual(names["0000:01:00.0"], "NVIDIA GeForce RTX 3060 Mobile / Max-Q")
        self.assertEqual(names["0000:03:00.0"], "AMD Radeon RX 6800/6800 XT / 6900 XT")
        self.assertNotIn("0000:00:1f.3", names)          # audio is not a display controller

    def test_gpu_names_without_lspci(self):
        self.assertTrue(lhw.fallback_gpu_name("10de", "2520").startswith("NVIDIA"))
        self.assertIn("RX", lhw.fallback_gpu_name("1002", "73bf", 16 * GB))         # dedicated
        self.assertNotIn("RX", lhw.fallback_gpu_name("1002", "1681", 512 * 1024 ** 2))   # an APU's carve-out
        self.assertTrue(lhw.fallback_gpu_name("8086", "46a6").startswith("Intel"))

    def test_gpus_from_sysfs(self):
        dev = "sys/class/drm/card1/device/"
        write(self.root, dev + "vendor", "0x1002\n")
        write(self.root, dev + "device", "0x73bf\n")
        write(self.root, dev + "mem_info_vram_total", str(16 * GB))
        write(self.root, "sys/class/drm/card1-DP-1/status", "connected\n")
        write(self.root, "sys/class/drm/card1-DP-1/edid", edid())
        write(self.root, "sys/class/drm/card1-HDMI-A-1/status", "disconnected\n")
        with mock.patch.object(lhw, "SYS", os.path.join(self.root, "sys")), mock.patch.object(lhw, "_lspci", return_value={}):
            gpus = lhw.gpus()
            mons, sizes, conn = lhw.monitors()
        self.assertEqual(len(gpus), 1)
        self.assertEqual(gpus[0]["pnp"], "PCI\\VEN_1002&DEV_73BF")
        self.assertEqual(gpus[0]["ram"], 16 * GB)
        self.assertEqual(mons, [{"inst": "DP-1", "name": "DELL U2720Q", "maker": "DEL", "code": "D0B4"}])
        self.assertEqual(sizes, [{"inst": "DP-1", "w": 60, "h": 34}])
        self.assertEqual(conn, [{"inst": "DP-1", "tech": 10}])

    def test_edid(self):
        e = lhw.parse_edid(edid())
        self.assertEqual((e["maker"], e["code"], e["name"], e["w"], e["h"]), ("DEL", "D0B4", "DELL U2720Q", 60, 34))
        self.assertIsNone(lhw.parse_edid(b"\x00" * 128))
        self.assertIsNone(lhw.parse_edid(b""))
        self.assertEqual(lhw.connector_tech("card0-eDP-1"), 11)
        self.assertEqual(lhw.connector_tech("card0-HDMI-A-1"), 5)

    def test_xrandr(self):
        ds = lhw.xrandr_displays(fixture("linux", "xrandr.txt"))
        self.assertEqual([d["device"] for d in ds], ["eDP-1", "DP-1"])
        edp, dp = ds
        self.assertEqual((edp["x"], edp["y"], edp["w"], edp["h"], edp["hz"], edp["primary"]), (2560, 360, 1920, 1080, 144, False))
        self.assertEqual((dp["w"], dp["h"], dp["hz"], dp["primary"], dp["mons"]), (2560, 1440, 165, True, ["DP-1"]))
        self.assertEqual(lhw.xrandr_displays(""), [])

    def test_sound_cards(self):
        self.assertEqual(lhw.asound_cards(fixture("linux", "asound_cards.txt")),
                         ["HDA Intel PCH", "HDA NVidia", "USB Headset"])

    def test_whole_disk(self):
        write(self.root, "sys/class/block/nvme0n1/size", "100\n")
        write(self.root, "sys/class/block/nvme0n1p2/partition", "2\n")
        with mock.patch.object(lhw, "SYS", os.path.join(self.root, "sys")):
            self.assertEqual(lhw.whole_disk("nvme0n1"), "nvme0n1")
            # a partition folder that is not inside its disk's (no links in this fixture) still answers a name
            self.assertTrue(lhw.whole_disk("/dev/nvme0n1p2"))

    def test_missing_tools(self):
        with mock.patch("shutil.which", return_value=None):
            self.assertIsNone(lhw._lsblk())
            self.assertEqual(lhw._lspci(), {})
            with mock.patch.dict(os.environ, {"DISPLAY": ":0"}):
                self.assertEqual(lhw.displays(), [])

    def test_query_on_an_empty_system(self):
        empty = os.path.join(self.root, "nothing")
        with mock.patch.multiple(lhw, SYS=empty, PROC=empty, ETC=empty), mock.patch("shutil.which", return_value=None):
            q = lhw.query()
        for key in ("maker", "model", "gpus", "disks", "monitors", "monSizes", "monConn", "ram", "cpu", "os", "nets",
                    "audio", "chassis", "sysDisk"):
            self.assertIn(key, q)
        self.assertEqual((q["gpus"], q["disks"], q["monitors"]), ([], [], []))
        self.assertEqual(lhw.sys_drive(), "/")


# ============================================================================================ Linux: sensors
class LinuxSensors(TempRoot):
    def hwmon(self, n, name, files):
        base = f"hwmon/hwmon{n}/"
        write(self.root, base + "name", name + "\n")
        for k, v in files.items():
            write(self.root, base + k, f"{v}\n")

    def test_cpu_temperature_and_fan(self):
        self.hwmon(0, "acpitz", {"temp1_input": 27800})
        self.hwmon(1, "coretemp", {"temp1_input": 54000, "temp1_label": "Package id 0", "temp2_input": 50000,
                                   "temp2_label": "Core 0"})
        self.hwmon(2, "amdgpu", {"fan1_input": 900})                     # a graphics card's fan is not the CPU's
        self.hwmon(3, "nct6798", {"fan1_input": 0, "fan2_input": 1100})
        chips = lsn.hwmons(os.path.join(self.root, "hwmon"))
        self.assertEqual(lsn.cpu_temp(chips), (54.0, "hwmon"))
        self.assertEqual(lsn.cpu_fan(chips), 1100)

    def test_amd_tdie_and_acpi_fallback(self):
        self.hwmon(0, "k10temp", {"temp1_input": 61250, "temp1_label": "Tctl", "temp3_input": 58000, "temp3_label": "Tccd1"})
        self.assertEqual(lsn.cpu_temp(lsn.hwmons(os.path.join(self.root, "hwmon"))), (61.2, "hwmon"))
        shutil.rmtree(os.path.join(self.root, "hwmon"))
        self.hwmon(0, "acpitz", {"temp1_input": 27800, "temp2_input": 47000})   # 27.8 °C is a placeholder
        self.assertEqual(lsn.cpu_temp(lsn.hwmons(os.path.join(self.root, "hwmon"))), (47.0, "acpi"))
        self.assertEqual(lsn.cpu_temp([]), (None, None))

    def test_amdgpu_and_intel(self):
        amd = "drm/card0/device/"
        write(self.root, amd + "vendor", "0x1002\n")
        write(self.root, amd + "mem_info_vram_total", f"{16 * GB}\n")
        write(self.root, amd + "mem_info_vram_used", f"{2 * GB}\n")
        write(self.root, amd + "gpu_busy_percent", "42\n")
        for k, v in {"temp1_input": 51000, "temp1_label": "edge", "temp2_input": 66000, "temp2_label": "junction",
                     "power1_average": 123000000, "freq1_input": 2100000000, "pwm1": 128}.items():
            write(self.root, amd + "hwmon/hwmon5/" + k, f"{v}\n")
        intel = "drm/card1/"
        write(self.root, intel + "device/vendor", "0x8086\n")
        write(self.root, intel + "gt_act_freq_mhz", "1300\n")
        got = lsn.gpu_read(os.path.join(self.root, "drm"))
        self.assertEqual(got["gpu"], 42.0)
        self.assertEqual((got["vram"], got["vramTotal"]), (2.0, 16))
        self.assertEqual((got["gpuTemp"], got["gpuHotspot"], got["gpuPower"]), (51, 66, 123))
        self.assertEqual((got["gpuClock"], got["fanGpu"], got["gpuState"]), (2.1, 50, "active"))
        self.assertNotIn("gpus", got)                                     # one dedicated card

    def test_sleeping_nvidia_is_not_woken(self):
        nv = "drm/card0/device/"
        write(self.root, nv + "vendor", "0x10de\n")
        write(self.root, nv + "power/runtime_status", "suspended\n")
        with mock.patch.object(lsn, "_nv") as nvml:
            got = lsn.gpu_read(os.path.join(self.root, "drm"))
        nvml.assert_not_called()
        self.assertEqual(got.get("gpuState"), "asleep")

    def test_battery(self):
        write(self.root, "ps/AC/type", "Mains\n")
        for k, v in {"type": "Battery", "status": "Discharging", "power_now": 9500000, "energy_full_design": 57000000,
                     "energy_full": 51300000, "cycle_count": 120}.items():
            write(self.root, "ps/BAT0/" + k, f"{v}\n")
        got = lsn.battery(os.path.join(self.root, "ps"))
        self.assertEqual(got, {"batteryPower": -9.5, "batteryHealth": 90, "batteryDesignWh": 57.0, "batteryFullWh": 51.3,
                               "batteryCycles": 120})
        self.assertEqual(lsn.battery(os.path.join(self.root, "none")), {})

    def test_wifi(self):
        self.assertEqual(lsn.wifi_signal(fixture("linux", "proc_net_wireless.txt")), 80)
        self.assertIsNone(lsn.wifi_signal(""))

    def test_rapl(self):
        write(self.root, "rapl/energy_uj", "1000000\n")
        write(self.root, "rapl/max_energy_range_uj", "262143328850\n")
        lsn._rapl.update(e=None, t=None, max=None)
        self.addCleanup(lsn._rapl.update, e=None, t=None, max=None)
        with mock.patch.object(lsn, "time", mock.Mock(monotonic=mock.Mock(side_effect=[100.0, 101.0]))):
            self.assertIsNone(lsn.cpu_power(os.path.join(self.root, "rapl")))          # the first reading
            write(self.root, "rapl/energy_uj", "16000000\n")
            self.assertEqual(lsn.cpu_power(os.path.join(self.root, "rapl")), 15.0)
        self.assertIsNone(lsn.cpu_power(os.path.join(self.root, "no-rapl")))          # root-only / absent

    def test_read_on_an_empty_system(self):
        empty = os.path.join(self.root, "nothing")
        with mock.patch.multiple(lsn, SYS=empty, PROC=empty):
            got = lsn.read()
        self.assertFalse(lsn.NATIVE)
        for k in ("cpuTemp", "gpu", "batteryPower", "wifiSignal", "fanCpu"):
            self.assertNotIn(k, got)


# ============================================================================================ macOS
class MacHwinfo(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(fixture("macos", "system_profiler.json"))

    def test_build(self):
        q = mhw.build(self.data)
        self.assertEqual((q["maker"], q["model"], q["family"], q["chassis"]), ("Apple Inc.", "Mac14,9", "MacBook Pro", [10]))
        self.assertEqual(q["cpu"]["name"], "Apple M2 Pro")
        g = q["gpus"][0]
        self.assertEqual((g["name"], g["w"], g["h"], g["hz"]), ("Apple M2 Pro", 3456, 2234, 120))
        self.assertEqual([m["inst"] for m in q["monitors"]], ["610-a050", "10ac-d0b4"])
        self.assertEqual(q["monitors"][0]["maker"], "APP")
        self.assertEqual([c["tech"] for c in q["monConn"]], [11, 10])
        self.assertEqual(q["ram"], [{"cap": 16 * GB, "speed": None, "maker": "Micron", "part": "", "slot": None, "type": 35}])
        self.assertEqual(q["disks"], [{"id": "disk0", "name": "APPLE SSD AP0512Z", "media": "SSD", "bus": "NVMe",
                                       "size": 500277790720, "health": "Healthy"}])
        self.assertEqual(q["sysDisk"], "disk0")
        self.assertEqual(q["audio"], ["MacBook Pro Microphone", "MacBook Pro Speakers"])

    def test_helpers(self):
        self.assertEqual(mhw.size_bytes("1536 MB"), 1536 * 1024 ** 2)
        self.assertIsNone(mhw.size_bytes(None))
        self.assertEqual(mhw.chassis_of("iMac"), [13])
        self.assertEqual(mhw.chassis_of("Mac mini"), [35])
        self.assertEqual(mhw.chassis_of("Mac Studio"), [3])
        ports = mhw.hardware_ports("Hardware Port: Wi-Fi\nDevice: en0\nEthernet Address: aa\n\nHardware Port: Thunderbolt Bridge\nDevice: bridge0\n")
        self.assertEqual(ports, {"en0": "Wi-Fi", "bridge0": "Thunderbolt Bridge"})
        self.assertEqual(mhw.build({})["gpus"], [])

    def test_virtual_mac_disk_and_startup_volume(self):
        """A virtual Mac lists no NVMe / SATA drive (CI showed "Disk GB"): the startup volume's drive stands in, and
        Home names the volume ("Macintosh HD", not "Drive C:")."""
        data = {"SPNVMeDataType": [], "SPStorageDataType": [
            {"_name": "Data", "bsd_name": "disk3s5", "mount_point": "/System/Volumes/Data", "size_in_bytes": 107374182400},
            {"_name": "Macintosh HD", "bsd_name": "disk3s1s1", "mount_point": "/", "size_in_bytes": 107374182400,
             "physical_drive": {"device_name": "Apple Virtual Disk", "is_internal_disk": "yes", "medium_type": "ssd",
                                "protocol": "VirtIO"}}]}
        q = mhw.build(data)
        self.assertEqual(q["disks"], [{"id": "disk3", "name": "Apple Virtual Disk", "media": "SSD", "bus": "VirtIO",
                                       "size": 107374182400, "health": "Unknown"}])
        self.assertEqual((q["sysDisk"], q["sysVol"]), ("disk3", "Macintosh HD"))
        self.assertIsNone(mhw.build({})["sysVol"])
        self.assertEqual(len(mhw.build(self.data)["disks"]), 1)                 # a real Mac: its NVMe drive, as before

    def test_missing_tools(self):
        with mock.patch("shutil.which", return_value=None):
            self.assertEqual(mhw.profiler(), {})
            self.assertIsNone(mhw.sysctl("machdep.cpu.brand_string"))
            self.assertIsNone(mhw.cpu_name())
            self.assertEqual(mhw.disks(), [])
        self.assertEqual(mhw.sys_drive(), "/")


class MacSensors(unittest.TestCase):
    def test_accelerators(self):
        got = msn.parse_accelerators(plistlib.loads(fixture("macos", "ioreg_accelerator.plist", mode="rb")))
        self.assertEqual(got, {"igpu": 4.0, "gpu": 37.0, "vram": 1.5, "vramTotal": 8, "gpuState": "active"})
        apple = msn.parse_accelerators([{"IOClass": "AGXAcceleratorG14X", "PerformanceStatistics": {"Device Utilization %": 12}}])
        self.assertEqual(apple, {"igpu": 12.0, "gpu": 12.0, "gpuState": "integrated"})
        self.assertEqual(msn.parse_accelerators([]), {})

    def test_battery(self):
        got = msn.parse_battery(plistlib.loads(fixture("macos", "ioreg_battery.plist", mode="rb")))
        self.assertEqual(got, {"batteryPower": -12.4, "batteryHealth": 91, "batteryDesignWh": 59.4, "batteryFullWh": 54.3,
                               "batteryCycles": 187})
        self.assertEqual(msn.parse_battery([]), {})

    def test_wifi_scale(self):
        self.assertEqual(msn.rssi_to_percent(-60), 80)
        self.assertEqual(msn.rssi_to_percent(-40), 100)
        self.assertEqual(msn.rssi_to_percent(-110), 0)
        self.assertIsNone(msn.rssi_to_percent(0))

    def test_missing_ioreg(self):
        msn._cache.clear()
        self.addCleanup(msn._cache.clear)
        with mock.patch("shutil.which", return_value=None):
            self.assertEqual(msn._ioreg(["-r"]), [])
            got = msn.read()
        self.assertFalse(msn.NATIVE)
        for k in ("gpu", "batteryPower", "cpuTemp", "cpuFreq"):     # no CPU temperature or clock without root
            self.assertNotIn(k, got)


@unittest.skipUnless(sys.platform == "darwin", "this Mac's own system_profiler and ioreg: macOS only")
class ThisMac(unittest.TestCase):
    def test_system_disk_and_sensors(self):
        """The real reading (CI: a virtual Mac): the system disk has a name and a size, and the sensors never fail."""
        q = mhw.build(mhw.profiler())
        sysd = next((d for d in q["disks"] if d["id"] == q["sysDisk"]), None)
        msn._cache.clear()
        got = msn.read()
        print(f"\n[macos] disks: {q['disks']}; startup volume: {q['sysVol']}; sensors: {got}", file=sys.stderr)
        self.assertIsNotNone(sysd)
        self.assertTrue(sysd["name"] and sysd["size"], sysd)
        self.assertNotIn("cpuTemp", got)


if __name__ == "__main__":
    unittest.main()
