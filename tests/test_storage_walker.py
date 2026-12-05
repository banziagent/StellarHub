"""Storage Checker's folder walker lists each folder in batches (GetFileInformationByHandleEx) instead of os.scandir:
the tree it builds must be the one the os.scandir walker built, folder by folder (sizes, counts, dates, errors, big
files, small-file types and their order, child order), with the same rules: junctions not followed, folders it can't
read counted as errors, paths too long for Windows refused the same way, names ending in a space kept as they are."""
import ctypes
import heapq
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock

from stellarhub.engine import storage
from stellarhub.engine.storage import BIG_KEEP, D, FA_CLOUD, FA_DIR, LINK_TAGS, REPARSE, _nid, ftype

LONG = "\\\\?\\"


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


def scandir_walk(s, target):
    """The walker as it was before the batched listing (os.scandir), one thread: the reference."""
    exts_l, big_l, fidx_l = {}, [], {}
    work = [(s.root, target)]
    while work:
        d, p = work.pop()
        files, small, nf, nb, mt, kids = [], None, 0, 0, 0, []
        try:
            # os.scandir lists "p\*"; Windows Server 2025 trims a space or a dot from the end of a folder name even
            # there ("trail \*" listed "trail"), so such a folder is read as it is through the \\?\ prefix
            q = "\\\\?\\" + p if p[-1:] in (" ", ".") and not p.startswith("\\\\") else p
            with os.scandir(q) as it:
                for e in it:
                    st = e.stat(follow_symlinks=False)
                    attrs = st.st_file_attributes
                    if attrs & FA_DIR:
                        if not attrs & REPARSE or st.st_reparse_tag not in LINK_TAGS:
                            kids.append(e.name)
                        continue
                    if attrs & FA_CLOUD:
                        continue
                    size = st.st_size
                    nf += 1
                    nb += size
                    m = st.st_mtime
                    if m > mt:
                        mt = m
                    name = e.name
                    dot = name.rfind(".")
                    ext = name[dot + 1:].lower() if dot > 0 else ""
                    xk = name.lower() if name.lower() in storage.SYS_NAMES else ext   # Types: pagefile.sys & co. as "system"
                    ex = exts_l.get(xk)
                    if ex is None:
                        exts_l[xk] = [size, 1]
                    else:
                        ex[0] += size
                        ex[1] += 1
                    if size >= storage.FILE_MIN:
                        fid = _nid()
                        ent = [fid, name, size, m, ext]
                        files.append(ent)
                        fidx_l[fid] = (d, ent)
                        if len(big_l) < BIG_KEEP:
                            heapq.heappush(big_l, (size, fid))
                        elif size > big_l[0][0]:
                            heapq.heapreplace(big_l, (size, fid))
                    else:
                        ty = ftype(name, ext)
                        if small is None:
                            small = [0, 0, {}]
                        small[0] += size
                        small[1] += 1
                        small[2][ty] = small[2].get(ty, 0) + size
        except OSError:
            d.err = True
            s.errors += 1
        d.files, d.small, d.mtime, d.size, d.fc = files, small, mt, nb, nf
        d.kids = [D(name, d) for name in kids]
        for c in d.kids:
            s.index[c.id] = c
        s.files += nf
        s.bytes += nb
        work.extend((c, os.path.join(p, c.name)) for c in d.kids)
    for e, (b, c) in exts_l.items():
        s.exts[e] = [b, c, ftype(e, e)]
    s.big = heapq.nlargest(BIG_KEEP, big_l)


def new_scan(target, walk=None, threads=4, job=None):
    s = storage.Scan(target)
    s.disk = {"root": target[:3], "used": 0, "total": 0, "free": 0}
    s.root = D(target, None)
    s.index[s.root.id] = s.root
    if walk:
        walk(s, target)
    else:
        storage._scan_folders(job or Job(), s, target, False, threads, time.monotonic())
    storage._finish(s)
    return s


