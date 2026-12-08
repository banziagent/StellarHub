"""Memory given back in the tray (3.4, Discussion #32): after the window has been hidden in the tray for a while, the
main window's WebView2 control is closed, and opening the window makes a new one that comes back to where the user
was. Fakes stand in for pywebview's window and WebView2 (it cannot start in a test)."""
import os
import sys
import threading
import time
import types
import unittest
from unittest import mock

os.environ.setdefault("STELLARHUB_NO_DIALOGS", "1")
os.environ.setdefault("STELLARHUB_NO_SPLASH", "1")

from stellarhub import pagefree  # noqa: E402
from stellarhub.api import Api  # noqa: E402
from tests.test_lazy_page import Win, fake_splash, wait_for  # noqa: E402


class Setting(unittest.TestCase):
    def test_minutes(self):
        self.assertEqual(pagefree.minutes({}), 0, "off by default in 3.4.0 (opt-in)")
        self.assertEqual(pagefree.minutes(None), 0)
        self.assertEqual(pagefree.minutes({"trayFree": "30"}), 30)
        self.assertEqual(pagefree.minutes({"trayFree": "60"}), 60)
        self.assertEqual(pagefree.minutes({"trayFree": "0"}), 0, "never")
        self.assertEqual(pagefree.minutes({"trayFree": 0}), 0)
        self.assertEqual(pagefree.minutes({"trayFree": "7"}), 0, "not one of the choices")
        self.assertEqual(pagefree.minutes({"trayFree": "x"}), 0)
        self.assertEqual(pagefree.minutes({"trayFree": "10"}), 10)

    def test_due(self):
        self.assertFalse(pagefree.due(1000, None, 0, 10), "on screen")
        self.assertFalse(pagefree.due(1000, 500, 0, 10), "hidden for less than 10 min")
        self.assertTrue(pagefree.due(1100, 500, 0, 10))
        self.assertFalse(pagefree.due(1100, 500, 0, 0), "never")
        self.assertFalse(pagefree.due(1100, 500, 0, 10, busy=True), "something running")
        self.assertFalse(pagefree.due(1100, 500, 900, 10), "the page (re)loaded later: counted from then")
        self.assertTrue(pagefree.due(1500, 500, 900, 10))


class FakeApi:
    def __init__(self, **kw):
        self._page, self._reveal_pending, self._quitting, self._tray = "ready", False, False, object()
        self._visible, self._hidden_at, self._page_at, self._free_asked, self._freed_at = False, 0.0, 0.0, -1e9, None
        self.settings = {"trayFree": "10"}
        self.asked, self.loaded, self.panel = 0, 0, []
        self.__dict__.update(kw)

    def settings_get(self):
        return self.settings

    def _taskbar_busy(self):
        return False

    def _free_ask(self):
        self.asked += 1

    def _load_page(self):
        self.loaded += 1

    def _panel_free(self, now, mins):
        self.panel.append(mins)


