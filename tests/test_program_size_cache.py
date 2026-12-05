"""Uninstaller sizes: an update that only rewrites files in a program's subfolders is measured again (round 6, #31).
The size was cached by the program folder's own date, which only changes when something directly in it changes."""
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

from stellarhub.engine.removal import programs as pm


class SizeCache(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.app = os.path.join(self.d, "Game")
        os.makedirs(os.path.join(self.app, "data"))
        self.write("data/level.pak", 1000)
        for p in (mock.patch.object(pm, "_SIZE_CACHE", {}), mock.patch.object(pm.safety, "protected_exact", return_value=set())):
            p.start()
            self.addCleanup(p.stop)
        self.p = {"location": self.app, "source": "win32", "version": "1.0"}

    def write(self, rel, n):
        with open(os.path.join(self.app, rel), "wb") as fh:
            fh.write(b"x" * n)

    def size(self, **kw):
        return pm.real_size(self.p, **kw)

    def test_a_new_version_is_measured_again(self):
        mt = os.path.getmtime(self.app)
        self.assertEqual(self.size(), 1000)
        self.write("data/level.pak", 5000)                     # the update: only inside a subfolder
        os.utime(self.app, (mt, mt))
        self.p["version"] = "1.1"
        self.assertEqual(self.size(cached_only=True), 1000)    # shown at once: the background measures again
        self.assertEqual(self.size(), 5000)

    def test_an_old_measurement_is_measured_again(self):
        mt = os.path.getmtime(self.app)
        self.assertEqual(self.size(), 1000)
        self.write("data/level.pak", 3000)                     # a program that keeps its version number
        os.utime(self.app, (mt, mt))
        self.assertEqual(self.size(), 1000)                    # measured just now: trusted
        key = pm.norm_path(self.app)
        pm._SIZE_CACHE[key][2] = time.time() - getattr(pm, "SIZE_MAX_AGE", 7 * 86400) - 60
        self.assertEqual(self.size(), 3000)

    def test_a_size_cached_by_an_older_version_of_the_app(self):   # [mtime, size]: measured again once
        mt = os.path.getmtime(self.app)
        pm._SIZE_CACHE[pm.norm_path(self.app)] = [mt, 42]
        self.assertEqual(self.size(cached_only=True), 42)
        self.assertEqual(self.size(), 1000)
        self.assertEqual(self.size(), 1000)


if __name__ == "__main__":
    unittest.main()
