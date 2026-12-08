"""Issue #44: at a 125 % scale the window sometimes painted the page in its top-left 1024 x 576 pixels only (the
window's 1280 x 720 / 1.25), the rest black. The app now checks that WebView2's bounds, its own windows and the page's
size match the window, at the moments that matter, and fits WebView2 again when they do not (winmgr.fit_webview).
The rule and its brake run here as they are; the measuring runs on real Win32 windows made for the test; the wiring
(who asks for a check) is read from the files. WebView2 itself does not run in these tests."""
import ctypes
import os
import re
import sys
import unittest
from ctypes import wintypes

from stellarhub import winmgr

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def src(*p):
    with open(os.path.join(ROOT, *p), encoding="utf-8") as fh:
        return fh.read()


class Rule(unittest.TestCase):
    M = staticmethod(winmgr.view_mismatch)

    def test_the_issue(self):
        # the page laid out for the whole window (1280 CSS px at a ratio of 1: 125 % scale, 80 % zoom), WebView2's
        # window 1024 x 576 inside the 1280 x 720 control
        self.assertEqual(self.M((1280, 720), (1280, 720), (1280, 720), [(1024, 576)], (1280, 720, 1.0)), ["child"])
        # the same thing seen as the bounds given in other units, and as the page laid out for the smaller size
        self.assertEqual(self.M((1280, 720), (1280, 720), (1024, 576)), ["bounds"])
        self.assertEqual(self.M((1280, 720), (1280, 720), None, [], (1024, 576, 1.0)), ["page"])
        self.assertEqual(self.M((1280, 720), (1024, 576), None), ["control"])

    def test_everything_right(self):
        self.assertEqual(self.M((1280, 720), (1280, 720), (1280, 720), [(1280, 720)], (1280, 720, 1.0)), [])
        # the page's whole CSS pixels times its ratio: 1920 x 1032 at 150 % and 100 % zoom is 1280 x 688 CSS px
        self.assertEqual(self.M((1920, 1032), (1920, 1032), (1920, 1032), [(1920, 1032)], (1279, 687, 1.5)), [])
        self.assertEqual(self.M((2560, 1528), (2560, 1528), None, [], (1707, 1019, 1.5)), [])   # 125 % zoom on 120 % scale
        # no child windows (visual hosting) or none visible: nothing to compare
        self.assertEqual(self.M((1280, 720), (1280, 720), (1280, 720), []), [])

    def test_minimized_or_hidden_never_mismatch(self):
        self.assertEqual(self.M((0, 0), (0, 0), (1280, 720), [(1024, 576)], (1280, 720, 1)), [])
        self.assertEqual(self.M(None, None, (1280, 720)), [])

    def test_on_a_monitor_at_another_scale_only_the_bounds_count(self):
        # Windows stretches a system-aware window there: real sizes legitimately differ from what the page measures
        self.assertEqual(self.M((1600, 900), (1600, 900), (1600, 900), [(1280, 720)], (1280, 720, 1.0), same_dpi=False), [])
        self.assertEqual(self.M((1600, 900), (1280, 720), (1024, 576), [(1280, 720)], None, same_dpi=False), ["bounds"])


class Brake(unittest.TestCase):
    def test_one_fix_every_two_seconds_and_three_in_a_row_per_size(self):
        g = winmgr.FitGate(gap=2.0, most=3)
        self.assertTrue(g.allow(0, (1280, 720)))
        self.assertFalse(g.allow(1, (1280, 720)))            # too soon
        self.assertTrue(g.allow(3, (1280, 720)))
        self.assertTrue(g.allow(6, (1280, 720)))
        self.assertFalse(g.allow(20, (1280, 720)))           # three did not cure it: left alone
        self.assertTrue(g.allow(22, (1600, 900)))            # until the window's size changes
        g.ok()                                               # or a check finds everything right
        self.assertTrue(g.allow(30, (1600, 900)))


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class Measuring(unittest.TestCase):
    """_real_sizes on two plain windows, one inside the other, as WebView2's window sits inside the control."""

    def test_window_control_and_the_window_inside(self):
        u32 = ctypes.WinDLL("user32")
        u32.CreateWindowExW.restype = ctypes.c_void_p
        u32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int, ctypes.c_int,
                                        ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        u32.DestroyWindow.argtypes = [ctypes.c_void_p]
        WS_POPUP, WS_CHILD, WS_VISIBLE = 0x80000000, 0x40000000, 0x10000000
        top = u32.CreateWindowExW(0, "STATIC", "t", WS_POPUP, 0, 0, 400, 300, None, None, None, None)
        if not top:
            self.skipTest("no window could be made here")
        try:
            ctl = u32.CreateWindowExW(0, "STATIC", "", WS_CHILD | WS_VISIBLE, 0, 0, 400, 300, top, None, None, None)
            u32.CreateWindowExW(0, "STATIC", "", WS_CHILD | WS_VISIBLE, 0, 0, 320, 240, ctl, None, None, None)
            hidden = u32.CreateWindowExW(0, "STATIC", "", WS_CHILD, 0, 0, 50, 50, ctl, None, None, None)
            inner = u32.CreateWindowExW(0, "STATIC", "", WS_CHILD | WS_VISIBLE, 0, 0, 10, 10, hidden, None, None, None)
            self.assertTrue(ctl and hidden and inner)
            m = winmgr._real_sizes(top, ctl)
            self.assertEqual((m["host"], m["control"]), ((400, 300), (400, 300)))
            self.assertEqual(m["kids"], [(320, 240)])        # direct and visible only
            self.assertIn(m["same_dpi"], (True, False))
            self.assertEqual(winmgr.view_mismatch(m["host"], m["control"], None, m["kids"]), ["child"])
            # the thread's own DPI awareness is given back
            self.assertEqual(winmgr._real_sizes(top, ctl)["control"], (400, 300))
        finally:
            u32.DestroyWindow(top)


class Wiring(unittest.TestCase):
    def test_the_page_asks_after_resizes_returns_and_long_jobs(self):
        js = src("stellarhub", "ui", "js", "shell.js")
        self.assertIn("SH.call('view_check', innerWidth, innerHeight, devicePixelRatio)", js)
        for hook in ("addEventListener('focus'", "visibilitychange", "SH.on('activity:end'"):
            self.assertIn(hook, js[js.index("function viewCheck"):])

    def test_the_app_asks_when_webview2_is_ready_and_the_window_is_restored(self):
        w = src("stellarhub", "winmgr.py")
        hook = w[w.index("def grant_media"):w.index("def wait_and_hook")]
        self.assertIn("watch_view(window)", hook)
        for ev in ("RasterizationScaleChanged", "DisplaySettingsChanged", "PowerModeChanged", "form.Activated"):
            self.assertIn(ev, w[w.index("def watch_view"):])
        api = src("stellarhub", "api", "main_window.py")
        self.assertRegex(api, r"def view_check\(self, w=None, h=None, dpr=None\)")
        self.assertIn('winmgr.fit_webview, args=(self._window, "restored")', api)

    def test_the_fix_sends_the_bounds_again(self):
        w = src("stellarhub", "winmgr.py")
        fix = w[w.index("def _refit"):w.index("def watch_view")]
        self.assertTrue(re.search(r"c\.Bounds = Rectangle\(0, 0, w, h - 1\)\s+c\.Bounds = Rectangle\(0, 0, w, h\)", fix))


if __name__ == "__main__":
    unittest.main()
