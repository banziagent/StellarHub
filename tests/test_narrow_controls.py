"""Segmented controls in a narrow window (issue #43): the highlight was placed once, so after the window was resized
it stayed where the selected button used to be, and long labels ("Наилучшее быстродействие") ran out of the control
and over the next one. Checked across every module and Settings section in a browser (en + ru, 1584 to 1024 px wide);
here the pieces that do it."""
import os
import re
import unittest

UI = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "stellarhub", "ui")


def read(*p):
    with open(os.path.join(UI, *p), encoding="utf-8") as fh:
        return fh.read()


class NarrowControls(unittest.TestCase):
    def test_every_placed_control_follows_its_size(self):
        js = read("js", "shell.js")
        body = re.search(r"function placeSeg\(s, snap\) \{(.*?)\n  \}", js, re.S)
        self.assertTrue(body)
        self.assertIn("segWatch(s);", body.group(1))
        watch = re.search(r"function segWatch\(s\) \{(.*?)\n  \}", js, re.S).group(1)
        self.assertIn("new ResizeObserver", watch)
        self.assertIn("placeSeg(g, true)", watch)          # snapped, no slide on every resize step
        self.assertIn("segWatch.ro.unobserve(g)", watch)   # a control taken off the page is let go

    def test_performance_labels_wrap_inside_their_buttons(self):
        css = read("css", "modules", "optimizer.css")
        self.assertIn("#v-optimizer :is(.pf-ctl,.pf-bgr) .seg{grid-auto-columns:minmax(0,1fr)}", css)
        rule = re.search(r"#v-optimizer :is\(\.pf-ctl,\.pf-bgr\) \.seg button\{([^}]*)\}", css).group(1)
        for d in ("white-space:normal", "height:auto", "overflow-wrap:anywhere"):
            self.assertIn(d, rule)
        # no later fixed height undoes it
        tail = css[css.index("#v-optimizer :is(.pf-ctl,.pf-bgr) .seg button{"):]
        self.assertNotRegex(tail, r"\.pf-(ctl|bgr) \.seg button\{[^}]*(?<!-)height:\d")


if __name__ == "__main__":
    unittest.main()
