"""Scheduled Tasks' "Update apps" step installs only what Program Updater's own Update all would: never a version the
user chose to ignore, never an optional row (winget can't read the installed version: it would reinstall every time).
Nothing is installed: the engine calls are mocked."""
import sys
import unittest
from unittest import mock

from stellarhub.engine import autopilot


class FakeJob:
    cancelled = False
    id = "t"

    def progress(self, *a, **k):
        pass

    def log(self, line):
        pass

    def check(self):
        pass


ITEMS = [
    {"id": "Git.Git", "name": "Git", "to": "2.50.0", "source": "winget"},
    {"id": "Mozilla.Firefox", "name": "Mozilla Firefox", "to": "140.0", "source": "winget"},
    {"id": "Old.Tool", "name": "Old Tool", "to": "3.0", "source": "winget", "optional": True, "unknownVersion": True},
    {"id": "Pinned.App", "name": "Pinned App", "to": "1.1", "source": "winget", "pinned": True},
    {"id": "9NBLGGH4NNS1", "name": "App Installer", "to": "1.26", "source": "msstore"},
]


class AppsStep(unittest.TestCase):
    def run_step(self, p=None, k="apps", ignored=None):
        installed = []

        def job(_job, _label, mod, fn, *args):
            if fn == "scan_apps":
                return {"items": [dict(i) for i in ITEMS]}
            if fn == "install":
                installed.extend(i["id"] for i in args[0])
                return {"items": [{"st": "done"} for _ in args[0]]}
            raise AssertionError(fn)
        settings = {"updIgnored": ignored} if ignored is not None else {}
        with mock.patch.object(autopilot, "_job", side_effect=job), \
                mock.patch.object(autopilot, "_settings", return_value=settings), \
                mock.patch.object(autopilot, "_admin", return_value=True), \
                mock.patch.object(autopilot, "_emit"):
            out = autopilot._act(FakeJob(), {"k": k, "p": p or {}}, {"after": {}})
        return out, installed

    def test_optional_and_pinned_rows_are_left_alone(self):
        _out, installed = self.run_step()
        self.assertEqual(installed, ["Git.Git", "Mozilla.Firefox", "9NBLGGH4NNS1"])

    def test_an_ignored_version_is_not_installed(self):
        _out, installed = self.run_step(ignored={"Mozilla.Firefox": "140.0"})
        self.assertNotIn("Mozilla.Firefox", installed)
        self.assertIn("Git.Git", installed)

    def test_a_newer_version_than_the_ignored_one_is(self):
        """Ignore applies to one version (as on the page): the next one is offered again."""
        _out, installed = self.run_step(ignored={"Mozilla.Firefox": "139.0"})
        self.assertIn("Mozilla.Firefox", installed)

    def test_store_and_list_scopes_keep_the_same_rules(self):
        _out, installed = self.run_step(k="store", ignored={"9NBLGGH4NNS1": "1.26"})
        self.assertEqual(installed, [])
        _out, installed = self.run_step(p={"scope": "list", "list": ["old tool", "firefox"]})
        self.assertEqual(installed, ["Mozilla.Firefox"])

    def test_nothing_left_is_up_to_date(self):
        out, installed = self.run_step(p={"scope": "list", "list": ["old tool"]})
        self.assertEqual(installed, [])
        self.assertEqual(out[0], "ok")

    def test_listed_apps_are_whole_words_not_pieces_of_a_name(self):
        # "git" used to update Logitech G HUB too (a plain substring), "Notepad" Notepad++
        extra = [{"id": "Logitech.GHUB", "name": "Logitech G HUB", "to": "2025.1", "source": "winget"},
                 {"id": "Notepad++.Notepad++", "name": "Notepad++", "to": "8.8", "source": "winget"}]
        with mock.patch.object(sys.modules[__name__], "ITEMS", ITEMS + extra):
            _out, installed = self.run_step(p={"scope": "list", "list": ["git", "Notepad"]})
            self.assertEqual(installed, ["Git.Git"])
            _out, installed = self.run_step(p={"scope": "list", "list": ["Firefox", "notepad++", "Logitech.GHUB"]})
            self.assertEqual(installed, ["Mozilla.Firefox", "Logitech.GHUB", "Notepad++.Notepad++"])

    def test_a_damaged_ignore_list_changes_nothing(self):
        _out, installed = self.run_step(ignored=["Mozilla.Firefox"])
        self.assertEqual(installed, ["Git.Git", "Mozilla.Firefox", "9NBLGGH4NNS1"])


if __name__ == "__main__":
    unittest.main()
