"""Hangar's icon cache: two ids never share a file (round 6, #31). "Foo Bar" and "Foo_Bar" were both icons/Foo_Bar.png,
so one app showed the other's icon (and a miss of one was taken for both)."""
import os
import shutil
import tempfile
import unittest
from unittest import mock

from stellarhub.engine import hangar


class IconNames(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        p = mock.patch.object(hangar, "_data_dir", return_value=self.d)
        p.start()
        self.addCleanup(p.stop)

    def name(self, wid):
        return os.path.basename(hangar._icon_file(wid))

    def test_ids_that_differ_only_in_odd_characters(self):
        ids = ["Foo Bar", "Foo_Bar", "Foo/Bar", "Foo:Bar", "Fóo_Bar"]
        self.assertEqual(len({self.name(i) for i in ids}), len(ids))

    def test_usual_ids_keep_the_names_already_cached(self):
        for wid in ("Microsoft.VisualStudioCode", "9NBLGGH4NNS1", "Mozilla.Firefox.es-MX", "Notepad++.Notepad++"):
            self.assertEqual(self.name(wid), wid)

    def test_each_reads_its_own_icon(self):
        with open(hangar._icon_file("Foo Bar") + ".png", "wb") as fh:
            fh.write(b"\x89PNG one")
        self.assertIsNotNone(hangar._cached_icon("Foo Bar"))
        self.assertIsNone(hangar._cached_icon("Foo_Bar"))


if __name__ == "__main__":
    unittest.main()
