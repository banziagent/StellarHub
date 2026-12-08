"""4.0.0: the disks' health on Linux without root (stellarhub/platform/linux/hwinfo.py, base.hwinfo.disk_health). It
was always "Unknown": now smartctl when this user may open the device, else UDisks (which reads SMART as root and lets
anyone read the verdict). Live Monitor > Disks shows a drive with a verdict as Windows' SMART card, and Health over time
keeps its wear and hours; a drive with none says "Not available" with the reason (the page's side is in
tests/test_ui_posix_paths.py). The parsers run on every system; on a real Linux (CI) the machine's own disks are read
too, which must never fail."""
import json
import sys
import time
import unittest
from unittest import mock

from stellarhub.platform.linux import hwinfo as lhw

NVME_OK = {"smartctl": {"exit_status": 0}, "smart_status": {"passed": True}, "temperature": {"current": 41},
           "nvme_smart_health_information_log": {"critical_warning": 0, "percentage_used": 3, "available_spare": 100,
                                                 "power_on_hours": 1204, "media_errors": 0}}
NVME_SPARE_LOW = dict(NVME_OK, nvme_smart_health_information_log={"critical_warning": 1, "percentage_used": 97,
                                                                    "available_spare": 4, "power_on_hours": 30000,
                                                                    "media_errors": 2})
SATA_PAST = {"smartctl": {"exit_status": 32}, "smart_status": {"passed": True}, "power_on_time": {"hours": 8800},
             "temperature": {"current": 33}}
SATA_FAILING = {"smartctl": {"exit_status": 8}, "smart_status": {"passed": False}}
DENIED = {"smartctl": {"exit_status": 2, "messages": [{"string": "Smartctl open device: /dev/nvme0 failed: Permission denied"}]}}

UDISKS = """/org/freedesktop/UDisks2/block_devices/sda:
  org.freedesktop.UDisks2.Block:
    Configuration:              []
    Device:                     /dev/sda
    Drive:                      '/org/freedesktop/UDisks2/drives/Samsung_SSD_860_EVO_500GB_S3Z1'
    Symlinks:                   /dev/disk/by-id/ata-Samsung_SSD_860_EVO_500GB_S3Z1
                                /dev/disk/by-path/pci-0000:00:17.0-ata-1
/org/freedesktop/UDisks2/block_devices/sda1:
  org.freedesktop.UDisks2.Block:
    Device:                     /dev/sda1
    Drive:                      '/org/freedesktop/UDisks2/drives/Samsung_SSD_860_EVO_500GB_S3Z1'
  org.freedesktop.UDisks2.Partition:
    Number:                     1
/org/freedesktop/UDisks2/block_devices/nvme0n1:
  org.freedesktop.UDisks2.Block:
    Device:                     /dev/nvme0n1
    Drive:                      '/org/freedesktop/UDisks2/drives/WD_BLACK_SN850X_2000GB_2233'
/org/freedesktop/UDisks2/block_devices/sdb:
  org.freedesktop.UDisks2.Block:
    Device:                     /dev/sdb
    Drive:                      '/org/freedesktop/UDisks2/drives/Kingston_DataTraveler_3.0'
/org/freedesktop/UDisks2/drives/Samsung_SSD_860_EVO_500GB_S3Z1:
  org.freedesktop.UDisks2.Drive:
    Model:                      Samsung SSD 860 EVO 500GB
  org.freedesktop.UDisks2.Drive.Ata:
    SmartEnabled:               true
    SmartFailing:               false
    SmartNumAttributesFailing:  0
    SmartNumBadSectors:         0
    SmartPowerOnSeconds:        31708800
    SmartSupported:             true
    SmartTemperature:           306.15
    SmartUpdated:               1765180000
/org/freedesktop/UDisks2/drives/WD_BLACK_SN850X_2000GB_2233:
  org.freedesktop.UDisks2.Drive:
    Model:                      WD_BLACK SN850X 2000GB
  org.freedesktop.UDisks2.NVMe.Controller:
    ControllerID:               8224
    SmartCriticalWarning:       spare, temperature
    SmartPowerOnHours:          2100
    SmartSelftestStatus:
    SmartTemperature:           318
    SmartUpdated:               1765180000
    State:                      live
/org/freedesktop/UDisks2/drives/Kingston_DataTraveler_3.0:
  org.freedesktop.UDisks2.Drive:
    Model:                      DataTraveler 3.0
  org.freedesktop.UDisks2.Drive.Ata:
    SmartEnabled:               false
    SmartUpdated:               0
"""


