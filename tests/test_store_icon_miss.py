"""A Store app's icon that failed once is asked again later (round 6, #31): the miss was cached until the app's version
changed, so a moment when the Start menu could not answer left the app without its icon for good."""
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

from stellarhub.engine.removal import icons

PNG = b"\x89PNG\r\n\x1a\n" + b"icon" * 10


class StoreIconMiss(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.answers = [None, PNG]
        self.asked = 0

        def parsed(_):
            self.asked += 1
            return self.answers.pop(0) if self.answers else PNG
        for p in (mock.patch.object(icons.paths, "data_path", side_effect=lambda *a, make=True: os.path.join(self.d, *a)),
                  mock.patch.object(icons, "_candidates", side_effect=lambda p: iter([("Contoso.App_abc!App", "aumid")])),
                  mock.patch.object(icons, "_parsed_png", side_effect=parsed),
                  mock.patch.object(icons, "_looks_blank", side_effect=lambda d: not d)):
            p.start()
            self.addCleanup(p.stop)
        self.app = {"name": "Contoso", "version": "1.0", "source": "store"}

    def age(self, seconds):
        f = os.path.join(self.d, "cache", "icons")
        for n in os.listdir(f):
            t = time.time() - seconds
            os.utime(os.path.join(f, n), (t, t))

    def test_a_miss_is_trusted_for_a_while_then_asked_again(self):
        self.assertIsNone(icons.get_icon(self.app))           # the Start menu did not answer this time
        self.assertIsNone(icons.get_icon(self.app))           # kept: not asked again at once
        self.assertEqual(self.asked, 1)
        self.age(getattr(icons, "AUMID_MISS_TTL", 6 * 3600) + 60)
        self.assertIsNone(icons.get_icon(self.app, extract=False))   # the quick look never extracts
        self.assertTrue(icons.get_icon(self.app).startswith("data:image/png;base64,"))
        self.assertEqual(self.asked, 2)


if __name__ == "__main__":
    unittest.main()
