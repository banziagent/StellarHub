"""The Storage Checker's published scan rests on the disk while nobody uses it (round 5, light on modest PCs): SCAN_KEEP
after the last use it is written to a file and let go, and the next call reads it back with the same ids, sizes and
order. Real scans of small trees in temp folders; nothing outside them is read or written."""
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from unittest import mock

from stellarhub.engine import storage
from tests import windows_only


class Job:
    cancelled = False
    id = "t"

    def progress(self, *a, **k):
        pass

    def log(self, *a):
        pass

    def stop(self):
        raise RuntimeError("cancelled")


def write(path, size):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.truncate(size)


def everything(s):
    """All a caller can see of the published scan, ids included (the page keeps them). The id -> folder index is
    compared by id: only lookups use it."""
    views = []
    stack = [s.root]
    while stack:
        d = stack.pop()
        views.append(storage.view(d.id, 3, 70))
        stack.extend(d.kids)
    return json.dumps({"info": storage.info(), "types": storage.types(), "largest": storage.largest(400),
                       "views": views, "fidx": [(k, storage._path(d), e) for k, (d, e) in s.fidx.items()],
                       "index": sorted(s.index), "big": s.big, "exts": s.exts, "dirs": [
                           (d.id, d.name, d.parent.id if d.parent else 0, d.files, d.small, d.size, d.fc, d.dirs,
                            d.mtime, d.cats, d.err, [c.id for c in d.kids]) for _, d in sorted(s.index.items())]},
                      sort_keys=True, default=str)


