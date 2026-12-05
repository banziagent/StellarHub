"""The installer of an update is removed once the new version opened (round 6, #29): StellarHub-Setup-X.exe
(~100 MB) stayed in update\\ until the next update."""
import os
import shutil
import tempfile
import threading
import time
import unittest
from unittest import mock

from stellarhub.engine import selfupdate as su


def put(d, name):
    with open(os.path.join(d, name), "wb") as fh:
        fh.write(b"x")


class OldInstallers(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        p = mock.patch.object(su, "update_dir", return_value=self.d)
        p.start()
        self.addCleanup(p.stop)

    def test_this_version_and_older_go_the_rest_stays(self):
        for n in ("StellarHub-Setup-3.0.0.exe", "StellarHub-Setup-2.9.1.exe", "StellarHub-Setup-3.0.1.exe",
                  "setup.log", "state.json", "updater.lock", "Other-Setup-1.0.exe"):
            put(self.d, n)
        self.assertTrue(su.remove_old_installers("3.0.0", tries=1))
        self.assertEqual(sorted(os.listdir(self.d)),
                         ["Other-Setup-1.0.exe", "StellarHub-Setup-3.0.1.exe", "setup.log", "state.json", "updater.lock"])

    def test_one_still_in_use_is_tried_again(self):
        put(self.d, "StellarHub-Setup-3.0.0.exe")
        fh = open(os.path.join(self.d, "StellarHub-Setup-3.0.0.exe"), "rb")   # Setup still closing: no delete
        got = []
        t = threading.Thread(target=lambda: got.append(su.remove_old_installers("3.0.0", tries=100, gap=0.05)))
        t.start()
        time.sleep(0.4)
        self.assertTrue(os.path.exists(os.path.join(self.d, "StellarHub-Setup-3.0.0.exe")))
        fh.close()
        t.join(10)
        self.assertEqual(got, [True])
        self.assertEqual(os.listdir(self.d), [])

    def test_no_folder(self):
        with mock.patch.object(su, "update_dir", return_value=os.path.join(self.d, "missing")):
            self.assertTrue(su.remove_old_installers("3.0.0", tries=1))


class AfterUpdateRemovesIt(unittest.TestCase):
    def note(self, to):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        calls = []
        with mock.patch.dict(os.environ, {"APPDATA": tmp}), mock.patch.object(su, "spawn_reopener"), \
                mock.patch.object(su, "remove_old_installers", side_effect=lambda v: calls.append(v)):
            su.finish(to, "home")
            n = su.after_update()
            for t in [t for t in threading.enumerate() if t.name == "old-installers"]:
                t.join(5)
        return n, calls

    def test_after_a_good_update(self):
        n, calls = self.note(su.VERSION)
        self.assertTrue(n["ok"])
        self.assertEqual(calls, [su.VERSION])

    def test_not_after_a_failed_one(self):   # its file is checked again and reused by the next try
        n, calls = self.note("999.0.0")
        self.assertFalse(n["ok"])
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
