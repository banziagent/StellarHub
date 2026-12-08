"""Issue #10: on a PC with two or more dedicated graphics cards (an RX 7900 XTX and an RX 6900 XT) Home could only ever
show one of them. ui/js/gpusel.js decides which card Home shows (the setting homeGpu, the card's PCI place) and gives
each card's live values in the sample's own gpu fields, so Home, its tiles, its 3D view and the Graphics sheet all read
the chosen card the same way. Run in Node with 1, 2 and 3 cards, as pc_info and the sampler describe them; plus the
wiring the interface needs (the script loaded, the settings known and reset with Settings > Home)."""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

UI = Path(__file__).resolve().parent.parent / "stellarhub" / "ui"
GPUSEL = UI / "js" / "gpusel.js"

XTX = {"title": "AMD Radeon RX 7900 XTX", "vram": 24, "loc": [3, 0, 0]}
XT = {"name": "AMD Radeon RX 6900 XT", "kind": "discrete", "vram": 16, "driver": "32.0.21013.1000", "loc": [12, 0, 0]}
IGPU = {"name": "AMD Radeon(TM) Graphics", "kind": "integrated", "vram": None, "loc": [18, 0, 0]}
TWIN = {"name": "AMD Radeon RX 6900 XT", "kind": "discrete", "vram": 16, "driver": "32.0.21013.1000", "loc": [13, 0, 0]}

SAMPLE = {"gpu": 71, "gpuTemp": 63, "gpuPower": 288, "gpuClock": 2.5, "fanGpu": 41, "vram": 6.1, "vramTotal": 24,
          "gpuHotspot": 81, "gpuVolt": 1.05,
          "gpus": [{"name": "AMD Radeon RX 7900 XTX", "loc": [3, 0, 0], "gpu": 71, "temp": 63, "power": 288, "vram": 6.1, "vramTotal": 24},
                   {"name": "AMD Radeon RX 6900 XT", "loc": [12, 0, 0], "gpu": 4, "temp": 48, "power": 41, "clock": 0.5,
                    "vram": 0.4, "vramTotal": 16, "volt": 0.75, "state": None},
                   {"name": "AMD Radeon RX 6900 XT", "loc": [13, 0, 0], "gpu": 0, "temp": None, "power": None, "vram": None}]}


def gpu(*others, **kw):
    return dict(XTX, others=list(others), **kw)


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class GpuSelect(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        code = f"""
const R = require({json.dumps(str(GPUSEL))});
const S = {json.dumps(SAMPLE)};
const cases = {{
  one: R.cards({json.dumps(gpu(IGPU))}, {{ gpus: S.gpus.slice(0, 1) }}),
  oneNoList: R.cards({json.dumps(gpu(IGPU))}, {{}}),
  two: R.cards({json.dumps(gpu(XT, IGPU))}, S),
  three: R.cards({json.dumps(gpu(XT, TWIN))}, S),
  none: R.cards(null, {{}}),
  oldSheet: R.cards({json.dumps({"title": "AMD Radeon RX 7900 XTX", "vram": 24})}, S),
}};
const two = cases.two, three = cases.three;
console.log(JSON.stringify({{
  cases,
  ids: Object.fromEntries(Object.entries(cases).map(([k, l]) => [k, l.map(c => c.id)])),
  mainView: R.view(S, two[0]) === S,
  xtView: R.view(S, two[1]),
  twinView: R.view(S, three[2]),
  chosen: [R.index(two, '12:0:0'), R.index(two, 'gone'), R.index(two, '')],
  next: [R.next(three, '3:0:0', 1), R.next(three, '13:0:0', 1), R.next(three, '3:0:0', -1), R.next([], 'x', 1)],
  short: ['AMD Radeon RX 7900 XTX', 'NVIDIA GeForce RTX 4090', 'Intel(R) Arc(TM) A770 Graphics', 'AMD Radeon(TM) RX 6900 XT'].map(R.short),
}}));"""
        r = subprocess.run(["node", "-e", code], capture_output=True, text=True, encoding="utf-8", timeout=60)
        if r.returncode:
            raise AssertionError(r.stderr)
        cls.r = json.loads(r.stdout)

    def test_one_card_changes_nothing(self):
        self.assertEqual(self.r["ids"]["one"], ["3:0:0"])     # the integrated chip is not a choice
        self.assertEqual(self.r["ids"]["oneNoList"], ["3:0:0"])
        self.assertEqual(self.r["ids"]["none"], [])

    def test_two_and_three_cards_each_by_its_pci_place(self):
        self.assertEqual(self.r["ids"]["two"], ["3:0:0", "12:0:0"])
        self.assertEqual(self.r["ids"]["three"], ["3:0:0", "12:0:0", "13:0:0"])   # two of one model, still two choices
        main, xt = self.r["cases"]["two"]
        self.assertTrue(main["main"]) and self.assertFalse(xt["main"])
        self.assertEqual((xt["name"], xt["vram"], xt["driver"]), ("AMD Radeon RX 6900 XT", 16, "32.0.21013.1000"))

    def test_a_saved_sheet_without_other_cards_still_offers_them_from_the_sample(self):
        self.assertEqual(len(self.r["ids"]["oldSheet"]), 3)

    def test_the_chosen_cards_values_in_the_samples_own_fields(self):
        self.assertTrue(self.r["mainView"])                    # the main card is the sample, untouched
        x = self.r["xtView"]
        self.assertEqual((x["gpu"], x["gpuTemp"], x["gpuPower"], x["gpuClock"], x["vram"], x["vramTotal"], x["gpuVolt"]),
                         (4, 48, 41, 0.5, 0.4, 16, 0.75))
        self.assertIsNone(x["gpuHotspot"])                     # the main card's hot spot is not the other card's
        self.assertEqual(x["cpu"] if "cpu" in x else None, None)
        tw = self.r["twinView"]                                # the second card of the same model: its own place
        self.assertEqual((tw["gpu"], tw["gpuTemp"], tw["vram"], tw["vramTotal"]), (0, None, None, 16))

    def test_choice_switch_and_a_card_taken_out(self):
        self.assertEqual(self.r["chosen"], [1, 0, 0])          # a card no longer there: the main one
        self.assertEqual(self.r["next"], ["12:0:0", "3:0:0", "13:0:0", ""])

    def test_short_names(self):
        self.assertEqual(self.r["short"], ["RX 7900 XTX", "GeForce RTX 4090", "Arc A770 Graphics", "RX 6900 XT"])


class Wiring(unittest.TestCase):
    def test_loaded_after_telemetry_and_before_the_views(self):
        html = (UI / "index.html").read_text(encoding="utf-8")
        i = [html.index(f'src="js/{n}"') for n in ("telemetry.js", "gpusel.js", "shell.js", "home.js", "component-sheet.js")]
        self.assertEqual(i, sorted(i))

    def test_settings_known_and_in_settings_home(self):
        core = (UI / "js" / "core.js").read_text(encoding="utf-8")
        self.assertRegex(core, r"homeGpu: '', homeGpuAll: false")
        shell = (UI / "js" / "shell.js").read_text(encoding="utf-8")
        home = re.search(r"home: \[([^\]]*)\]", shell).group(1)
        self.assertIn("'homeGpu'", home) and self.assertIn("'homeGpuAll'", home)

    def test_every_home_view_reads_the_chosen_card(self):
        for f in ("home.js", "home/bento.js", "home/model3d.js", "component-sheet.js"):
            self.assertIn("SH.gpuSel", (UI / "js" / f).read_text(encoding="utf-8"), f)


if __name__ == "__main__":
    unittest.main()
