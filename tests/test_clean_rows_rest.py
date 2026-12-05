"""Super Optimizer > Cleanup: a temp folder with more first-level entries than the rows sent to the page (its largest
300) is still counted whole in "Selected". The page adds up the rows it got (less those skipped) as the category's
size, so 400 cleanable folders of 1 MB read as 300 MB while the cleanup deletes all 400. The engine now says what the
rest come to and the page adds it. Nothing is deleted: the measurement is mocked."""
import json
import os
import shutil
import subprocess
import unittest
from unittest import mock

from stellarhub.engine.removal import cleaner

MB = 1024 * 1024
UI = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "stellarhub", "ui")


def rows(n_clean, n_kept=0):
    out = [{"name": f"c{i}", "path": f"C:\\T\\c{i}", "kind": "dir", "size": MB, "files": 2, "status": "clean",
            "reason": "", "items": []} for i in range(n_clean)]
    out += [{"name": f"k{i}", "path": f"C:\\T\\k{i}", "kind": "dir", "size": MB, "files": 1, "status": "recent",
             "reason": "Used recently"} for i in range(n_kept)]
    return out


class Engine(unittest.TestCase):
    def scan(self, rs):
        cats = {"user_temp": {"id": "user_temp", "label": "Temp", "group": "Windows", "globs": [], "default": True,
                              "desc": "", "temp": True}}
        size = sum(r["size"] for r in rs if r["status"] == "clean")
        with mock.patch.object(cleaner, "categories", return_value=cats), \
                mock.patch.object(cleaner, "_measure", return_value=(size, 2 * len(rs), rs)), \
                mock.patch.object(cleaner, "in_use_isolated", return_value={}), \
                mock.patch.object(cleaner.system, "list_processes", return_value=[]):
            return cleaner.scan()[0]

    def test_the_rows_past_those_sent_are_counted(self):
        item = self.scan(rows(400, 5))
        self.assertEqual(len(item["rows"]), 300)
        sent = sum(r["size"] for r in item["rows"] if r["status"] == "clean")
        self.assertEqual(item["rest"], {"size": 100 * MB, "files": 200, "count": 100})
        self.assertEqual(sent + item["rest"]["size"], item["size"])

    def test_no_rest_when_everything_was_sent(self):
        self.assertNotIn("rest", self.scan(rows(10, 3)))


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class Page(unittest.TestCase):
    def test_selected_adds_the_rest(self):
        src = open(os.path.join(UI, "js", "modules", "optimizer.js"), encoding="utf-8").read()
        pick = [ln for ln in src.splitlines() if ln.startswith(("const skipNow = ", "const rowKey = ", "function applySkips("))]
        self.assertEqual(len(pick), 3)
        code = "\n".join(pick) + r"""
          const c = { rows: [{ path: 'a', status: 'clean', size: 5, files: 1 }, { path: 'b', status: 'clean', size: 7, files: 2 },
                             { path: 'k', status: 'recent', size: 9, files: 1 }], rest: { size: 100, files: 40, count: 20 } };
          applySkips(c); const all = [c.size, c.files];
          skipNow.add('b'); applySkips(c);
          const old = { rows: [{ path: 'a', status: 'clean', size: 5, files: 1 }] }; applySkips(old);
          console.log(JSON.stringify([all, [c.size, c.files], [old.size, old.files]]));
        """
        r = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), [[112, 43], [105, 41], [5, 1]])


if __name__ == "__main__":
    unittest.main()