class Smartctl(unittest.TestCase):
    def test_verdicts_and_counters(self):
        self.assertEqual(lhw.smartctl_health(NVME_OK), {"health": "Healthy", "src": "smartctl", "wear": 3, "hours": 1204,
                                                        "mediaErr": 0, "spare": 100, "temp": 41})
        self.assertEqual(lhw.smartctl_health(NVME_SPARE_LOW)["health"], "Warning")      # critical warning: spare low
        self.assertEqual(lhw.smartctl_health(SATA_PAST), {"health": "Warning", "src": "smartctl", "hours": 8800, "temp": 33})
        self.assertEqual(lhw.smartctl_health(SATA_FAILING)["health"], "Unhealthy")

    def test_a_device_it_may_not_open_is_no_answer(self):
        for x in (DENIED, {}, None, {"smartctl": {"exit_status": 0}}, "text"):
            self.assertIsNone(lhw.smartctl_health(x), x)


class UDisks(unittest.TestCase):
    def test_sata_and_nvme_whole_disks_only(self):
        got = lhw.udisks_health(lhw.udisks_dump(UDISKS))
        self.assertEqual(got, {"sda": {"health": "Healthy", "src": "udisks", "hours": 8808, "temp": 33},
                               "nvme0n1": {"health": "Warning", "src": "udisks", "hours": 2100, "temp": 45}})
        # a USB stick without SMART, and the partition sda1, have no verdict of their own

    def test_nvme_without_warnings_and_a_failing_sata(self):
        text = (UDISKS.replace("SmartCriticalWarning:       spare, temperature", "SmartCriticalWarning:       ")
                .replace("SmartFailing:               false", "SmartFailing:               true"))
        got = lhw.udisks_health(lhw.udisks_dump(text))
        self.assertEqual((got["nvme0n1"]["health"], got["sda"]["health"]), ("Healthy", "Unhealthy"))
        self.assertEqual(lhw.udisks_health(lhw.udisks_dump("")), {})


class Sources(unittest.TestCase):
    """disk_health(): smartctl first; a refusal sends every disk to UDisks; nothing installed: {}."""

    def run_with(self, tools, answers):
        def which(name):
            return f"/usr/bin/{name}" if name in tools else None

        def run(cmd, timeout=15):
            out = answers.get(cmd[-1] if cmd[0].endswith("smartctl") else "dump")
            if out is None:
                return None
            code, text = out
            return mock.Mock(returncode=code, stdout=text)
        with mock.patch("shutil.which", side_effect=which), mock.patch.object(lhw, "_run", side_effect=run):
            return lhw.disk_health(["nvme0n1", "sda"])

    def test_smartctl_when_allowed(self):
        got = self.run_with({"smartctl", "udisksctl"}, {"/dev/nvme0n1": (0, json.dumps(NVME_OK)),
                                                         "/dev/sda": (32, json.dumps(SATA_PAST)), "dump": (0, UDISKS)})
        self.assertEqual({k: v["src"] for k, v in got.items()}, {"nvme0n1": "smartctl", "sda": "smartctl"})

    def test_refused_goes_to_udisks(self):
        got = self.run_with({"smartctl", "udisksctl"}, {"/dev/nvme0n1": (2, json.dumps(DENIED)), "dump": (0, UDISKS)})
        self.assertEqual({k: v["src"] for k, v in got.items()}, {"nvme0n1": "udisks", "sda": "udisks"})

    def test_nothing_installed(self):
        self.assertEqual(self.run_with(set(), {}), {})
        self.assertEqual(self.run_with({"udisksctl"}, {"dump": (1, "")}), {})

    def test_odd_ids_are_never_passed_to_a_command(self):
        seen = []
        with mock.patch("shutil.which", return_value="/usr/bin/smartctl"), \
                mock.patch.object(lhw, "_run", side_effect=lambda cmd, timeout=15: seen.append(cmd)):
            lhw.disk_health(["../etc/passwd", "sda; rm", "sda"])
        self.assertEqual([c[-1] for c in seen if c[-1].startswith("/dev/")], ["/dev/sda"])


