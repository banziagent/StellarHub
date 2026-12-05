"""Super Optimizer > Startup: a row groups the entries of one program, and a group with an all-users entry asks for
administrator mode before anything changes. Nothing real is changed: the startup entries are mocked."""
import unittest
from unittest import mock

from stellarhub.engine import optimizer


class FakeJob:
    cancelled = False

    def progress(self, *a, **k):
        pass

    def check(self):
        pass


ENTRIES = [
    {"id": "run|HKCU|0|App", "type": "run", "name": "App", "exe": r"C:\App\app.exe", "enabled": True,
     "where": "HKCU Run", "command": r"C:\App\app.exe"},
    {"id": "folder|HKCU|0|App.lnk", "type": "folder", "name": "App.lnk", "exe": r"C:\App\app.exe", "enabled": False,
     "where": "Startup folder", "command": r"C:\App\app.exe /tray"},
]


class StartupGroups(unittest.TestCase):
    def test_an_all_users_entry_asks_before_anything_changes(self):
        """A per-user entry first, an all-users one second, not in administrator mode: the per-user one was turned off,
        then the answer was "needs administrator mode", with that change said nowhere and nothing for Undo."""
        with mock.patch.object(optimizer, "_admin", return_value=False), \
                mock.patch.object(optimizer.startup, "set_enabled") as set_enabled:
            out = optimizer.startup_set(["run|HKCU|0|App", "run|HKLM|256|App"], False)
        self.assertEqual(out, {"needAdmin": True})
        set_enabled.assert_not_called()

    def test_as_administrator_both_change(self):
        with mock.patch.object(optimizer, "_admin", return_value=True), \
                mock.patch.object(optimizer.startup, "set_enabled") as set_enabled:
            out = optimizer.startup_set(["run|HKCU|0|App", "run|HKLM|256|App"], False)
        self.assertEqual(out["changed"], ["run|HKCU|0|App", "run|HKLM|256|App"])
        self.assertEqual(set_enabled.call_count, 2)


if __name__ == "__main__":
    unittest.main()
