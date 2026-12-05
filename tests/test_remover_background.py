"""Program Remover's first visit, optimization round 1 (3.1.1): icons 4 at a time in the list's order, folders
listed by several threads (paths.folder_size_parallel, the same totals), the Store query while the desktop programs
are measured, the size cache written as it goes, and the icon races that made visible (an icon file read while
another thread was still writing it, the first .exe type icon asked by several threads)."""
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from unittest import mock

from stellarhub.engine import remover
from stellarhub.engine.removal import icons, paths
from stellarhub.engine.removal import programs as pm

WIN = os.name == "nt"


class FolderSize(unittest.TestCase):
    def test_same_as_one_thread(self):
        d = tempfile.mkdtemp(prefix="fsp_")
        try:
            n = 0
            for a in range(6):
                for b in range(4):
                    p = os.path.join(d, f"a{a}", f"b{b}", "c")
                    os.makedirs(p)
                    for k in range(3):
                        n += 1
                        with open(os.path.join(p if k else os.path.dirname(p), f"f{k}.bin"), "wb") as fh:
                            fh.write(b"x" * (n * 7))
            os.makedirs(os.path.join(d, "empty", "deeper"))
            want = paths.folder_size(d)
            self.assertEqual(want[1], 72)
            for w in (1, 2, 4, 8):
                self.assertEqual(paths.folder_size_parallel(d, workers=w), want)
            self.assertEqual(paths.folder_size_parallel(os.path.join(d, "empty")), (0, 0))
            self.assertEqual(paths.folder_size_parallel(os.path.join(d, "missing")), (0, 0))
        finally:
            shutil.rmtree(d, ignore_errors=True)

    @unittest.skipUnless(WIN, "Windows")
    def test_junctions_not_followed(self):
        import subprocess
        d, outside = tempfile.mkdtemp(prefix="fsj_"), tempfile.mkdtemp(prefix="fsj_out_")
        try:
            os.makedirs(os.path.join(d, "x"))
            with open(os.path.join(d, "x", "a.bin"), "wb") as fh:
                fh.write(b"0" * 1000)
            with open(os.path.join(outside, "big.bin"), "wb") as fh:
                fh.write(b"0" * 50000)
            subprocess.run(["cmd", "/c", "mklink", "/J", os.path.join(d, "j"), outside], capture_output=True)
            self.assertEqual(paths.folder_size_parallel(d), (1000, 1))
        finally:
            subprocess.run(["cmd", "/c", "rmdir", os.path.join(d, "j")], capture_output=True)
            shutil.rmtree(d, ignore_errors=True)
            shutil.rmtree(outside, ignore_errors=True)

    def test_an_unreadable_folder_does_not_hang(self):
        real = os.scandir
        d = tempfile.mkdtemp(prefix="fsu_")
        try:
            for s in ("a", "b"):
                os.makedirs(os.path.join(d, s))
                with open(os.path.join(d, s, "f"), "wb") as fh:
                    fh.write(b"12345")

            def scandir(p):
                if os.path.basename(p) == "a":
                    raise PermissionError(p)
                return real(p)
            with mock.patch.object(paths.os, "scandir", side_effect=scandir):
                self.assertEqual(paths.folder_size_parallel(d), (5, 1))
        finally:
            shutil.rmtree(d, ignore_errors=True)


class SizeCache(unittest.TestCase):
    def test_written_whole_while_measuring(self):
        d = tempfile.mkdtemp(prefix="szc_")
        try:
            with mock.patch.object(paths, "DATA_DIR", d), mock.patch.object(pm, "_SIZE_CACHE", None):
                c = pm._size_cache()
                stop = threading.Event()

                def writer():
                    i = 0
                    while not stop.is_set():
                        c[f"k{i % 5000}"] = [i, i]
                        i += 1
                t = threading.Thread(target=writer)
                t.start()
                try:
                    for _ in range(20):
                        pm.save_size_cache()
                        with open(os.path.join(d, "cache", "sizes.json"), encoding="utf-8") as fh:
                            self.assertIsInstance(json.load(fh), dict)
                finally:
                    stop.set()
                    t.join()
                self.assertFalse(os.path.exists(os.path.join(d, "cache", "sizes.json.tmp")))
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_read_once(self):
        d = tempfile.mkdtemp(prefix="szr_")
        try:
            os.makedirs(os.path.join(d, "cache"))
            with open(os.path.join(d, "cache", "sizes.json"), "w", encoding="utf-8") as fh:
                json.dump({"c:\\x": [1, 2]}, fh)
            with mock.patch.object(paths, "DATA_DIR", d), mock.patch.object(pm, "_SIZE_CACHE", None):
                got = []
                ts = [threading.Thread(target=lambda: got.append(id(pm._size_cache()))) for _ in range(8)]
                for t in ts:
                    t.start()
                for t in ts:
                    t.join()
                self.assertEqual(len(set(got)), 1)
                self.assertEqual(pm._size_cache(), {"c:\\x": [1, 2]})
        finally:
            shutil.rmtree(d, ignore_errors=True)