class Engine(unittest.TestCase):
    ROWS = [{"id": "nvme0n1", "name": "WD_BLACK SN850X", "media": "SSD", "bus": "NVMe", "size": 2e12, "health": "Unknown"},
            {"id": "sdb", "name": "USB stick", "media": "SSD", "bus": "USB", "size": 3e10, "health": "Unknown"}]

    def parts(self):
        hw = mock.Mock()
        hw.disks.return_value = [dict(r) for r in self.ROWS]
        hw.disk_health.return_value = {"nvme0n1": lhw.smartctl_health(NVME_OK)}
        fs, sn = mock.Mock(), mock.Mock()
        fs.drives.return_value = []
        sn.disk_temps.return_value = {"nvme0n1": {"temp": 44, "tempLimit": 82}}
        return {"hwinfo": hw, "fs": fs, "sensors": sn}

    def test_live_monitor_gets_the_smart_card(self):
        from stellarhub.engine import monitor
        with mock.patch.object(monitor._platform, "get", side_effect=self.parts().__getitem__):
            nv, usb = monitor._disks_posix()["physical"]
        self.assertEqual((nv["health"], nv["smart"], nv["noSmart"], nv["wear"], nv["hours"], nv["temp"], nv["tempLimit"]),
                         ("Healthy", True, False, 3, 1204, 41, 82))
        self.assertEqual((usb["health"], usb["smart"], usb["noSmart"]), ("Unknown", False, True))

    def test_health_over_time_keeps_wear_and_hours(self):
        from stellarhub import platform
        from stellarhub.engine import health
        with mock.patch.object(platform, "get", side_effect=self.parts().__getitem__), \
                mock.patch.object(health, "_admin", return_value=False):
            got = {v["n"]: v for v in health._read_disks_posix().values()}
        nv = got["WD_BLACK SN850X"]
        self.assertEqual((nv["h"], nv["w"], nv["poh"], nv["t"], nv["me"], nv["sp"]), ("Healthy", 3, 1204, 41, 0, 100))
        self.assertEqual((got["USB stick"]["h"], got["USB stick"]["w"]), ("Unknown", None))

    def test_macos_says_nothing_more(self):
        from stellarhub.platform.macos import hwinfo as mhw
        self.assertEqual(mhw.disk_health(["disk0"]), {})


@unittest.skipUnless(sys.platform.startswith("linux"), "this machine's disks: Linux only")
class ThisLinux(unittest.TestCase):
    def test_reads_without_failing(self):
        t0 = time.monotonic()
        got = lhw.disk_health()
        print(f"\n[disk health] {got} in {time.monotonic() - t0:.1f} s (disks: {[d['id'] for d in lhw.disks()]})")
        self.assertIsInstance(got, dict)
        for k, v in got.items():
            self.assertIn(v["health"], ("Healthy", "Warning", "Unhealthy"), k)
            self.assertIn(v["src"], ("smartctl", "udisks"))
        self.assertLess(time.monotonic() - t0, 60)


if __name__ == "__main__":
    unittest.main()
