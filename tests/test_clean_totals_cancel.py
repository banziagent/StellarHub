"""Cleanup's numbers: the Recycle Bin counts in the totals, and a category a Cancel stopped halfway is not reported
as cleaned. The Recycle Bin is never emptied here (SHEmptyRecycleBinW and SHQueryRecycleBinW are stand-ins) and
every file is in a temporary folder of the test's own."""
import os
import shutil
import tempfile
import time
import types
import unittest
from unittest import mock

from stellarhub.engine.removal import cleaner


def _cats(root):
    return {"t": {"id": "t", "label": "Temp", "group": "g", "globs": [root], "grace": False, "default": True, "desc": ""},
            "recycle": {"id": "recycle", "label": "Recycle Bin", "group": "g", "globs": [], "recycle": True,
                        "default": True, "desc": ""}}


class _ThreeOldFiles(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="sh_cleantot_")
        old = time.time() - 30 * 86400
        for i in range(3):
            p = os.path.join(self.root, f"f{i}.log")
            with open(p, "wb") as fh:
                fh.write(b"x" * 100)
            os.utime(p, (old, old))

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)


class RecycleBinInTheTotals(_ThreeOldFiles):
    def test_deleted_never_goes_past_the_total(self):
        seen = []
        emptied = []
        shell = types.SimpleNamespace(SHEmptyRecycleBinW=lambda *a: emptied.append(a) or 0)
        fake_ctypes = types.SimpleNamespace(windll=types.SimpleNamespace(shell32=shell))
        with mock.patch.object(cleaner, "categories", return_value=_cats(self.root)), \
                mock.patch.object(cleaner, "recycle_info", return_value=(5000, 6000)), \
                mock.patch.object(cleaner, "ctypes", fake_ctypes):
            r = cleaner.clean(["t", "recycle"], on_progress=seen.append, in_use={})
        self.assertEqual(len(emptied), 1)
        self.assertEqual((r["deleted"], r["freed"]), (6003, 5300))
        last = seen[-1]
        # it used to say "Deleted 6,003 of 3 files" and "5.3 KB of 300 B freed"
        self.assertEqual((last["deleted"], last["total"]), (6003, 6003))
        self.assertEqual((last["freed"], last["totalBytes"]), (5300, 5300))
        for d in seen:
            self.assertLessEqual(d["deleted"], d["total"])


class CancelHalfway(_ThreeOldFiles):
    def _run(self, stop_after):
        files = [os.path.join(self.root, f"f{i}.log") for i in range(3)]

        def cancel():
            return sum(not os.path.exists(f) for f in files) >= stop_after
        seen = []
        with mock.patch.object(cleaner, "categories", return_value=_cats(self.root)):
            r = cleaner.clean(["t"], on_progress=seen.append, cancel=cancel, in_use={})
        return r, [d for d in seen if d.get("id") == "t"]

    def test_a_category_stopped_halfway_is_partial(self):
        r, cat = self._run(1)
        self.assertEqual(r["deleted"], 1)
        self.assertTrue(r["cancelled"])
        self.assertEqual(r["partial"], ["t"])   # the screen used to mark it "Cleaned"
        self.assertTrue(cat[-1]["partial"])

    def test_a_category_that_finished_before_the_cancel_is_not(self):
        r, cat = self._run(3)
        self.assertEqual(r["deleted"], 3)
        self.assertEqual(r["partial"], [])
        self.assertNotIn("partial", cat[-1])

    def test_the_screen_keeps_a_partial_category_as_not_cleaned(self):
        js = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "stellarhub", "ui", "js", "modules", "optimizer.js")
        with open(js, encoding="utf-8") as fh:
            src = fh.read()
        self.assertIn("finish(d.id, d.catFreed, !!d.partial)", src)
        self.assertIn("finish(id, f, (r.partial || []).includes(id))", src)
        body = src[src.index("const finish = (id, freedHere, partial)"):]
        body = body[:body.index("\n    ids.forEach")]
        self.assertLess(body.index("if (partial) { onCat && onCat(c); return; }"), body.index("t('Cleaned')"))


if __name__ == "__main__":
    unittest.main()
