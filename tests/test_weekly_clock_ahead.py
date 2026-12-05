"""The weekly report after the clock was set ahead (round 6, #25): a report decided on a wrong date in 2027 left
lastEnd there, and every week until then counted as already done."""
import json
import os

from stellarhub.engine import weekly
from tests import test_weekly as W


class ClockWasAhead(W.Base):
    S = {"autopilotRoutines": [{"id": "r", "on": True, "acts": [{"k": "clean"}]}]}

    def setUp(self):
        super().setUp()
        self.tasks.update(runs=3, gb=1.5)
        self.started(W.MONTH_AGO)
        with open(os.path.join(self.dir, "state.json"), "w", encoding="utf-8") as fh:
            json.dump({"since": W.MONTH_AGO, "last": "2027-W23", "lastEnd": W.at(2027, 6, 6, 18)}, fh)

    def test_the_week_is_reported_again(self):
        rep = self.tick(W.SUNDAY)
        self.assertEqual(rep["id"], "2026-W48")
        self.assertEqual(self.state()["lastEnd"], W.at(2026, 11, 29, 18))
        self.assertIsNone(self.tick(W.SUNDAY + 60))                   # and once, as always

    def test_a_week_ahead_is_still_taken_as_it_is(self):   # the clock set back a week after a report: not told twice
        with open(os.path.join(self.dir, "state.json"), "w", encoding="utf-8") as fh:
            json.dump({"since": W.MONTH_AGO, "last": "2026-W49", "lastEnd": W.SUNDAY + 7 * W.DAY - 3600}, fh)
        self.assertIsNone(self.tick(W.SUNDAY))

    def test_the_preview_starts_at_the_last_report_not_in_the_future(self):
        got = []
        real = weekly.build

        def build(s, start, end, now, *a):
            got.append(start)
            return real(s, start, end, now, *a)
        from unittest import mock
        with mock.patch.object(weekly, "build", side_effect=build):
            weekly.preview(W.SUNDAY + 2 * W.DAY, W.UTC)
        self.assertEqual(got, [W.at(2026, 11, 29, 18)])