def tree(s):
    """Everything the views show, folder by folder (ids left out: they only number things)."""
    out = {}
    stack = [s.root]
    while stack:
        d = stack.pop()
        out[storage._path(d)] = (d.size, d.fc, d.dirs, d.mtime, d.err, list(d.cats.items()), storage._dom(d.cats),
                                 [tuple(f[1:]) for f in d.files],
                                 None if d.small is None else (d.small[0], d.small[1], list(d.small[2].items())),
                                 [c.name for c in d.kids])
        stack.extend(d.kids)
    return out, sorted(s.exts.items()), sorted(sz for sz, _ in s.big), (s.files, s.bytes, s.errors)


class BatchedWalker(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="sh_walk_")
        self.addCleanup(self._rm)
        p = mock.patch.object(storage, "FILE_MIN", 1000)        # "big" files without writing megabytes
        p.start()
        self.addCleanup(p.stop)

    def _rm(self):
        subprocess.run(["icacls", self.d, "/reset", "/T", "/C", "/Q"], capture_output=True)
        shutil.rmtree(LONG + self.d, ignore_errors=True)

    def put(self, rel, size=0, mtime_ns=None):
        p = LONG + os.path.join(self.d, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as fh:
            fh.write(b"x" * size)
        if mtime_ns is not None:
            os.utime(p, ns=(mtime_ns, mtime_ns))
        return p

    def assertSameAsScandir(self, target, threads=4):
        ref = tree(new_scan(target, walk=scandir_walk))
        for _ in range(2):          # the threads take the folders in another order every time: same tree
            self.assertEqual(tree(new_scan(target, threads=threads)), ref)
        return ref

    def test_same_tree_as_os_scandir(self):
        self.put("a\\big.bin", 5000)
        self.put("a\\small.txt", 10)
        self.put("a\\b\\c\\deep.log", 300)
        self.put("a\\b\\pagefile.sys", 20)                  # a small "system" file
        self.put("a\\b\\x.sys", 20)
        self.put("a\\b\\dumpstack.log.tmp", 0)
        self.put("noext", 7)
        self.put(".hidden", 9)
        self.put("ünïcödé ✓\\файл.mp3", 1500)
        self.put("dates\\old.txt", 5, mtime_ns=-86_400 * 10 ** 9 * 365)       # before 1970
        self.put("dates\\odd.txt", 5, mtime_ns=1_700_000_000_123_456_700)       # 100 ns steps
        self.put("dates\\new.txt", 5, mtime_ns=1_800_000_000_999_999_900)
        os.makedirs(os.path.join(self.d, "empty"))
        self.assertSameAsScandir(self.d)

    def test_equal_sizes_keep_the_order_types_first_came_in(self):
        # two types with the same bytes: the folder's main type is the one whose file came first, as before
        for i, name in enumerate(("a.txt", "b.log", "c.png", "d.txt", "e", "f.mp4")):
            self.put("ties\\" + name, 0)
        for i in range(30):
            self.put(f"ties2\\{i:02d}.{('txt', 'log', 'png')[i % 3]}", 100)
        self.assertSameAsScandir(self.d)

    def test_a_folder_listed_in_several_batches(self):
        long_name = "n" * 120
        for i in range(1500):                          # ~370 KB of entries: many calls with a 64 KB buffer
            self.put(f"many\\{long_name}{i:04d}.{('dll', 'txt', 'bin')[i % 3]}", i % 7 * 300)
        os.makedirs(os.path.join(self.d, "many", "sub"))
        ref = self.assertSameAsScandir(self.d)
        self.assertEqual(ref[0][os.path.join(self.d, "many")][1], 1500)

    def test_junctions_are_not_followed(self):
        import _winapi
        self.put("real\\inside.bin", 4000)
        _winapi.CreateJunction(os.path.join(self.d, "real"), os.path.join(self.d, "link"))
        ref = self.assertSameAsScandir(self.d)
        self.assertNotIn(os.path.join(self.d, "link"), ref[0])
        self.assertEqual(ref[3][0], 1)                       # the file once, not twice

    def test_a_folder_name_ending_in_a_space(self):
        self.put("trail \\in.txt", 50)                    # Windows trims it from the last part of a path...
        self.put("trail\\other.txt", 70)                  # ...and this folder is another one
        ref = self.assertSameAsScandir(self.d)
        self.assertEqual(ref[0][os.path.join(self.d, "trail ")][0], 50)
        # some Windows versions trim the space even before a trailing backslash (Server 2025 did): that folder
        # must be opened with the \\?\ prefix, which takes the name as it is
        api = storage._dir_api()
        opened = []
        def create(path, *a):
            opened.append(path)
            return api[0](path, *a)
        with mock.patch.object(storage, "_api", [(create,) + api[1:]]):
            self.assertEqual(tree(new_scan(self.d)), ref)
        self.assertIn("\\\\?\\" + os.path.join(self.d, "trail ") + "\\", opened)
        self.assertIn(os.path.join(self.d, "trail") + "\\", opened)

    def test_paths_too_long_for_windows(self):
        deep = "\\".join(["d" * 40] * 8)                  # past 260 characters
        self.put(deep + "\\far.txt", 33)
        ref_long = self.assertSameAsScandir(self.d)
        # without long path support, os.scandir could not list "<folder>\*" past 259 characters: same errors
        api = storage._dir_api()
        with mock.patch.object(storage, "_api", [api[:4] + (False,)]):
            ref = tree(new_scan(self.d, walk=scandir_walk))
            got = tree(new_scan(self.d))
        if api[4]:
            self.assertEqual(ref_long[3][0], 1)
            self.assertGreater(got[3][2], 0)                 # the deepest folders were refused
        else:
            self.assertEqual(got, ref)

    def test_a_folder_it_may_not_read(self):
        self.put("open\\a.txt", 10)
        self.put("closed\\secret.txt", 10)
        closed = os.path.join(self.d, "closed")
        r = subprocess.run(["icacls", closed, "/deny", f"{os.environ['USERNAME']}:(RD)"], capture_output=True)
        if r.returncode:
            self.skipTest("could not change the folder's permissions here")
        ref = self.assertSameAsScandir(self.d)
        if not ref[0][closed][4]:
            self.skipTest("this account can still list the folder (an elevated administrator can)")
        self.assertTrue(ref[0][closed][4])                  # marked as an error
        self.assertEqual(ref[3][2], 1)

    def test_dates_are_the_floats_os_stat_gives(self):
        # CPython: seconds (C division, towards zero) + remainder in ns * 1e-9
        for ft in (storage._FT_EPOCH, storage._FT_EPOCH + 1, 0, 1, 9_999_999, 10_000_000, 133_456_789_012_345_678):
            self.assertEqual(storage._ft_secs(ft), (ft // 10 ** 7 - 11644473600) + (ft % 10 ** 7 * 100) * 1e-9)
        self.assertEqual(storage._ft_secs(-1), -11644473600 + (-100) * 1e-9)
        self.assertEqual(storage._ft_secs(-10_000_001), -11644473601 + (-100) * 1e-9)
        for i, ns in enumerate((1_650_000_000_000_000_100, 1_123_456_789_987_654_300, -3_000_000_000_000_000_000)):
            p = self.put(f"t{i}\\x.txt", 1, mtime_ns=ns)
            s = new_scan(os.path.dirname(p))
            self.assertEqual(s.root.mtime, os.stat(p).st_mtime if os.stat(p).st_mtime > 0 else 0)
            self.assertEqual(s.root.files[0][3] if s.root.files else os.stat(p).st_mtime, os.stat(p).st_mtime)

    def test_the_listing_buffer_is_aligned(self):
        for _ in range(20):
            ba, buf, pad = storage._dir_buffer()
            self.assertEqual(ctypes.addressof(buf) % 8, 0)
            self.assertEqual(len(buf), storage._DIR_BUF)
            self.assertGreaterEqual(len(ba), pad + storage._DIR_BUF)

    def test_cancel_stops_the_walk(self):
        for i in range(200):
            self.put(f"c{i % 20}\\s{i}\\f.txt", 3)
        api = storage._dir_api()

        def slow_info(*a):              # a slow disk: the walk is still running when Cancel is pressed
            time.sleep(.003)
            return api[1](*a)
        with mock.patch.object(storage, "_api", [(api[0], slow_info) + api[2:]]), self.assertRaises(RuntimeError):
            new_scan(self.d, job=Job(cancel_after=1))
        # nothing left running
        time.sleep(.3)
        self.assertFalse([t for t in threading.enumerate() if t.name.startswith("scan-") and t.is_alive()])


if __name__ == "__main__":
    unittest.main()
