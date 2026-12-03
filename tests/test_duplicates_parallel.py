"""Storage's duplicate search reads several files at once (start + end of the next sizes, whole files as soon as their
size's starts match) and takes the answers in the order one thread did: the same groups, the same 300-group stop and
the same totals whatever the number of readers; one reader on a spinning disk; Cancel still stops it."""
import os
import shutil
import tempfile
import threading
import unittest
from unittest import mock

from stellarhub.engine import storage


class Job:
    def __init__(self, cancel_after=None):
        self.cancelled = False
        self.calls = 0
        self.cancel_after = cancel_after

    def progress(self, *a, **k):
        self.calls += 1
        if self.cancel_after is not None and self.calls >= self.cancel_after:
            self.cancelled = True

    def check(self):
        if self.cancelled:
            raise RuntimeError("cancelled")

    def stop(self):
        raise RuntimeError("cancelled")


class ParallelDuplicates(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="sh_dups_")
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)
        for p in (mock.patch.object(storage, "FILE_MIN", 1000),    # small files kept one by one, as 1 MB+ ones are
                  mock.patch.object(storage, "SKIP_PROGRAMS", tuple(x for x in storage.SKIP_PROGRAMS if x != "\\appdata\\")),
                  mock.patch.dict(os.environ, {"APPDATA": "Z:\\none", "LOCALAPPDATA": "Z:\\none"})):
            p.start()
            self.addCleanup(p.stop)

    def put(self, rel, data):
        p = os.path.join(self.d, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as fh:
            fh.write(data)

    def run_with(self, workers, min_mb=0.001, job=None):
        if getattr(self, "scan", None) is None:     # one scan for every run: its file order is the walk's
            self.scan = storage.scan_private(Job(), self.d)
        with mock.patch.object(storage, "_dup_workers", return_value=workers):
            return storage._duplicates(job or Job(), min_mb, self.scan)

    def test_any_number_of_readers_finds_the_same_groups(self):
        for i in range(14):
            size = 200 * 1024 + i * 4096
            blob = os.urandom(size)
            self.put(f"a\\same{i}.bin", blob)
            self.put(f"b\\same{i}.bin", blob)
            if i % 3 == 0:
                self.put(f"c\\third{i}.bin", blob)
            # the same size, start and end, but a different middle: the whole file tells them apart
            twin = bytearray(blob)
            twin[size // 2] ^= 0xFF
            self.put(f"d\\twin{i}.bin", bytes(twin))
            self.put(f"e\\other{i}.bin", os.urandom(size))
        for i in range(6):                  # small files: start + end is the whole file
            blob = os.urandom(3000 + i)
            self.put(f"s\\x{i}.bin", blob)
            self.put(f"t\\x{i}.bin", blob)
        one = self.run_with(1)
        self.assertEqual(len(one["groups"]), 20)
        self.assertTrue(all(not any("twin" in c["path"] or "other" in c["path"] for c in g["copies"]) for g in one["groups"]))
        self.assertEqual(sorted(len(g["copies"]) for g in one["groups"]).count(3), 5)
        for n in (2, 6):
            self.assertEqual(self.run_with(n), one, n)

    def test_the_300_group_stop_is_the_same(self):
        for i in range(320):
            blob = os.urandom(1100 + i)
            self.put(f"a\\{i}.bin", blob)
            self.put(f"b\\{i}.bin", blob)
        one = self.run_with(1)
        many = self.run_with(6)
        self.assertEqual(many, one)
        self.assertEqual(len(one["groups"]), 200)
        self.assertEqual(one["wasted"], sum(1100 + i for i in range(320 - 300, 320)))   # the 300 largest

    def test_cancel_stops_every_reader(self):
        for i in range(30):
            blob = os.urandom(300 * 1024 + i)
            self.put(f"a\\{i}.bin", blob)
            self.put(f"b\\{i}.bin", blob)
        before = threading.active_count()
        with self.assertRaises(RuntimeError):
            self.run_with(6, job=Job(cancel_after=3))
        self.assertLessEqual(threading.active_count(), before)


class Readers(unittest.TestCase):
    def test_one_reader_on_a_spinning_disk(self):
        with mock.patch.object(storage, "_seek_penalty", side_effect=lambda d: d == "D:"):
            self.assertEqual(storage._dup_workers([r"C:\a", r"D:\b"]), 1)
            self.assertEqual(storage._dup_workers([r"C:\a", r"C:\b"]), 6)
        with mock.patch.object(storage, "_seek_penalty", return_value=None):
            self.assertEqual(storage._dup_workers([r"\\server\share\a"]), 3)

    @unittest.skipUnless(os.name == "nt", "Windows")
    def test_the_system_drive_answers(self):
        self.assertIn(storage._seek_penalty(os.environ.get("SystemDrive", "C:")), (True, False, None))
        self.assertIsNone(storage._seek_penalty("\\\\server\\share"))


if __name__ == "__main__":
    unittest.main()
