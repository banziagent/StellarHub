"""4.0.0 (macOS and Linux): Live Monitor > Disks puts the system's disk first there too.

monitor.js looked for the volume with the letter C (Windows) to know the system disk; macOS / Linux have no letters, so
no disk was ever first nor marked "system". hwinfo.disks() now marks the disk "/" is on ("system": True): Linux from
/proc/self/mounts through device mapper (or, for a "/dev/root", the device number of "/" in /sys/dev/block), macOS from
the startup volume's drive in system_profiler; the page puts that one first. Windows: the C: volume's disk, unchanged.
Parsing with fixtures and the page's own lines in Node: runs on every system."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from stellarhub.platform.linux import hwinfo as lhw
from stellarhub.platform.macos import hwinfo as mhw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def write(root, rel, text=""):
    path = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="ascii") as fh:
        fh.write(text)


class LinuxSystemDisk(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.sys = os.path.join(self.root, "sys")
        self.proc = os.path.join(self.root, "proc")
        dev = os.path.join(self.sys, "devices", "pci0000_00", "nvme", "nvme0n1")
        write(self.root, "sys/devices/pci0000_00/nvme/nvme0n1/size", "100\n")
        write(self.root, "sys/devices/pci0000_00/nvme/nvme0n1/nvme0n1p2/partition", "2\n")
        write(self.root, "sys/devices/virtual/block/dm-0/slaves/nvme0n1p2", "")
        os.makedirs(os.path.join(self.sys, "class", "block"), exist_ok=True)
        # what /sys/class/block's links point to (made with a stand-in for realpath: no links needed on any system)
        self.links = {
            os.path.join(self.sys, "class", "block", "nvme0n1"): dev,
            os.path.join(self.sys, "class", "block", "nvme0n1p2"): os.path.join(dev, "nvme0n1p2"),
            os.path.join(self.sys, "class", "block", "dm-0"): os.path.join(self.sys, "devices", "virtual", "block", "dm-0"),
            "/dev/mapper/vg-root": "/dev/dm-0",
        }
        for link in self.links:
            if link.startswith(self.sys):
                os.makedirs(link, exist_ok=True)
        real = os.path.realpath
        self.real = lambda p: self.links.get(p, self.links.get(os.path.normpath(p), real(p)))

    @staticmethod
    def stat(answer):
        """os.stat for "/" alone (os.path.exists keeps asking the real one)"""
        real = os.stat

        def fake(path, *a, **k):
            if path == "/":
                if isinstance(answer, Exception):
                    raise answer
                return answer
            return real(path, *a, **k)
        return fake

    def sys_disk(self, mounts):
        write(self.root, "proc/self/mounts", mounts)
        with mock.patch.multiple(lhw, SYS=self.sys, PROC=self.proc), mock.patch("os.path.realpath", side_effect=self.real):
            return lhw._sys_disk()

    def test_a_partition_and_device_mapper(self):
        self.assertEqual(self.sys_disk("/dev/nvme0n1p2 / ext4 rw 0 0\n"), "nvme0n1")
        self.assertEqual(self.sys_disk("/dev/mapper/vg-root / ext4 rw 0 0\n"), "nvme0n1")

    def test_a_device_the_system_does_not_list_is_not_a_disk(self):
        # "/dev/root" (cloud images, the CI runner): not "root"; the device number of "/" answers where it can
        with mock.patch("os.stat", side_effect=self.stat(OSError("no"))):
            self.assertIsNone(self.sys_disk("/dev/root / ext4 rw 0 0\n"))
            self.assertIsNone(self.sys_disk("proc /proc proc rw 0 0\n"))

    @unittest.skipUnless(hasattr(os, "major") and hasattr(os, "makedev"), "device numbers: POSIX only")
    def test_dev_root_through_the_device_number(self):
        st = mock.Mock(st_dev=os.makedev(8, 2))   # (8: fits every dev_t; macOS keeps 8 bits of major)
        self.links[os.path.join(self.sys, "dev", "block", "8:2")] = os.path.join(
            self.sys, "devices", "pci0000_00", "nvme", "nvme0n1", "nvme0n1p2")
        os.makedirs(os.path.join(self.sys, "class", "block", "nvme0n1p2"), exist_ok=True)
        with mock.patch("os.stat", side_effect=self.stat(st)):
            self.assertEqual(self.sys_disk("/dev/root / ext4 rw 0 0\n"), "nvme0n1")

    def test_disks_marks_only_the_system_one(self):
        two = [{"id": "sda", "name": "HDD"}, {"id": "nvme0n1", "name": "SSD"}]
        with mock.patch.object(lhw, "_lsblk", return_value=[dict(x) for x in two]), \
                mock.patch.object(lhw, "_sys_disk", return_value="nvme0n1"):
            got = lhw.disks()
        self.assertEqual([d.get("system") for d in got], [None, True])
        with mock.patch.object(lhw, "_lsblk", return_value=[dict(x) for x in two]), \
                mock.patch.object(lhw, "_sys_disk", side_effect=OSError):
            self.assertFalse(any(d.get("system") for d in lhw.disks()))


class MacSystemDisk(unittest.TestCase):
    ROOTVOL = {"_name": "Macintosh HD", "bsd_name": "disk3s1s1", "mount_point": "/",
               "physical_drive": {"device_name": "APPLE SSD AP0512Z", "is_internal_disk": "yes"}}

    def test_the_startup_volumes_drive(self):
        disks = [{"id": "disk4", "name": "Samsung SSD 990"}, {"id": "disk0", "name": "APPLE SSD AP0512Z"}]
        mhw.mark_system(disks, {"SPStorageDataType": [self.ROOTVOL]})
        self.assertEqual([d.get("system") for d in disks], [None, True])

    def test_the_only_disk_and_no_guessing(self):
        one = [{"id": "disk3", "name": "Apple Virtual Disk"}]
        self.assertTrue(mhw.mark_system(one, {"SPStorageDataType": [self.ROOTVOL]})[0]["system"])
        two = [{"id": "disk0", "name": "A"}, {"id": "disk4", "name": "B"}]
        self.assertFalse(any(d.get("system") for d in mhw.mark_system(two, {"SPStorageDataType": [self.ROOTVOL]})))
        self.assertEqual(mhw.mark_system([], {}), [])
        self.assertFalse(mhw.mark_system([{"id": "disk0", "name": "A"}], {})[0].get("system"))

    def test_disks_uses_it(self):
        data = {"SPNVMeDataType": [{"_items": [{"bsd_name": "disk0", "device_model": "APPLE SSD AP0512Z", "size_in_bytes": 5}]}],
                "SPStorageDataType": [self.ROOTVOL]}
        with mock.patch.object(mhw, "profiler", return_value=data):
            self.assertTrue(mhw.disks()[0]["system"])


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class PagePutsItFirst(unittest.TestCase):
    def order(self, os_name, d):
        with open(os.path.join(ROOT, "stellarhub", "ui", "js", "modules", "monitor.js"), encoding="utf-8") as fh:
            src = fh.read()
        i = src.index("const vAll = d.volumes || [];")
        j = src.index("\n", src.index("const phys = ", i))
        code = (f"const SH = {{ caps: {{ os: {json.dumps(os_name)} }} }}; const d = {json.dumps(d)};\n" + src[i:j]
                + "\nconsole.log(JSON.stringify({ sysNo: sysNo === undefined ? null : sysNo, ids: phys.map(x => x.id) }));")
        tmp = tempfile.mkdtemp()
        try:
            f = os.path.join(tmp, "t.js")
            with open(f, "w", encoding="utf-8") as fh:
                fh.write(code)
            r = subprocess.run(["node", f], capture_output=True, text=True, encoding="utf-8", timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            return json.loads(r.stdout.strip().splitlines()[-1])
        finally:
            shutil.rmtree(tmp, True)

    def test_posix_by_the_engines_mark(self):
        d = {"physical": [{"id": "sda"}, {"id": "nvme0n1", "system": True}], "volumes": [{"disk": None, "letter": "/"}]}
        self.assertEqual(self.order("linux", d), {"sysNo": "nvme0n1", "ids": ["nvme0n1", "sda"]})
        self.assertEqual(self.order("macos", {"physical": [{"id": "disk4"}, {"id": "disk0", "system": True}], "volumes": []}),
                         {"sysNo": "disk0", "ids": ["disk0", "disk4"]})
        self.assertEqual(self.order("linux", {"physical": [{"id": "sda"}, {"id": "sdb"}], "volumes": []}),
                         {"sysNo": None, "ids": ["sda", "sdb"]})

    def test_windows_by_the_c_volume_as_before(self):
        d = {"physical": [{"id": 1}, {"id": 0, "system": True}, {"id": 2}],
             "volumes": [{"disk": 2, "letter": "C"}, {"disk": 1, "letter": "D"}]}
        self.assertEqual(self.order("windows", d), {"sysNo": 2, "ids": [2, 1, 0]})


if __name__ == "__main__":
    unittest.main()
