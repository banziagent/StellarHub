"""Benchmark > Disk: a result is compared only with runs on the same drive and test file size (round 6, #39).
The history's chart, the change shown beside each run and "best" mixed the HDD with the SSD and 64 MB with 1 GB."""
import unittest

from tests.test_ui_runtime import block, node, read

SRC = read("js", "modules", "benchmark.js")


class SameDriveOnly(unittest.TestCase):
    def test_only_runs_of_the_same_drive_and_size(self):
        code = block(SRC, "const latest = ", "r[k]));") + r"""
const disk = (drive, sizeMb, score) => ({ drive, sizeMb, score });
const H = { runs: [
  { kind: 'disk', at: 5, disk: disk('C:', 1024, 900) },
  { kind: 'disk', at: 4, disk: disk('D:', 1024, 120) },
  { kind: 'full', at: 3, disk: disk('c:', 1024, 880) },
  { kind: 'disk', at: 2, disk: disk('C:', 64, 2000) },
  { kind: 'cpu', at: 1, cpu: { score: 1 } },
] };
const at = L => L.map(r => r.at);
console.log(JSON.stringify({
  like: at(runsLike('disk', latest('disk'))),
  d: at(runsLike('disk', { disk: disk('D:', 1024) })),
  cpu: at(runsLike('cpu', latest('cpu'))),
  none: at(runsLike('disk', null)),
}));
"""
        got = node(code)
        self.assertEqual(got["like"], [5, 3])         # not D:'s 120, not the 64 MB file's 2000
        self.assertEqual(got["d"], [4])
        self.assertEqual(got["cpu"], [1])              # the other components are as before
        self.assertEqual(got["none"], [5, 4, 3, 2])

    def test_every_comparison_uses_it(self):
        self.assertIn("runsLike(id, latest(id))", block(SRC, "function renderComp(", "CT[id].chart = chart"))
        self.assertIn("sameAs(id, r[id], x[id])", block(SRC, "function histSide(", "c.chart.draw()"))
        self.assertIn("runsLike(id, { [id]: res })", block(SRC, "async function runComp(", "saveRun("))
        self.assertIn("runsLike(k, latest(k))", block(SRC, "function renderHistory(", "pts2"))


if __name__ == "__main__":
    unittest.main()
