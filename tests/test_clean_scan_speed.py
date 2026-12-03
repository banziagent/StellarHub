"""The cleanup scan reads the disk while the slow "which program has this open" query runs elsewhere."""
import os
import tempfile
import time
import unittest

from stellarhub.engine.removal import cleaner


class LazyInUse(unittest.TestCase):
    def test_temp_entries_wait_for_the_in_use_answer_only_after_reading(self):
        with tempfile.TemporaryDirectory() as root:
            for n in ("a", "b"):
                os.makedirs(os.path.join(root, n))
                with open(os.path.join(root, n, "f.tmp"), "wb") as f:
                    f.write(b"x" * 10)
            old = time.time() - 40 * 86400
            for n in ("a", "b"):
                os.utime(os.path.join(root, n, "f.tmp"), (old, old))
                os.utime(os.path.join(root, n), (old, old))
            order = []

            def late():
                order.append("asked")
                return {cleaner._norm(os.path.join(root, "b")): "demo.exe"}

            ticks = []
            rows = cleaner.temp_entries(root, 7, (), late, tick=lambda i, n: ticks.append((i, n)))
            by = {r["name"]: r for r in rows}
            self.assertEqual(by["a"]["status"], "clean")
            self.assertEqual(by["b"]["status"], "in_use")
            self.assertEqual(order, ["asked"])          # asked once, after the walk
            self.assertEqual(ticks[-1], (2, 2))
            same = cleaner.temp_entries(root, 7, (), {cleaner._norm(os.path.join(root, "b")): "demo.exe"})
            self.assertEqual([(r["name"], r["status"], r["size"]) for r in rows],
                             [(r["name"], r["status"], r["size"]) for r in same])

    def test_one_pool_measures_each_folder_on_its_own(self):
        """_walk_each gives each first-level folder the same files, bytes and newest date as walking it alone."""
        with tempfile.TemporaryDirectory() as root:
            roots = []
            for i in range(40):
                r = os.path.join(root, f"t{i}")
                for j in range(i % 4):
                    d = os.path.join(r, *[f"d{k}" for k in range(j + 1)])
                    os.makedirs(d, exist_ok=True)
                    with open(os.path.join(d, "f.bin"), "wb") as f:
                        f.write(b"x" * (i + j))
                os.makedirs(r, exist_ok=True)
                roots.append(r)
            done = []
            got = cleaner._walk_each(roots, workers=4, on_done=done.append)
            for r, (files, size, newest) in zip(roots, got):
                st = {}
                f, s, _ = cleaner._walk([r], None, stats=st)
                self.assertEqual((files, size, newest), (f, s, st["newest"]), r)
            self.assertEqual(done[-1], len(roots))
            self.assertEqual(cleaner._walk_each([]), [])

    def test_in_use_isolated_sees_this_process(self):
        got = cleaner.in_use_isolated(2.0)
        self.assertIn(cleaner._norm(os.getcwd()), got)


class InUseIndex(unittest.TestCase):
    """temp_entries asks "who uses this?" for every first-level entry through one index of the open paths: the
    answer must be the one _user_for gives (the first open path in the snapshot's order, at or below the entry)."""

    def test_same_answer_as_asking_each_open_file(self):
        import random
        rnd = random.Random(7)
        parts = ["c:", "users", "me", "appdata", "local", "temp", "a", "ab", "a b", "x.tmp", "x", "\u00e9t\u00e9"]
        in_use = {}
        for _ in range(400):
            p = "\\".join(rnd.choice(parts) for _ in range(rnd.randint(1, 7)))
            in_use.setdefault(cleaner._norm(p), rnd.choice(("a.exe", "b.exe", "c.exe", "d.exe")))
        in_use.setdefault("\\\\server\\share\\f.txt", "net.exe")
        asked = list(in_use) + ["\\", "\\\\server", "\\\\server\\share", "c:\\", "c:\\users\\m", "c:\\users\\me\\"]
        for _ in range(2000):
            asked.append("\\".join(rnd.choice(parts) for _ in range(rnd.randint(1, 7))))
        idx = cleaner._users_index(in_use)
        for p in asked:
            self.assertEqual(idx.get(cleaner._norm(p)), cleaner._user_for(p, in_use), p)

    def test_the_first_open_path_wins(self):
        in_use = {"c:\\t\\a\\deep.txt": "first.exe", "c:\\t\\a": "second.exe", "c:\\t\\b": "b.exe",
                  "c:\\t\\b\\in.txt": "late.exe"}
        idx = cleaner._users_index(in_use)
        for p in ("c:\\t\\a", "c:\\t\\b", "c:\\t\\b\\in.txt", "c:\\t", "c:\\t\\a\\deep.txt"):
            self.assertEqual(idx.get(p), cleaner._user_for(p, in_use), p)
        self.assertEqual(idx["c:\\t\\a"], "first.exe")
        self.assertEqual(idx["c:\\t\\b\\in.txt"], "late.exe")

    def test_temp_entries_marks_the_folders_and_files_in_use(self):
        with tempfile.TemporaryDirectory() as root:
            old = time.time() - 40 * 86400
            for n in ("busy", "busy2", "free"):
                os.makedirs(os.path.join(root, n, "sub"))
                p = os.path.join(root, n, "sub", "f.tmp")
                with open(p, "wb") as f:
                    f.write(b"x" * 10)
                os.utime(p, (old, old))
                os.utime(os.path.join(root, n, "sub"), (old, old))
                os.utime(os.path.join(root, n), (old, old))
            for n in ("held.log", "loose.log"):
                p = os.path.join(root, n)
                with open(p, "wb") as f:
                    f.write(b"y" * 5)
                os.utime(p, (old, old))
            in_use = {cleaner._norm(os.path.join(root, "busy", "sub", "f.tmp")): "deep.exe",
                      cleaner._norm(os.path.join(root, "busy2")): "top.exe",
                      cleaner._norm(os.path.join(root, "held.log")): "log.exe"}
            rows = cleaner.temp_entries(root, 7, (), in_use)
            by = {r["name"]: r for r in rows}
            self.assertEqual((by["busy"]["status"], by["busy"]["process"]), ("in_use", "deep.exe"))
            self.assertEqual((by["busy2"]["status"], by["busy2"]["process"]), ("in_use", "top.exe"))
            self.assertEqual(by["free"]["status"], "clean")
            loose = by[cleaner.tr(cleaner.LOOSE)]
            self.assertEqual((loose["files"], loose["kept"]), (1, 1))
            self.assertEqual(loose["items"], [(os.path.join(root, "loose.log"), 5)])


if __name__ == "__main__":
    unittest.main()