class Step(unittest.TestCase):
    def step(self, a, now, jobs=False, cpu=(5.0, "p"), fs=0):
        with mock.patch.object(pagefree, "_jobs_running", return_value=jobs), \
                mock.patch.object(pagefree, "_cpu", return_value=cpu), mock.patch.object(pagefree, "_fullscreen", return_value=fs):
            return pagefree.step(a, now)

    def test_asks_the_page_once_due_and_again_only_later(self):
        a = FakeApi()
        self.step(a, 500)
        self.assertEqual(a.asked, 0, "hidden for 500 s only")
        self.step(a, 601)
        self.assertEqual(a.asked, 1)
        self.step(a, 631)
        self.assertEqual(a.asked, 1, "a page that said not now is not asked every 30 s")
        self.step(a, 601 + pagefree.ASK_AGAIN_S)
        self.assertEqual(a.asked, 2)
        self.assertEqual(a.panel, [10, 10, 10, 10], "the tray panel follows the same setting")

    def test_never_while_running_on_screen_or_set_to_never(self):
        a = FakeApi()
        self.step(a, 9999, jobs=True)
        a2 = FakeApi(_visible=True)
        self.step(a2, 9999)
        a3 = FakeApi(settings={"trayFree": "0"})
        self.step(a3, 9999)
        a4 = FakeApi(_page="loading")
        self.step(a4, 9999)
        a5 = FakeApi(_tray=None)   # no tray icon: a hidden window can only be minimized, nothing to free
        self.step(a5, 9999)
        a6 = FakeApi(_taskbar_busy=lambda: True)
        self.step(a6, 9999)
        self.assertEqual([x.asked for x in (a, a2, a3, a4, a5, a6)], [0] * 6)

    def test_a_page_closed_for_hours_loads_in_the_background_when_the_pc_is_quiet(self):
        a = FakeApi(_page="unloaded", _freed_at=100.0)
        self.step(a, 200)
        self.assertEqual(a.loaded, 0)
        later = 100 + pagefree.UPDATES_EVERY_S + 1
        self.step(a, later, cpu=(80.0, "p"))
        self.step(a, later, fs=1)
        self.step(a, later, cpu=(None, "p"))
        self.assertEqual(a.loaded, 0, "busy, full screen or not measured yet")
        self.step(a, later)
        self.assertEqual(a.loaded, 1)
        self.assertEqual(a.asked, 0)


class Form:
    """The main window's WinForms form, as pagefree sees it."""
    def __init__(self):
        self.removed, self.browser, self.webview = [], None, None
        self.Controls = types.SimpleNamespace(Remove=self.removed.append)

    def BeginInvoke(self, action):
        action()


class Control:
    def __init__(self):
        self.disposed = False

    def Dispose(self):
        self.disposed = True


class Native(unittest.TestCase):
    def setUp(self):
        sysmod = types.ModuleType("System")
        sysmod.Action = lambda fn: fn
        made = []

        class EdgeChrome:
            def __init__(self, form, window, folder):
                self.webview, self.user_data_folder = Control(), folder
                made.append((form, window, folder))
        ec = types.ModuleType("webview.platforms.edgechromium")
        ec.EdgeChrome = EdgeChrome
        self.made = made
        p = mock.patch.dict(sys.modules, {"System": sysmod, "webview.platforms.edgechromium": ec})
        p.start()
        self.addCleanup(p.stop)
        # `from webview.platforms import edgechromium` reads the package's attribute first once another test imported it
        pkg = sys.modules.get("webview.platforms")
        if pkg is not None:
            p = mock.patch.object(pkg, "edgechromium", ec, create=True)
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(pagefree._kept.clear)

    def test_unload_closes_the_control_and_reload_makes_one_in_the_same_folder(self):
        form = Form()
        wv = Control()
        form.browser = types.SimpleNamespace(webview=wv, user_data_folder=r"C:\data\wv")
        form.webview = wv
        win = types.SimpleNamespace(native=form, uid="master")
        done = []
        self.assertTrue(pagefree.unload(win, on_done=done.append))
        self.assertEqual(form.removed, [wv])
        self.assertTrue(wv.disposed)
        self.assertTrue(wait_for(lambda: done == [True]))
        hooks = []
        self.assertTrue(pagefree.reload(win, after=(hooks.append,)))
        self.assertEqual(self.made, [(form, win, r"C:\data\wv")])
        self.assertIs(form.webview, form.browser.webview)
        self.assertIsNot(form.webview, wv)
        self.assertEqual(hooks, [win], "StellarHub's hooks go on the new control")

    def test_a_failure_says_so_and_changes_nothing(self):
        form = Form()
        form.browser = None
        win = types.SimpleNamespace(native=form, uid="master")
        done = []
        pagefree.unload(win, on_done=done.append)
        self.assertTrue(wait_for(lambda: done == [False]))
        self.assertEqual(form.removed, [])


