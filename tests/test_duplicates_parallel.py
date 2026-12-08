"""Storage's duplicate search reads several files at once (start + end of the next sizes, whole files as soon as their
size's starts match) and takes the answers in the order one thread did: the same groups, the same 300-group stop and
the same totals whatever the number of readers; one reader on a spinning disk; Cancel still stops it. A search run
again uses the hashes of the files that did not change (and only of those)."""
import os
import shutil
import tempfile
import threading
import time
import unittest
from unittest import mock

from stellarhub.engine import storage
from tests import windows_only

# macOS keeps the temp folder under /var (/private/var), a system tree the duplicate search leaves out there
TEMP_OK = tuple(x for x in storage.SKIP_DUP_POSIX_ROOTS if x not in ("/var/", "/private/"))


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
                  mock.patch.dict(os.environ, {"APPDATA": "Z:\\none", "LOCALAPPDATA": "Z:\\none"}),
                  mock.patch.object(storage, "SKIP_DUP_POSIX_ROOTS", TEMP_OK)):
            p.start()
            self.addCleanup(p.stop)

    def put(self, rel, data):
        p = os.path.join(self.d, *rel.split("\\"))   # (written Windows' way: a folder anywhere)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as fh:
            fh.write(data)

    def run_with(self, workers, min_mb=0.001, job=None):
        if getattr(self, "scan", None) is None:     # one scan for every run: its file order is the walk's
            self.scan = storage.scan_private(Job(), self.d)
        storage._HASHES.clear()      # every run reads the files (remembered hashes: see RememberedHashes)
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


class RememberedHashes(unittest.TestCase):
    """A search run again reads only what changed, and a hash is never used for a file that changed."""

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="sh_dups_")
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)
        for p in (mock.patch.object(storage, "FILE_MIN", 1000),
                  mock.patch.object(storage, "SKIP_PROGRAMS", tuple(x for x in storage.SKIP_PROGRAMS if x != "\\appdata\\")),
                  mock.patch.dict(os.environ, {"APPDATA": "Z:\\none", "LOCALAPPDATA": "Z:\\none"}),
                  mock.patch.object(storage, "SKIP_DUP_POSIX_ROOTS", TEMP_OK),
                  mock.patch.object(storage, "_save_snapshot", lambda s: None)):
            p.start()
            self.addCleanup(p.stop)
        storage._HASHES.clear()
        self.addCleanup(storage._HASHES.clear)
        self.blob = os.urandom(400 * 1024)
        for name in ("a\\one.bin", "b\\two.bin", "c\\three.bin"):
            self.put(name, self.blob)
        self.put("d\\small.bin", b"s" * 2000)
        self.put("e\\small.bin", b"s" * 2000)

    put = ParallelDuplicates.put

    def search(self, rescan=True):
        reads = []
        real = storage.hashlib.blake2b

        def counting(*a, **k):
            reads.append(1)
            return real(*a, **k)
        if rescan:              # (the walk's order picks which copy names a group: one scan, the same names)
            self.scan = storage.scan_private(Job(), self.d)
        with mock.patch.object(storage.hashlib, "blake2b", counting), \
                mock.patch.object(storage, "_dup_workers", return_value=3):
            r = storage._duplicates(Job(), 0.001, self.scan)
        return r, len(reads)

    def big_copies(self, r):
        return sorted(os.path.basename(c["path"]) for g in r["groups"] if g["size"] == len(self.blob)
                      for c in g["copies"])

    def test_a_search_run_again_reads_nothing(self):
        first, n1 = self.search()
        again, n2 = self.search(rescan=False)
        self.assertEqual(again, first)
        self.assertEqual(self.search()[1], 0)                # a new scan of the same files: still nothing read
        self.assertEqual(len(first["groups"]), 2)
        self.assertGreater(n1, 0)
        self.assertEqual(n2, 0)

    def test_a_file_edited_with_its_date_put_back_is_read_again(self):
        self.search()
        p = os.path.join(self.d, "b", "two.bin")
        st = os.stat(p)
        edited = bytearray(self.blob)
        edited[len(edited) // 2] ^= 0xFF                # same size, same start and end, another middle
        time.sleep(.05)
        with open(p, "r+b") as fh:
            fh.write(edited)
        os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))  # a tag editor "keeping the file date"
        self.assertEqual((os.stat(p).st_size, os.stat(p).st_mtime_ns), (st.st_size, st.st_mtime_ns))
        again, n = self.search()
        self.assertGreater(n, 0)
        self.assertEqual(self.big_copies(again), ["one.bin", "three.bin"])   # two.bin is no longer a copy

    def test_a_file_replaced_by_another_is_read_again(self):
        self.search()
        p = os.path.join(self.d, "c", "three.bin")
        st = os.stat(p)
        os.remove(p)
        self.put("c\\three.bin", os.urandom(len(self.blob)))
        os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))
        again, n = self.search()
        self.assertGreater(n, 0)
        self.assertEqual(self.big_copies(again), ["one.bin", "two.bin"])

    def test_reading_a_file_keeps_its_identity(self):
        p = os.path.join(self.d, "a", "one.bin")
        before = storage._identity(p)
        self.assertIsNotNone(before)
        with open(p, "rb") as fh:                       # (the last-access time it may move is left out)
            fh.read()
        self.assertEqual(storage._identity(p), before)
        st = os.stat(p)
        # (Linux stamps the change time from a coarse clock, a few ms: right after the file was written, a change in
        # the same tick kept the same ctime on a fast runner)
        time.sleep(0.05)
        os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))  # setting the dates back moves the change time
        self.assertNotEqual(storage._identity(p), before)
        self.assertIsNone(storage._identity(os.path.join(self.d, "missing.bin")))

    def test_the_memory_is_bounded(self):
        with mock.patch.object(storage, "_HASHES_MAX", 2):
            self.search()
            self.assertLessEqual(len(storage._HASHES), 2)


class StableOrder(unittest.TestCase):
    """The walk with threads lists the files in a different order each scan (pendientes #23): a group's name, the
    order of its copies and the order of the groups must not depend on it."""

    setUp = ParallelDuplicates.setUp
    put = ParallelDuplicates.put

    def test_the_walk_order_changes_nothing(self):
        stamp = time.time() - 3600
        for i in range(4):
            blob = os.urandom(5000 + i)
            for name in (f"z\\zeta{i}.bin", f"a\\alpha{i}.bin", f"m\\mu{i}.bin"):
                self.put(name, blob)
                os.utime(os.path.join(self.d, *name.split("\\")), (stamp, stamp))   # the same date: only the path can decide
        for i in range(3):                  # equal waste (size x (copies - 1)) in different groups
            blob = os.urandom(8000)
            self.put(f"q\\{i}\\b.dat", blob)
            self.put(f"q\\{i}\\a.dat", blob)
        scan = storage.scan_private(Job(), self.d)
        storage._HASHES.clear()
        with mock.patch.object(storage, "_dup_workers", return_value=2):
            one = storage._duplicates(Job(), 0.001, scan)
            scan.fidx = dict(reversed(list(scan.fidx.items())))   # another walk: the other order
            other = storage._duplicates(Job(), 0.001, scan)
        self.assertEqual(other, one)
        names = {g["name"] for g in one["groups"] if g["size"] < 6000}
        self.assertEqual(names, {f"alpha{i}.bin" for i in range(4)})   # the first copy by path names the group
        for g in one["groups"]:
            self.assertEqual(g["name"], os.path.basename(g["copies"][0]["path"]))


class Readers(unittest.TestCase):
    @windows_only   # drive letters: macOS/Linux do not tell a spinning disk per drive yet (one count for all)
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
