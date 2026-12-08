"""3.4.1: Settings' applyAll() ended in a TypeError since 3.4.0. It re-applied the lighter-effects state through SH.power,
but SH.power became js/power.js' (shutting down and restarting, no set()) in 3.4.0, so everything a caller did after it
(the "Settings imported." toast and its 'settings' event, redrawing a section after Reset or Undo, pcfit's first
refresh) never ran. The lighter-effects state is telemetry.js' SH.tele.power."""
import os
import re
import unittest

UI = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "stellarhub", "ui", "js")


def read(name):
    with open(os.path.join(UI, name), encoding="utf-8") as fh:
        return fh.read()


class ApplyAll(unittest.TestCase):
    def test_apply_all_uses_telemetrys_power_state(self):
        line = re.search(r"function applyAll\(\)[^\n]*", read("shell.js")).group(0)
        self.assertNotIn("SH.power", line, "SH.power is power.js' (shutting down), not the lighter-effects state")
        self.assertIn("SH.tele", line)

    def test_power_js_owns_sh_power_without_set(self):
        js = read("power.js")
        self.assertIn("SH.power = {", js)
        self.assertNotIn("set(", re.search(r"SH\.power = \{[^\n]*", js).group(0))

    def test_telemetry_keeps_its_power_on_sh_tele(self):
        self.assertRegex(read("telemetry.js"), r"SH\.tele = \{[^}]*\bpower\b")


if __name__ == "__main__":
    unittest.main()
