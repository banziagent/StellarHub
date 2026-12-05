"""Tools > Controller: each controller keeps its own checklist, drift and trails (round 6, #39). Switching to the
second controller showed the first one's buttons as tested and its resting positions as the new one's drift."""
import unittest

from tests.test_ui_runtime import block, node, read

SRC = read("js", "modules", "tester.js")


class PerController(unittest.TestCase):
    def test_switching_keeps_each_ones_own(self):
        code = "const pd = { cur: '', per: {}, tested: new Set(), hist: [[], []], rest: [{ win: [] }, { win: [] }], " \
               "hz: 0, hzMax: 0, cnt: 0, ts: -1, lastAx: [0, 0, 0, 0], shown: {} };\n" \
               + block(SRC, "function pdSwitch(gp) {", "\n}") + r"""
const A = { index: 0, id: 'Xbox Controller' }, B = { index: 1, id: 'DualSense' };
const out = {};
out.first = pdSwitch(A);
pd.tested.add('b0'); pd.tested.add('b1'); pd.rest[0].win.push([0.2, 0.1]); pd.rest[0].has = true; pd.hzMax = 250; pd.hz = 250;
out.again = pdSwitch(A);
out.toB = pdSwitch(B);
out.b = { tested: [...pd.tested], rest: pd.rest[0].win.length, has: !!pd.rest[0].has, hzMax: pd.hzMax, hz: pd.hz };
pd.tested.add('b3');
out.backToA = pdSwitch(A);
out.a = { tested: [...pd.tested].sort(), rest: pd.rest[0].win.length, hzMax: pd.hzMax };
pdSwitch(B);
out.b2 = [...pd.tested];
console.log(JSON.stringify(out));
"""
        got = node(code)
        self.assertTrue(got["first"])
        self.assertFalse(got["again"])                 # the same one: nothing reset
        self.assertTrue(got["toB"])
        self.assertEqual(got["b"], {"tested": [], "rest": 0, "has": False, "hzMax": 0, "hz": 0})
        self.assertTrue(got["backToA"])
        self.assertEqual(got["a"], {"tested": ["b0", "b1"], "rest": 1, "hzMax": 250})
        self.assertEqual(got["b2"], ["b3"])

    def test_the_view_follows_the_controller(self):
        self.assertIn("pdSwitch(gp)", block(SRC, "function pdUpdate(force) {", "\n}"))


if __name__ == "__main__":
    unittest.main()