class ScanRests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="sh_test_")
        self.addCleanup(shutil.rmtree, self.d, True)
        self.root = os.path.join(self.d, "tree")
        for i in range(6):
            for j in range(4):
                write(os.path.join(self.root, f"d{i}", f"s{j}", "big.bin"), (2 + i + j) * 1024 * 1024)
                write(os.path.join(self.root, f"d{i}", f"s{j}", "small.txt"), 100 + i)
            write(os.path.join(self.root, f"d{i}", "same.iso"), 3 * 1024 * 1024)   # six copies of one size
        self.data = os.path.join(self.d, "_data")
        prev = storage._cur["scan"]
        self.addCleanup(lambda: storage._cur.__setitem__("scan", prev))
        for p in (mock.patch.object(storage, "DATA", self.data), mock.patch.object(storage, "SCAN_KEEP", 3600)):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.reset)
        self.reset()

    def reset(self):
        t = storage._spill.get("timer")
        if t is not None:
            t.cancel()
        f = storage._spill.get("file")
        if f:
            storage._spill_remove(f)
        storage._spill.update({"file": None, "forget": [], "used": 0.0, "busy": 0, "timer": None, "mut": 0,
                               "writing": False})

    def scan(self):
        storage.scan(Job(), self.root, 2)
        return storage._cur["scan"]

    def let_go(self):
        """As if SCAN_KEEP went by without a use."""
        storage._spill["used"] = time.monotonic() - storage.SCAN_KEEP - 1
        return storage._spill_check()

    def test_let_go_then_read_back_the_same(self):
        s = self.scan()
        before = everything(s)
        del s
        self.assertTrue(self.let_go())
        self.assertIsNone(storage._cur["scan"])
        f = storage._spill["file"]
        self.assertTrue(f and os.path.exists(f))
        self.assertTrue(f.startswith(self.data))
        info = storage.info()                      # any call reads it back
        self.assertIsNotNone(storage._cur["scan"])
        self.assertFalse(os.path.exists(f), "the file stays only while the scan is out of memory")
        self.assertEqual(everything(storage._cur["scan"]), before)
        self.assertEqual(info["files"], 6 * 4 * 2 + 6)

    @windows_only
    def test_the_published_root_and_a_duplicate_search_after_reading_back(self):
        s = self.scan()
        pub = storage.published()
        dups = storage.duplicates(Job(), 1)
        del s
        self.assertTrue(self.let_go())
        self.assertEqual(storage.published(), pub)
        self.assertEqual(storage.duplicates(Job(), 1), dups)
        self.assertGreater(dups["skippedPrograms"] + len(dups["groups"]), 0)   # (a temp folder is under AppData)

    def test_kept_while_used(self):
        self.scan()
        storage._spill["used"] = time.monotonic()   # used a moment ago
        self.assertFalse(storage._spill_check())
        self.assertIsNotNone(storage._cur["scan"])
        self.assertIsNotNone(storage._spill["timer"], "the check is armed again for the rest of the wait")

    def test_kept_while_a_duplicate_search_holds_it(self):
        self.scan()
        seen = []

        def search(job, min_mb, s):
            storage._spill["used"] = time.monotonic() - storage.SCAN_KEEP - 1
            seen.append(storage._spill_check())
            return {"groups": []}
        with mock.patch.object(storage, "_duplicates", side_effect=search):
            storage.duplicates(Job(), 1)
        self.assertEqual(seen, [False])
        self.assertIsNotNone(storage._cur["scan"])

    def test_a_change_while_it_is_written_keeps_it(self):
        s = self.scan()
        real = storage._spill_write

        def slow(scan, f):
            real(scan, f)
            storage._changed()                        # a file sent to the Recycle Bin meanwhile
        with mock.patch.object(storage, "_spill_write", side_effect=slow):
            self.assertFalse(self.let_go())
        self.assertIs(storage._cur["scan"], s)
        self.assertFalse([n for n in os.listdir(self.data) if n.startswith("scan-rest-")], "no file left behind")

    def test_a_file_sent_to_the_bin_while_it_rests_is_gone_when_it_comes_back(self):
        s = self.scan()
        victim = os.path.join(self.root, "d5", "s3", "big.bin")
        size = s.root.size
        del s
        self.assertTrue(self.let_go())
        with mock.patch.object(storage, "_protected", return_value=None), \
                mock.patch.object(storage, "can_recycle", return_value=(True, "")), \
                mock.patch.object(storage, "_shell_delete", return_value=True):
            r = storage.trash(victim)
        self.assertTrue(r["ok"])
        self.assertIsNone(storage._cur["scan"], "the trash alone does not read it back")
        s = storage._get()
        self.assertEqual(s.root.size, size - 10 * 1024 * 1024)
        self.assertNotIn("big.bin", [f[1] for d in s.index.values() if d.name == "s3" and d.parent.name == "d5" for f in d.files])

    def test_a_new_scan_replaces_the_resting_one(self):
        self.scan()
        self.assertTrue(self.let_go())
        f = storage._spill["file"]
        s = self.scan()
        self.assertFalse(os.path.exists(f))
        self.assertIsNone(storage._spill["file"])
        self.assertIs(storage._get(), s)

    def test_a_damaged_file_is_no_scan(self):
        self.scan()
        self.assertTrue(self.let_go())
        f = storage._spill["file"]
        with open(f, "r+b") as fh:
            fh.truncate(os.path.getsize(f) // 2)
        with self.assertRaises(RuntimeError):
            storage.info()
        self.assertIsNone(storage.published())
        self.assertFalse(os.path.exists(f))

    def test_files_of_copies_that_ended_are_cleaned(self):
        os.makedirs(self.data, exist_ok=True)
        dead, live = os.path.join(self.data, "scan-rest-999999.bin"), os.path.join(self.data, "scan-rest-4.bin")
        other = os.path.join(self.data, "c-abc.json")
        for p in (dead, live, other):
            open(p, "wb").close()
        with mock.patch("psutil.pid_exists", side_effect=lambda pid: pid == 4):
            storage._spill_clean_stale()
        self.assertFalse(os.path.exists(dead))
        self.assertTrue(os.path.exists(live))
        self.assertTrue(os.path.exists(other))

    def test_the_timer_lets_it_go_by_itself(self):
        with mock.patch.object(storage, "SCAN_KEEP", 0.2):
            self.scan()
            deadline = time.monotonic() + 30   # (a loaded 2-core PC running the whole suite: the write can be slow)
            while storage._cur["scan"] is not None and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertIsNone(storage._cur["scan"], {k: storage._spill[k] for k in ("busy", "used", "timer", "writing", "mut")})
            self.assertTrue(storage._spill["file"])
            storage.info()
            self.assertIsNotNone(storage._cur["scan"])

    def test_one_write_at_a_time(self):
        self.scan()
        started, go = threading.Event(), threading.Event()
        real = storage._spill_write
        calls = []

        def slow(scan, f):
            calls.append(f)
            started.set()
            go.wait(5)
            real(scan, f)
        with mock.patch.object(storage, "_spill_write", side_effect=slow):
            storage._spill["used"] = time.monotonic() - storage.SCAN_KEEP - 1
            t = threading.Thread(target=storage._spill_check)
            t.start()
            started.wait(5)
            storage._published()   # a use while it is written: no second timer
            self.assertIsNone(storage._spill["timer"])
            go.set()
            t.join(5)
        self.assertEqual(len(calls), 1)
        self.assertIsNotNone(storage._cur["scan"], "used while written: it stays")
        self.assertIsNotNone(storage._spill["timer"], "and the wait starts again")


if __name__ == "__main__":
    unittest.main()
