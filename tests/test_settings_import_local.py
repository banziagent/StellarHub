"""Settings > Import (round 6, #38).

- A settings file from another PC no longer brings that PC's own state: Adjust automatically and the settings changed by
  hand there (autoTune, tuneTouched), Home's pending items and activity, Scheduled Tasks' run log, Device Tester's
  keyboard results and best click speed, the widget's sizes and whether it was open, whether a controller was seen.
- When the settings file can't be read right now, the import says nothing was imported (it said "Settings imported."
  and the page showed values that were never saved).
- What the import changed counts as the user's own choice for Adjust automatically (pcfit.js)."""
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from stellarhub import config, settings
from tests.test_round10d import node
from tests.test_ui_dialogs import read


class ImportLeavesThisPcsState(unittest.TestCase):
    def test_this_pcs_own_state_stays(self):
        other = {"theme": "dusk", "autopilotRoutines": [{"id": "r1"}], "hangarKits": [{"id": "k"}], "updIgnored": ["x"],
                 "autoTune": False, "tuneTouched": {"intensity": 1}, "pcFit": {"tier": "full"}, "pending": {"upd": {"n": 3}},
                 "activity": [{"t": "x"}], "autopilotLog": [{"id": 1}], "testerKbMissing": {"laptop": ["F13"]},
                 "testerKbPick": {"lang": "fr", "over": "en"}, "cpsBest": 14.2, "widgetSize_full": [400, 300],
                 "widgetSize_mini": [200, 80], "widgetWasOpen": True, "gamepadSeen": True}
        got = settings.import_filter(other)
        self.assertEqual(got, {"theme": "dusk", "autopilotRoutines": [{"id": "r1"}], "hangarKits": [{"id": "k"}],
                               "updIgnored": ["x"]})


class ImportNotSaved(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="sh-import-")
        self.addCleanup(shutil.rmtree, self.d, True)
        self.path = os.path.join(self.d, "settings.json")
        with open(self.path, "w", encoding="utf-8") as fh:
            json.dump({"theme": "deep"}, fh)
        p = mock.patch.object(config, "SETTINGS", self.path)
        p.start()
        self.addCleanup(p.stop)

    def test_a_file_that_cant_be_read_now_imports_nothing(self):
        from stellarhub.api.settings_api import SettingsApi
        shared = os.path.join(self.d, "shared.json")
        with open(shared, "w", encoding="utf-8") as fh:
            json.dump({"theme": "light"}, fh)

        class Api(SettingsApi):
            _tray = _widget = _panel = _sampler = None

            def _js(self, *a, **k):
                pass
        api = Api()
        api._window = mock.Mock(**{"create_file_dialog.return_value": (shared,)})
        with mock.patch.object(settings, "load_strict", side_effect=PermissionError("locked")):
            out = api.import_settings()
        self.assertEqual(out, "notSaved")
        with open(self.path, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), {"theme": "deep"})
        self.assertEqual(api.import_settings(), {"theme": "light"})   # readable again: imported


class ImportedSettingsAreTheUsersOwn(unittest.TestCase):
    def test_adjust_automatically_leaves_them_be(self):
        src = read("js", "pcfit.js").replace("\r\n", "\n")
        self.assertTrue("SH.on('settings:imported'" in src, "pcfit.js does not listen to the import")
        i = src.index("SH.on('settings:imported'")
        on = src[i:src.index("\n});\n", i) + 5]
        code = r"""
const KEYS = ['intensity', 'starCount', 'camera']; const handlers = {};
const state = { settings: { tuneTouched: { camera: 1 } } };
const SH = { on: (n, f) => { handlers[n] = f; }, setSetting: (k, v) => { state.settings[k] = v; } };
const touched = () => state.settings.tuneTouched || {};
""" + on + r"""
handlers['settings:imported']({ keys: ['theme', 'starCount', 'camera'] });
console.log(JSON.stringify(state.settings.tuneTouched));
"""
        self.assertEqual(node(self, code), {"camera": 1, "starCount": 1})


if __name__ == "__main__":
    unittest.main()
