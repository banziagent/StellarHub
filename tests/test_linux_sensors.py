"""4.0.0 (plan 2.6): Linux's sensors from hwmon / sysfs (stellarhub/platform/linux/sensors.py) on fake /sys trees of
real machines (tests/fixtures/platform/linux/hwmon_machines.json): the CPU temperature, fan and power, the graphics
cards (amdgpu, i915, a sleeping or idle dedicated card left alone), the drives' temperature, and telemetry's sample
with them, in the same keys and units as on Windows. Pure file reading: runs on every system. On a real Linux (CI) it
also reads the machine's own /sys, which must never fail (a VM has no sensors: None)."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

from stellarhub.platform.linux import sensors as lsn

FIX = os.path.join(os.path.dirname(__file__), "fixtures", "platform", "linux", "hwmon_machines.json")
with open(FIX, encoding="utf-8") as _fh:
    MACHINES = json.load(_fh)


def build(root, machine):
    """Write MACHINES[machine] under `root` (a /sys); its links are symlinks where allowed, else copies."""
    spec = MACHINES[machine]
    for rel, text in spec["files"].items():
        path = os.path.join(root, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="ascii", newline="\n") as fh:
            fh.write(f"{text}\n" if text else "")
    for rel, target in spec.get("links", {}).items():
        path, src = os.path.join(root, *rel.split("/")), os.path.join(root, *target.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        try:
            os.symlink(src, path, target_is_directory=True)
        except (OSError, NotImplementedError):
            shutil.copytree(src, path)


class Machine(unittest.TestCase):
    MACHINE = None

    def setUp(self):
        self.sys = tempfile.mkdtemp(prefix="sh_sys_")
        self.addCleanup(shutil.rmtree, self.sys, True)
        build(self.sys, self.MACHINE)
        lsn.forget()
        self.addCleanup(lsn.forget)
        lsn.gpu_wanted(True)
        self.addCleanup(lsn.gpu_wanted, True)
        lsn._rapl.update(e=None, t=None, max=None)
        self.addCleanup(lsn._rapl.update, e=None, t=None, max=None)
        patch = mock.patch.multiple(lsn, SYS=self.sys, PROC=os.path.join(self.sys, "no-proc"))
        patch.start()
        self.addCleanup(patch.stop)

    def put(self, rel, text):
        with open(os.path.join(self.sys, *rel.split("/")), "w", encoding="ascii") as fh:
            fh.write(f"{text}\n")


class IntelLaptop(Machine):
    MACHINE = "intel_laptop"

    def test_cpu(self):
        got = lsn.read()
        self.assertEqual((got["cpuTemp"], got["cpuTempSrc"]), (52.0, "hwmon"))     # coretemp's package, not ACPI
        self.assertEqual(got["fanCpu"], 2905)                                     # thinkpad_acpi's fan
        self.assertNotIn("cpuPower", got)                                         # RAPL is root-only here

    def test_sleeping_nvidia_is_left_alone(self):
        with mock.patch.object(lsn, "_nv") as nvml, mock.patch.object(lsn, "_smi_read") as smi:
            got = lsn.read()
        nvml.assert_not_called()
        smi.assert_not_called()
        self.assertEqual(got["gpuState"], "asleep")
        self.assertNotIn("gpu", got)
        self.assertNotIn("igpu", got)                                             # i915: a clock, no usage without root

    def test_battery_and_nvme(self):
        got = lsn.read()
        self.assertEqual((got["batteryPower"], got["batteryHealth"], got["batteryCycles"]), (-7.4, 85, 212))
        self.assertEqual(lsn.disk_temps(), {"nvme0n1": {"temp": 39, "tempLimit": 85}})
        self.assertEqual(lsn.disk_temps(["sda"]), {})

    def test_files_are_found_once(self):
        lsn.read()
        with mock.patch.object(lsn, "_ls", side_effect=AssertionError("listed a folder again")):
            self.put("class/hwmon/hwmon4/temp1_input", 67000)
            self.assertEqual(lsn.read()["cpuTemp"], 67.0)                         # the same file, read again
        with mock.patch.object(lsn, "time", mock.Mock(monotonic=mock.Mock(return_value=lsn.time.monotonic() + lsn.DISCOVER_EVERY + 1))):
            shutil.rmtree(os.path.join(self.sys, "class", "hwmon", "hwmon4"))      # the driver went away
            self.assertEqual(lsn.read()["cpuTempSrc"], "acpi")                    # looked again: ACPI's 48 °C
            self.assertEqual(lsn.read()["cpuTemp"], 48.0)


class AmdDesktop(Machine):
    MACHINE = "amd_desktop"

    def test_cpu(self):
        got = lsn.read()
        self.assertEqual(got["cpuTemp"], 61.2)                                    # Tctl
        self.assertEqual(got["fanCpu"], 1104)                                     # the fan labelled CPU, not the card's

    def test_radeon(self):
        got = lsn.read()
        self.assertEqual((got["gpu"], got["vram"], got["vramTotal"]), (42.0, 2.0, 16))
        self.assertEqual((got["gpuTemp"], got["gpuHotspot"], got["gpuPower"]), (51, 66, 123))
        self.assertEqual((got["gpuClock"], got["fanGpu"], got["gpuState"]), (2.1, 50, "active"))
        self.assertNotIn("gpus", got)
        self.put("class/drm/card0/device/gpu_busy_percent", 97)                   # a desktop card: every sample
        self.assertEqual(lsn.read()["gpu"], 97.0)

    def test_drives(self):
        self.assertEqual(lsn.disk_temps(), {"nvme0n1": {"temp": 45, "tempLimit": 82}, "sda": {"temp": 31, "tempLimit": 60}})


class ZenLaptop(Machine):
    MACHINE = "zen_laptop"

    def test_cpu_power_from_zenpower(self):
        got = lsn.read()
        self.assertEqual((got["cpuTemp"], got["cpuPower"]), (71.5, 20.0))

    def test_idle_dedicated_card_is_read_seldom(self):
        t0 = lsn.time.monotonic()
        with mock.patch.object(lsn, "time", mock.Mock(monotonic=mock.Mock(return_value=t0))):
            got = lsn.read()
        self.assertEqual((got["gpu"], got["vramTotal"], got["gpuTemp"], got["igpu"]), (0.0, 8, 45, 12.0))
        self.put("class/drm/card0/device/gpu_busy_percent", 55)
        with mock.patch.object(lsn, "time", mock.Mock(monotonic=mock.Mock(return_value=t0 + 3))):
            self.assertEqual(lsn.read()["gpu"], 0.0)                              # idle: left alone so it can sleep
        with mock.patch.object(lsn, "time", mock.Mock(monotonic=mock.Mock(return_value=t0 + lsn.IDLE_EVERY + 1))):
            self.assertEqual(lsn.read()["gpu"], 55.0)
        self.put("class/drm/card0/device/gpu_busy_percent", 70)
        with mock.patch.object(lsn, "time", mock.Mock(monotonic=mock.Mock(return_value=t0 + lsn.IDLE_EVERY + 2))):
            self.assertEqual(lsn.read()["gpu"], 70.0)                             # in use: every sample
        self.put("class/drm/card0/device/power/runtime_status", "suspended")
        self.assertEqual(lsn.read()["gpuState"], "asleep")
        self.put("class/drm/card0/device/power/runtime_status", "active")
        lsn.gpu_wanted(False)                                                     # window hidden
        self.assertEqual(lsn.read()["gpuState"], "idle")


class CloudVm(Machine):
    MACHINE = "cloud_vm"

    def test_nothing_to_read_is_none(self):
        got = lsn.read()
        for k in ("cpuTemp", "cpuPower", "fanCpu", "gpu", "gpuState", "gpuTemp", "batteryPower", "wifiSignal"):
            self.assertNotIn(k, got)
        self.assertEqual(lsn.disk_temps(), {})

    def test_telemetry_sample_on_linux(self):
        """telemetry's sample with Linux's sensors: the Windows keys, None where there is no reading."""
        from stellarhub.engine import telemetry
        s = telemetry.Sampler(lambda _v: None)
        s._sensors, s._native = lsn, False
        v = s.sample()
        for k in ("cpuTemp", "gpuTemp", "fanCpu", "cpuPower", "vram", "gpuState"):
            self.assertIn(k, v)
            self.assertIsNone(v[k])
        self.assertGreater(v["ramTotal"], 0)


class AmdTelemetry(Machine):
    MACHINE = "amd_desktop"

    def test_telemetry_sample_has_the_temperatures(self):
        from stellarhub.engine import telemetry
        s = telemetry.Sampler(lambda _v: None)
        s._sensors, s._native = lsn, False
        v = s.sample()
        self.assertEqual((v["cpuTemp"], v["cpuTempSrc"], v["gpuTemp"], v["gpu"], v["vramTotal"]), (61.2, "hwmon", 51, 42.0, 16))
        with mock.patch.object(lsn, "_nv_close") as close:
            s.set_active(False)
        close.assert_called_once()                                                # hidden: NVML let go of


class LiveMonitorDisks(Machine):
    MACHINE = "amd_desktop"

    def test_disks_carry_their_temperature(self):
        """Live Monitor > Disks on macOS / Linux: each drive with the temperature it reports (no SMART otherwise)."""
        from stellarhub.engine import monitor
        hw = mock.Mock()
        hw.disks.return_value = [{"id": "nvme0n1", "name": "WD_BLACK SN850X", "media": "SSD", "bus": "NVMe", "size": 2e12,
                                  "health": "Unknown"},
                                 {"id": "sdb", "name": "USB stick", "media": "SSD", "bus": "USB", "size": 3e10, "health": "Unknown"}]
        hw.disk_health.return_value = {}          # no SMART without root here (tests/test_disk_health_posix.py)
        fs = mock.Mock()
        fs.drives.return_value = []
        parts = {"hwinfo": hw, "fs": fs, "sensors": lsn}
        with mock.patch.object(monitor._platform, "get", side_effect=parts.__getitem__):
            got = monitor._disks_posix()["physical"]
        self.assertEqual((got[0]["temp"], got[0]["tempLimit"], got[0]["noSmart"]), (45, 82, True))
        self.assertNotIn("temp", got[1])


class Caps(unittest.TestCase):
    def test_cpu_temperature_capability(self):
        from stellarhub.platform import caps
        self.assertEqual([caps.table(o)["features"]["sensors.cpuTemp"] for o in ("windows", "linux", "macos")],
                         [True, True, False])


class Nvidia(unittest.TestCase):
    def test_nvidia_smi_output(self):
        text = ("00000000:01:00.0, 34, 1210, 8188, 52, 31.45, 1530, 7001, 38\n"
                "00000000:02:00.0, [N/A], 10, 4096, 40, [N/A], 300, 405, [N/A]\n")
        got = lsn.parse_smi(text)
        self.assertEqual(got[(1, 0, 0)], {"gpu": 34.0, "vramUsed": 1.18, "vramTotal": 8, "temp": 52, "power": 31,
                                         "clock": 1.53, "memClock": 7.0, "fan": 38})
        self.assertEqual((got[(2, 0, 0)]["gpu"], got[(2, 0, 0)]["power"], got[(2, 0, 0)]["fan"]), (None, None, None))
        self.assertEqual(lsn.parse_smi(""), {})

    def test_smi_only_when_nvml_is_missing(self):
        dev = "/sys/devices/pci0000:00/0000:00:01.0/0000:01:00.0"      # never opened: the calls are stood in for
        nv = mock.Mock(missing=True)
        nv.read.return_value = None
        smi = {"gpu": 34.0, "vramUsed": 1.2, "vramTotal": 8, "temp": 52, "power": 31, "clock": 1.53, "fan": 38}
        with mock.patch.object(lsn, "_asleep", return_value=False), \
                mock.patch.object(lsn.os.path, "realpath", side_effect=lambda p: "/sys/bus/pci/drivers/nvidia" if p.endswith("driver") else p), \
                mock.patch.object(lsn, "_nv", return_value=nv), mock.patch.object(lsn, "_smi_read", return_value=smi) as run:
            got = lsn.nvidia_card(dev)
            run.assert_called_once_with((1, 0, 0))
            self.assertEqual((got["gpu"], got["temp"], got["vram"]), (34.0, 52, 1.2))
            nv.missing = False                                                 # NVML there: nvidia-smi is never run
            run.reset_mock()
            lsn.nvidia_card(dev)
            run.assert_not_called()


@unittest.skipUnless(sys.platform.startswith("linux"), "this machine's own /sys: Linux only")
class ThisLinux(unittest.TestCase):
    def test_reading_the_real_sys_never_fails(self):
        lsn.forget()
        got = lsn.read()
        self.assertIsInstance(got, dict)
        for k in ("cpuTemp", "gpuTemp", "cpuPower"):
            self.assertTrue(got.get(k) is None or isinstance(got[k], (int, float)), k)
        temps = lsn.disk_temps()
        chips = sorted({name for name, _f, _d in lsn.hwmons()})
        print(f"\n[linux sensors] hwmon chips: {chips or 'none'}; read(): {got}; disks: {temps}", file=sys.stderr)


if __name__ == "__main__":
    unittest.main()