class _Job:
    def __init__(self):
        self.cancelled = False
        self.msgs = []

    def check(self):
        if self.cancelled:
            raise RuntimeError("cancelled")

    def progress(self, pct=None, text=None, force=False, **data):
        if data:
            self.msgs.append(data)


class RemoverBackground(unittest.TestCase):
    def progs(self):
        win = [{"id": f"w{i}", "name": f"Prog {i}", "source": "win32", "size": 0} for i in range(12)]
        old = [{"id": "s-old", "name": "Old store app", "source": "store", "size": 0}]
        return win, old

    def run_bg(self, store_delay=0.0, store=None, show_store=True, icon_of=None):
        win, old = self.progs()
        store = store if store is not None else [{"id": "s1", "name": "Calc", "source": "store", "size": 0, "icon": ""},
                                                 {"id": "s2", "name": "Paint", "source": "store", "size": 0, "icon": ""}]
        have = {}

        def get_icon(p, extract=True):
            if p["id"] in have:
                return have[p["id"]]
            if not extract:
                return None
            have[p["id"]] = (icon_of or (lambda p: "data:" + p["id"]))(p)
            return have[p["id"]]

        def get_store():
            time.sleep(store_delay)
            return store
        job = _Job()
        remover._progs.clear()
        remover._progs.update({p["id"]: p for p in win + old})
        try:
            with mock.patch.object(remover._icons, "get_icon", side_effect=get_icon), \
                    mock.patch.object(remover._pm, "get_store_apps", side_effect=get_store), \
                    mock.patch.object(remover._pm, "save_store_cache"), \
                    mock.patch.object(remover._pm, "save_size_cache") as saved, \
                    mock.patch.object(remover._pm, "real_size", side_effect=lambda p, cached_only=False: 100 + len(p["id"])), \
                    mock.patch.object(remover.settings, "load", return_value={"show_store": show_store}), \
                    mock.patch.object(remover.index, "warm"):
                remover.background(job)
        finally:
            ids = {p["id"] for p in remover._all()}
            remover._progs.clear()
        return job, saved, ids

    def merged(self, job):
        icons_, sizes, stores = {}, {}, []
        for m in job.msgs:
            icons_.update(m.get("icons") or {})
            sizes.update(m.get("sizes") or {})
            if m.get("store"):
                stores.append([s["id"] for s in m["store"]])
        return icons_, sizes, stores

    def test_everything_reaches_the_ui(self):
        job, saved, ids = self.run_bg()
        icons_, sizes, stores = self.merged(job)
        self.assertEqual(set(icons_), {f"w{i}" for i in range(12)} | {"s-old", "s1", "s2"})
        self.assertEqual(stores, [["s1", "s2"]])
        self.assertEqual(set(sizes), {f"w{i}" for i in range(12)} | {"s1", "s2"})
        self.assertEqual(ids, {f"w{i}" for i in range(12)} | {"s1", "s2"})      # the old Store list replaced
        self.assertTrue(saved.called)

    def test_store_sent_once_also_when_slow(self):
        job, _, _ = self.run_bg(store_delay=0.3)
        self.assertEqual(self.merged(job)[2], [["s1", "s2"]])

    def test_store_failed_keeps_the_cached_list(self):
        job, _, ids = self.run_bg(store=[])
        icons_, sizes, stores = self.merged(job)
        self.assertEqual(stores, [])
        self.assertIn("s-old", ids)
        self.assertIn("s-old", sizes)

    def test_store_hidden(self):
        win, _ = self.progs()
        with mock.patch.object(remover._pm, "get_store_apps", side_effect=AssertionError):
            job, _, _ = self.run_bg(show_store=False)
        self.assertEqual(self.merged(job)[2], [])

    def test_icons_asked_in_list_order(self):
        import concurrent.futures as cf
        submitted = []
        real_submit = cf.ThreadPoolExecutor.submit

        def submit(self, fn, *args, **kw):
            if args and isinstance(args[0], dict):
                submitted.append(args[0]["name"])
            return real_submit(self, fn, *args, **kw)
        job = _Job()
        progs = [{"id": f"p{i}", "name": n} for i, n in enumerate(["zeta", "Alpha", "mike", "bravo"])]
        with mock.patch.object(remover._icons, "get_icon", side_effect=lambda p, extract=True: "data:" + p["id"] if extract else None), \
                mock.patch.object(cf.ThreadPoolExecutor, "submit", submit):
            remover._extract_icons(job, progs, 0, 1, "Icons")
        self.assertEqual(submitted, ["Alpha", "bravo", "mike", "zeta"])     # the rows on screen first
        self.assertEqual(set(self.merged(job)[0]), {"p0", "p1", "p2", "p3"})

    def test_cancel_stops_and_saves(self):
        win, old = self.progs()
        job = _Job()
        calls = []

        def real_size(p, cached_only=False):
            calls.append(p["id"])
            job.cancelled = True
            time.sleep(0.01)
            return 5
        remover._progs.clear()
        remover._progs.update({p["id"]: p for p in win + old})
        try:
            with mock.patch.object(remover._icons, "get_icon", return_value="data:x"), \
                    mock.patch.object(remover._pm, "get_store_apps", return_value=[]), \
                    mock.patch.object(remover._pm, "save_size_cache") as saved, \
                    mock.patch.object(remover._pm, "real_size", side_effect=real_size), \
                    mock.patch.object(remover.settings, "load", return_value={"show_store": True}), \
                    mock.patch.object(remover.index, "warm"):
                with self.assertRaises(RuntimeError):
                    remover.background(job)
        finally:
            remover._progs.clear()
        self.assertLessEqual(len(calls), 4)     # the folders not started yet were not measured (4 run at once)
        self.assertTrue(saved.called)

    def test_cancel_holds_while_this_thread_is_slow_to_wake(self):
        """On a loaded PC the thread that waits for the sizes can wake up late after a cancel: the 4 measuring threads
        went on taking the folders not started yet (each 10 ms) until shutdown(cancel_futures) came, and all 12 were
        measured. Each one now looks at the cancel before it starts."""
        win, old = self.progs()
        main = threading.current_thread()

        class SlowJob(_Job):
            @property
            def cancelled(self):
                if threading.current_thread() is main:
                    time.sleep(0.3)             # this thread sees it late
                return self._c

            @cancelled.setter
            def cancelled(self, v):
                self._c = v
        job = SlowJob()
        calls = []

        def real_size(p, cached_only=False):
            calls.append(p["id"])
            job.cancelled = True
            time.sleep(0.01)
            return 5
        remover._progs.clear()
        remover._progs.update({p["id"]: p for p in win + old})
        try:
            with mock.patch.object(remover._icons, "get_icon", return_value="data:x"), \
                    mock.patch.object(remover._pm, "get_store_apps", return_value=[]), \
                    mock.patch.object(remover._pm, "save_size_cache"), \
                    mock.patch.object(remover._pm, "real_size", side_effect=real_size), \
                    mock.patch.object(remover.settings, "load", return_value={"show_store": True}), \
                    mock.patch.object(remover.index, "warm"):
                with self.assertRaises(RuntimeError):
                    remover.background(job)
        finally:
            remover._progs.clear()
        self.assertLessEqual(len(calls), 4, calls)


