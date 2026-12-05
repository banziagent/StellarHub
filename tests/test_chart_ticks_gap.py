"""Chart y labels never overlap (round 6, #41): Live Monitor's Network chart at 1280 x 720 is 136 px tall, its plot
113 px; the top label (12 px under the top edge) and the first gridline's (4 px over its line) were 12 px apart and
"68 Mb/s" sat on "51 Mb/s". There the top one is left out; on a taller plot every label stays."""
import unittest

from tests.test_ui_runtime import block, node, read

SRC = read("js", "core.js")


def labels(T, B, n=4):
    code = "const FONT = '11.5px x'; const col = () => ({ faint: '#999', deep: '#000' });\nconst K = {\n" \
           + block(SRC, "    ticks(x, L, T, B, n, hi, lo, fmt) {", "\n    },") + r"""
};
const ys = []; const ctx = { save() {}, restore() {}, strokeText() {}, fillText(s, x, y) { ys.push([s, y]); } };
K.ticks(ctx, 0, %d, %d, %d, 68, 0, v => Math.round(v) + ' Mb/s');
console.log(JSON.stringify(ys));
""" % (T, B, n)
    return node(code)


class TicksGap(unittest.TestCase):
    def test_the_network_chart_at_1280x720(self):
        got = labels(6, 136 - 17)
        ys = [y for _, y in got]
        self.assertTrue(all(b - a >= 14 for a, b in zip(ys, ys[1:])), got)
        self.assertEqual([s for s, _ in got], ["51 Mb/s", "34 Mb/s", "17 Mb/s"])

    def test_a_tall_chart_keeps_the_top_label(self):
        got = labels(6, 297 - 17)
        self.assertEqual([s for s, _ in got], ["68 Mb/s", "51 Mb/s", "34 Mb/s", "17 Mb/s"])

    def test_too_short_for_labels(self):
        self.assertEqual(labels(6, 90), [])


if __name__ == "__main__":
    unittest.main()
