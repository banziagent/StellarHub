"""4.0.0 (macOS and Linux): the widget's resize handles, its size limits and its position (api/widget.py, js/widget.js).

On Windows the handles hand the drag to Windows' own resize loop, the limits go to the WinForms window and the position
is tracked with its events. None of that exists on macOS / Linux, where every one of those calls failed (printed and did
nothing). There:
- widget_limits keeps the page's limits in logical px (device px / the page's devicePixelRatio);
- widget_drag_size is the page's own drag: within the limits, the edge opposite the dragged one fixed, the size saved
  for the size mode at the end; widget_drag_resize (Windows' loop) answers False without a word;
- the position is saved when the widget moves or is resized (pywebview's events) and given back when it opens, if
  that spot is on a screen;
- under Wayland a program can neither place its windows nor learn where they are: nothing is asked, saved or moved
  (no x / y at creation, the window grows from where the compositor keeps it), and nothing fails.
The window and pywebview are simulated: runs on every system."""
import io
import json
import os
import shutil
import subprocess
import tempfile
import types
import unittest
from contextlib import redirect_stdout
from unittest import mock

from webview.window import FixPoint

from stellarhub.api import widget as W

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Ev:
    def __init__(self):
        self.handlers = []

    def __iadd__(self, f):
        self.handlers.append(f)
        return self


class FakeWin:
    def __init__(self, x=1500, y=72, width=400, height=190, placeable=True):
        self._x, self._y, self.width, self.height = x, y, width, height
        self.placeable = placeable
        self.resized = []
        self.events = types.SimpleNamespace(moved=Ev(), resized=Ev(), closed=Ev(), shown=Ev())

    @property
    def x(self):
        assert self.placeable, "the position was asked under Wayland"
        return self._x

    @property
    def y(self):
        assert self.placeable, "the position was asked under Wayland"
        return self._y

    def resize(self, w, h, fix_point=None):
        self.resized.append((w, h, fix_point))
        self.width, self.height = w, h


class Host(W.WidgetApi):
    def __init__(self, win=None):
        self._widget = win
        self._widget_pos_timer = None
        self._tray = None
        self._quitting = False
        self.saved = {}

    def settings_get(self):
        return dict(self.saved)

    def settings_set(self, d):
        self.saved.update(d)
        return True

    def _tele_refresh(self):
        pass

    def _js(self, *a):
        pass

    def _sender_drop(self, w):
        pass


def screen(x, y, w, h):
    return types.SimpleNamespace(x=x, y=y, width=w, height=h)


class PosixCase(unittest.TestCase):
    wayland = False

    def setUp(self):
        win_mod = types.SimpleNamespace(wayland=lambda: self.wayland, GUI="qt")
        for p in (mock.patch.object(W.platform, "POSIX", True),
                  mock.patch.object(W.platform, "get", side_effect=lambda name: win_mod if name == "window" else None)):
            p.start()
            self.addCleanup(p.stop)


class Limits(PosixCase):
    def test_kept_in_logical_px(self):
        h = Host(FakeWin())
        self.assertTrue(h.widget_limits(464, 260, 1440, 900, 2))
        self.assertEqual(h._widget_lim, (232, 130, 720, 450))
        self.assertTrue(h.widget_limits(232, 130, 720, 450))            # no scale: 1
        self.assertEqual(h._widget_lim, (232, 130, 720, 450))
        self.assertFalse(Host(None).widget_limits(1, 1, 2, 2, 1))       # no widget
        self.assertFalse(h.widget_limits("a", 1, 2, 2, 1))

    def test_resize_stays_inside_them(self):
        win = FakeWin()
        h = Host(win)
        h.widget_limits(232, 130, 720, 450, 1)
        h.widget_resize(100, 2000)
        self.assertEqual(win.resized[-1], (232, 450, FixPoint.NORTH | FixPoint.EAST))   # the top-right corner stays
        h._widget_lim = None
        h.widget_resize(100, 2000)
        self.assertEqual(win.resized[-1][:2], (100, 2000))


