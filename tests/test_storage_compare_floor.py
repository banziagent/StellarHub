"""Storage Checker's Compare near the snapshot's floor (round 6, #35). A snapshot keeps only the heavy folders (at least
50 MB, or 0.05% of a big drive); a folder missing from one of the two was taken as 0 bytes, so one going from just
under the floor to just over it "grew by" its whole size, and one going the other way "shrank by" it. Now a heavy
folder of the previous snapshot is kept in the next one with its size then, and a folder missing from the previous one
counts only the growth that is certain. Temp folders only."""
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from stellarhub.engine import storage
from tests.test_storage_autopilot import FakeJob

MB = 1024 * 1024
GB = 1024 * MB


class CompareNearTheFloor(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="sh-cmpfloor-")
        self.addCleanup(shutil.rmtree, self.d, True)
        self.data = os.path.join(self.d, "_data")
        for p in (mock.patch.object(storage, "DATA", self.data), mock.patch.object(storage, "_LEGACY", os.path.join(self.d, "_l"))):
            p.start()
            self.addCleanup(p.stop)
        prev = storage._cur["scan"]
        self.addCleanup(lambda: storage._cur.__setitem__("scan", prev))
        self.t = os.path.join(self.d, "target")

    def snaps(self, prev, last):
        os.makedirs(self.data, exist_ok=True)
        with open(os.path.join(self.data, storage._key(self.t) + ".json"), "w", encoding="utf-8") as fh:
            json.dump({"last": last, "prev": prev, "history": []}, fh)
        s = storage.Scan(self.t)
        return storage._compare(s)

    def test_just_over_the_floor_is_not_a_new_folder(self):
        root = 500 * GB                       # floor 250 MB
        x = os.path.join(self.t, "Games")
        prev = {"v": 2, "target": self.t, "when": 1, "size": root, "files": 10, "dirs": {self.t: [root, 10]}, "big": []}
        last = {"v": 2, "target": self.t, "when": 2, "size": root, "files": 10,
                "dirs": {self.t: [root, 10], x: [255 * MB, 4]}, "big": []}   # was ~245 MB: under the floor then
        self.assertEqual(self.snaps(prev, last)["changes"], [], "a 10 MB change shown as +255 MB")

    def test_a_new_big_folder_still_shows(self):
        root = 500 * GB
        x = os.path.join(self.t, "Video")
        prev = {"v": 2, "target": self.t, "when": 1, "size": root, "files": 10, "dirs": {self.t: [root, 10]}, "big": []}
        last = {"v": 2, "target": self.t, "when": 2, "size": root, "files": 10,
                "dirs": {self.t: [root, 10], x: [3 * GB, 4]}, "big": []}
        ch = self.snaps(prev, last)["changes"]
        self.assertEqual([c[0] for c in ch], [x])
        self.assertGreaterEqual(ch[0][1], 3 * GB - 256 * MB)

    def test_a_parent_explained_by_its_subfolder_is_left_out(self):
        """The folder that grew by about what one of its subfolders grew is redundant: only the subfolder is listed.
        4.0.0: the paths are this system's ("/" on macOS / Linux, where it compared with "\\" and kept both)."""
        root = 500 * GB
        a, b = os.path.join(self.t, "Videos"), os.path.join(self.t, "Videos", "Clips")
        prev = {"v": 2, "target": self.t, "when": 1, "size": root, "files": 10,
                "dirs": {self.t: [root, 10], a: [10 * GB, 5], b: [8 * GB, 3]}, "big": []}
        last = {"v": 2, "target": self.t, "when": 2, "size": root, "files": 10,
                "dirs": {self.t: [root, 10], a: [14 * GB, 6], b: [12 * GB, 4]}, "big": []}
        self.assertEqual([c[0] for c in self.snaps(prev, last)["changes"]], [b])

    def test_dropping_under_the_floor_shows_the_real_change(self):
        """Two real scans: a folder of 70 MB (over the 50 MB floor) goes down to 40 MB, another one is deleted."""
        def size(p, n):
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as fh:
                fh.truncate(n)
        size(os.path.join(self.t, "a", "one.bin"), 70 * MB)
        size(os.path.join(self.t, "b", "two.bin"), 70 * MB)
        size(os.path.join(self.t, "c", "three.bin"), 1 * MB)
        storage.scan(FakeJob(), self.t)
        size(os.path.join(self.t, "a", "one.bin"), 40 * MB)        # -30 MB: under the floor now
        shutil.rmtree(os.path.join(self.t, "b"))                   # -70 MB: gone for real
        storage.scan(FakeJob(), self.t)
        ch = {os.path.basename(c[0]): c[1:] for c in storage.compare()["changes"]}
        self.assertNotIn("a", ch, "a 30 MB change shown as -70 MB")
        self.assertEqual(ch["b"], [-70 * MB, -1])
        with mock.patch.object(storage, "CHANGE_MIN", MB):
            ch = {os.path.basename(c[0]): c[1:] for c in storage.compare()["changes"]}
        self.assertEqual(ch["a"], [-30 * MB, 0])


if __name__ == "__main__":
    unittest.main()