class ApiFlow(unittest.TestCase):
    def api(self):
        a = Api()
        a._window = Win()
        a._visible = False
        a._page = "ready"
        a._tray = object()
        a._hidden_at = time.monotonic() - 3600
        a._page_at = time.monotonic() - 3600
        for p in (mock.patch.object(a, "_tele_refresh"), mock.patch.object(a, "settings_get", return_value={"trayFree": "10"}),
                  mock.patch("stellarhub.engine.jobs.running", return_value=[])):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(lambda: [s.stop() for s in a._senders.values()])
        return a

    def free(self, a, ticket):
        timers = []

        class T:
            def __init__(self, s, fn):
                self.fn, self.daemon = fn, False
                timers.append(self)

            def start(self):
                pass
        with mock.patch.object(threading, "Timer", T):
            r = a.page_free(ticket)
        return r, timers

    def test_the_page_is_let_go_and_comes_back_where_the_user_was(self):
        a = self.api()
        tk = {"mod": "drivers", "tab": "all", "scroll": 120}
        r, timers = self.free(a, tk)
        self.assertTrue(r)
        with mock.patch("stellarhub.pagefree.unload") as unload:
            timers[0].fn()
        unload.assert_called_once_with(a._window)
        self.assertEqual(a._page, "unloaded")
        a._js("SH.emit('x')")
        self.assertEqual(a._senders, {}, "nothing is sent to a page that is not there")
        splash = types.SimpleNamespace(show=mock.Mock(), close=mock.Mock())
        with fake_splash(splash), mock.patch("stellarhub.winmgr.work_area"), mock.patch("stellarhub.pagefree.reload") as reload:
            self.assertTrue(a.show_main())
            reload.assert_called_once()
            self.assertEqual(a._page, "loading")
            splash.show.assert_called_once()
            self.assertFalse(a._window.shown, "not before the new page has drawn")
            with mock.patch("stellarhub.api._warm_later"):
                a.ui_ready()
        self.assertTrue(a._window.shown)
        self.assertTrue(wait_for(lambda: a._window.ran and "SH.pageFree.back(" in a._window.ran[0]), a._window.ran)
        self.assertIn('"tab": "all"', a._window.ran[0])

    def test_refused_when_not_due_or_while_a_job_runs(self):
        a = self.api()
        a._visible = True
        self.assertFalse(self.free(a, {})[0], "on screen")
        a._visible = False
        with mock.patch("stellarhub.engine.jobs.running", return_value=["drivers.install"]):
            self.assertFalse(self.free(a, {})[0], "a job is running")
        a._tb_state = "indeterminate"
        self.assertFalse(self.free(a, {})[0], "the taskbar shows a task")
        a._tb_state = "none"
        r, timers = self.free(a, {})
        self.assertTrue(r)
        a._visible = True                       # opened in the 1.5 s before the control closes
        with mock.patch("stellarhub.pagefree.unload") as unload:
            timers[0].fn()
        unload.assert_not_called()
        self.assertEqual(a._page, "ready")

    def test_the_tray_panel_is_closed_after_the_same_time_hidden(self):
        a = self.api()
        pw = mock.Mock()
        a._panel, a._panel_shown, a._panel_hidden_at = pw, False, time.time() - 300
        self.assertFalse(a._panel_free(time.monotonic(), 10))
        a._panel_hidden_at = time.time() - 700
        self.assertFalse(a._panel_free(time.monotonic(), 0), "never")
        a._panel_shown = True
        self.assertFalse(a._panel_free(time.monotonic(), 10), "on screen")
        a._panel_shown = False
        self.assertTrue(a._panel_free(time.monotonic(), 10))
        pw.destroy.assert_called_once()


class PageSide(unittest.TestCase):
    """The page's half: SH.pageFree refuses while anything runs, and restores quietly."""
    def test_page_free_is_wired(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "stellarhub", "ui", "js", "admin-resume.js"), encoding="utf-8") as fh:
            js = fh.read()
        self.assertIn("SH.pageFree", js)
        self.assertIn("call('page_free'", js.replace('SH.call', 'call'))
        with open(os.path.join(root, "stellarhub", "ui", "js", "core.js"), encoding="utf-8") as fh:
            self.assertIn("trayFree: '0'", fh.read())


if __name__ == "__main__":
    unittest.main()
