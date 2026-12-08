"""Storage Checker > Types counts pagefile.sys, hiberfil.sys & co. as System files, the type the map and the largest
files give them (ftype). Types counted by extension only: "sys" is Programs and libraries, so tens of GB showed there
on a usual PC, and System files never appeared in Types. Both readers: the folder walker (a temp folder) and the MFT
(test_ntfs_mft's made-up volume). A driver's .sys stays a program."""
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

from stellarhub.engine import ntfs, storage
from tests import test_ntfs_mft as M
from tests.test_storage_walker import Job, new_scan
from tests import windows_only


def by_type(s):
    with mock.patch.dict(storage._cur, {"scan": s}):
        return {b["type"]: b for b in storage.types()}


@windows_only
class Walker(unittest.TestCase):
    def test_system_files_are_system_in_types_too(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        for name, size in (("pagefile.sys", 5000), ("swapfile.sys", 3000), ("driver.sys", 700), ("a.txt", 10)):
            with open(os.path.join(d, name), "wb") as fh:
                fh.write(b"x" * size)
        s = new_scan(d)
        t = by_type(s)
        self.assertEqual(t["system"]["size"], 8000)
        self.assertEqual(t["system"]["size"], s.root.cats["system"])      # the same as the map
        self.assertEqual(t["system"]["count"], 2)
        self.assertEqual(t["exe"]["size"], 700)                           # a driver is still a program
        self.assertEqual(sorted(e for e, _ in t["system"]["exts"]), ["pagefile.sys", "swapfile.sys"])


class Mft(unittest.TestCase):
    def test_system_files_are_system_in_types_too(self):
        v = M.build()
        s = storage.Scan("Z:\\")
        s.disk = {"root": "Z:\\", "used": 20 * M.GB, "total": 0, "free": 0}
        s.root = storage.D("Z:", None)
        s.index[s.root.id] = s.root
        with mock.patch.object(ntfs, "_open", v.open):
            self.assertTrue(storage._scan_mft(Job(), s, time.monotonic()))
        storage._finish(s)
        t = by_type(s)
        self.assertEqual(t["system"]["size"], s.root.cats["system"])      # the same as the map
        self.assertEqual(t["system"]["exts"][0], ["pagefile.sys", 16 * M.GB])  # (and NTFS's own small $ files)
        self.assertNotIn("exe", t)                                        # nothing else ends in .sys here


if __name__ == "__main__":
    unittest.main()