class PageDrag(PosixCase):
    def test_the_opposite_edge_stays(self):
        want = {"w": FixPoint.EAST | FixPoint.NORTH, "e": FixPoint.WEST | FixPoint.NORTH,
                "n": FixPoint.WEST | FixPoint.SOUTH, "s": FixPoint.WEST | FixPoint.NORTH,
                "nw": FixPoint.EAST | FixPoint.SOUTH, "ne": FixPoint.WEST | FixPoint.SOUTH,
                "sw": FixPoint.EAST | FixPoint.NORTH, "se": FixPoint.WEST | FixPoint.NORTH}
        for edge, fix in want.items():
            win = FakeWin()
            self.assertTrue(Host(win).widget_drag_size(edge, 420, 220), edge)
            self.assertEqual(win.resized, [(420, 220, fix)], edge)

    def test_limits_and_the_saved_size(self):
        win = FakeWin()
        h = Host(win)
        h.widget_limits(232, 130, 720, 450, 1)
        h.widget_drag_size("se", 5000, 10)
        self.assertEqual(win.resized[-1][:2], (720, 130))
        self.assertNotIn("widgetSize_full", h.saved)                   # only at the end
        h.widget_drag_size("se", 500, 300, True)
        self.assertEqual(h.saved["widgetSize_full"], [500, 300])
        h.saved["widgetMode"] = "mini"
        h.widget_limits(200, 38, 900, 38, 1)
        h.widget_drag_size("e", 300, 38, True)
        self.assertEqual(h.saved["widgetSize_mini"], [300, 38])

    def test_refuses_what_it_should(self):
        self.assertFalse(Host(None).widget_drag_size("se", 400, 200))
        self.assertFalse(Host(FakeWin()).widget_drag_size("middle", 400, 200))
        with mock.patch.object(W.platform, "POSIX", False):
            self.assertFalse(Host(FakeWin()).widget_drag_size("se", 400, 200))

    def test_windows_loop_answers_false_quietly(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertFalse(Host(FakeWin()).widget_drag_resize("se"))
        self.assertEqual(out.getvalue(), "")


class Position(PosixCase):
    def test_saved_when_it_moves_and_given_back(self):
        win = FakeWin(x=1500.0, y=72.0, width=400)
        h = Host(win)
        with mock.patch.object(W.threading, "Timer") as timer:
            h._widget_track(win)
            self.assertEqual((len(win.events.moved.handlers), len(win.events.resized.handlers)), (1, 1))
            win.events.moved.handlers[0](1500, 72)
            timer.assert_called_once()
            timer.call_args[0][1]()                                    # the debounced save itself
        self.assertEqual(h.saved["widgetPos"], {"r": 1900.0, "y": 72.0})
        with mock.patch.object(W, "_screens", return_value=[screen(0, 0, 1920, 1080)]):
            self.assertEqual(h._widget_saved_pos(400), (1500, 72))
            self.assertEqual(h._widget_saved_pos(300), (1600, 72))      # the right edge is what is kept
        with mock.patch.object(W, "_screens", return_value=[screen(0, 0, 1280, 800)]):
            self.assertIsNone(h._widget_saved_pos(400))                # that monitor is gone
        with mock.patch.object(W, "_screens", return_value=[]):
            self.assertEqual(h._widget_saved_pos(400), (1500, 72))      # no screens known: as saved
        self.assertIsNone(Host()._widget_saved_pos(400))                 # nothing saved

    def test_opens_at_the_top_right_corner(self):
        h = Host()
        made = {}

        def create(*a, **k):
            made.update(k)
            return FakeWin()
        with mock.patch("webview.create_window", side_effect=create), \
                mock.patch.object(W, "_screens", return_value=[screen(0, 0, 1920, 1080)]):
            self.assertTrue(h.widget_toggle(400, 190))
        self.assertEqual((made["x"], made["y"]), (1920 - 400 - 28, 72))


class Wayland(PosixCase):
    wayland = True

    def test_nothing_is_asked_saved_or_moved(self):
        win = FakeWin(placeable=False)
        h = Host(win)
        h.saved["widgetPos"] = {"r": 1900, "y": 72}
        self.assertIsNone(h._widget_saved_pos(400))
        h._widget_track(win)
        self.assertEqual((win.events.moved.handlers, win.events.resized.handlers), ([], []))
        h._widget_save_pos(win)
        self.assertEqual(h.saved["widgetPos"], {"r": 1900, "y": 72})   # untouched
        h.widget_resize(420, 220)
        h.widget_drag_size("nw", 430, 230, True)
        self.assertEqual([f for *_, f in win.resized], [FixPoint.NORTH | FixPoint.WEST] * 2)
        self.assertEqual(h.saved["widgetSize_full"], [430, 230])

    def test_opens_where_the_compositor_puts_it(self):
        h = Host()
        h.saved["widgetPos"] = {"r": 1900, "y": 72}
        made = {}

        def create(*a, **k):
            made.update(k)
            return FakeWin(placeable=False)
        with mock.patch("webview.create_window", side_effect=create), \
                mock.patch.object(W, "_screens", return_value=[screen(0, 0, 1920, 1080)]):
            self.assertTrue(h.widget_toggle(400, 190))
        self.assertEqual((made["x"], made["y"]), (None, None))
        out = io.StringIO()
        with redirect_stdout(out):
            for f in h._widget.events.shown.handlers:
                f()
            h.widget_close()
        self.assertEqual(out.getvalue(), "")                           # no error printed on the way


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class PageSide(unittest.TestCase):
    """js/widget.js: the page's drag (outside WebView2) asks widget_drag_size one call at a time, inside the limits,
    and ends with a saving call; the limits carry the page's scale."""

    def test_drag_size_math(self):
        with open(os.path.join(ROOT, "stellarhub", "ui", "js", "widget.js"), encoding="utf-8") as fh:
            src = fh.read()
        i = src.index("function dragSize(")
        j = src.index("\nfunction pageDrag(", i)
        code = ("const limits = () => ({ minW: 232, minH: 130, maxW: 720, maxH: 450 });\n" + src[i:j] + "\n"
                + "const ev = (x, y) => ({ screenX: x, screenY: y });\n"
                + "console.log(JSON.stringify([dragSize('se', 100, 100, 400, 200, ev(150, 130)), dragSize('w', 100, 100, 400, 200, ev(50, 999)),"
                + " dragSize('n', 100, 100, 400, 200, ev(0, 130)), dragSize('ne', 100, 100, 400, 200, ev(10000, -10000))]));")
        tmp = tempfile.mkdtemp()
        try:
            f = os.path.join(tmp, "t.js")
            with open(f, "w", encoding="utf-8") as fh:
                fh.write(code)
            r = subprocess.run(["node", f], capture_output=True, text=True, encoding="utf-8", timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            got = json.loads(r.stdout.strip().splitlines()[-1])
        finally:
            shutil.rmtree(tmp, True)
        self.assertEqual(got, [[450, 230], [450, 200], [400, 170], [720, 450]])

    def test_windows_keeps_its_loop(self):
        with open(os.path.join(ROOT, "stellarhub", "ui", "js", "widget.js"), encoding="utf-8") as fh:
            src = fh.read()
        self.assertIn("const PAGE_DRAG = SH.inApp && !SH.webview2;", src)
        self.assertIn("SH.call('widget_drag_resize', h.dataset.edge)", src)
        self.assertIn("SH.call('widget_limits', ...v, d)", src)


if __name__ == "__main__":
    unittest.main()