class IconRaces(unittest.TestCase):
    def test_type_icon_made_once(self):
        made = []

        def make():
            made.append(1)
            time.sleep(0.05)
            return b"png"
        key = ("test", time.time())
        out = []
        ts = [threading.Thread(target=lambda: out.append(icons._mem_get(key, make))) for _ in range(4)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        icons._mem.pop(key, None)
        self.assertEqual(made, [1])
        self.assertEqual(out, [b"png"] * 4)

    def test_shared_icon_never_read_half_written(self):
        d = tempfile.mkdtemp(prefix="icr_")
        try:
            exe1, exe2 = os.path.join(d, "one.exe"), os.path.join(d, "two.exe")
            for f in (exe1, exe2):
                with open(f, "wb") as fh:
                    fh.write(b"MZ" + os.urandom(64))

            def hicon_png(path, idx, size=48):
                time.sleep(0.02)
                return b"FIRST" if path == exe1 else b"SECOND"
            for rnd in range(5):
                shutil.rmtree(os.path.join(d, "cache"), ignore_errors=True)
                progs = [{"id": f"p{i}", "name": "x", "source": "win32", "icon": exe1, "uninstall": f'"{exe2}"'} for i in range(6)]
                with mock.patch.object(paths, "DATA_DIR", d), mock.patch.object(icons, "_hicon_png", side_effect=hicon_png), \
                        mock.patch.object(icons, "msi_info", return_value=None):
                    out = []
                    ts = [threading.Thread(target=lambda p=p: out.append(icons.get_icon(p))) for p in progs]
                    for t in ts:
                        t.start()
                    for t in ts:
                        t.join()
                self.assertEqual(set(out), {icons._uri(b"FIRST")}, rnd)
                left = [f for f in os.listdir(os.path.join(d, "cache", "icons")) if f.endswith(".tmp")]
                self.assertEqual(left, [])
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
