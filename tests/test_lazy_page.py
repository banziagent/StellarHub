"""Opened with Windows in the tray, the main window's page loads later (round 5, light on modest PCs): when the user
opens the window, or once the PC is quiet. Fakes stand in for pywebview's window and WebView2 (it cannot start in a test); one test makes a real WebView2 control
(.NET only, no browser) to check the hold works on pywebview's real class."""
import os
import sys
import threading
import time
import types
import unittest
from unittest import mock

os.environ.setdefault("STELLARHUB_NO_DIALOGS", "1")
os.environ.setdefault("STELLARHUB_NO_SPLASH", "1")

from stellarhub import lazypage, startup  # noqa: E402
from stellarhub.api import Api  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class FakeBase:
    """pywebview's WebView2 class, as far as lazypage sees it."""
    started = []

    def EnsureCoreWebView2Async(self, *args):
        FakeBase.started.append(self)
        return "task"


class FakeEvent:
    def __init__(self):
        self.fns = []

    def __iadd__(self, fn):
        self.fns.append(fn)
        return self

    def fire(self, ok=True):
        for f in self.fns:
            f(None, types.SimpleNamespace(IsSuccess=ok))


class FakeForm:
    def __init__(self, wv):
        self.webview = wv

    def BeginInvoke(self, action):
        action()


def fake_ec():
    m = types.ModuleType("webview.platforms.edgechromium")
    m.WebView2 = FakeBase
    return m


class Hold(unittest.TestCase):
    def setUp(self):
        FakeBase.started = []
        self.ec = fake_ec()
        p = mock.patch.dict(sys.modules, {"webview.platforms.edgechromium": self.ec})
        p.start()
        self.addCleanup(p.stop)
        lazypage._state.update(base=None, module=None, held=None, released=False, ready=[])
        self.addCleanup(lazypage._state.update, base=None, module=None, held=None, released=False, ready=[])
        sysmod = types.ModuleType("System")
        sysmod.Action = lambda fn: fn
        p = mock.patch.dict(sys.modules, {"System": sysmod})
        p.start()
        self.addCleanup(p.stop)

    def make_main(self):
        """What pywebview's EdgeChrome does: WebView2(), ..., EnsureCoreWebView2Async(None)."""
        wv = self.ec.WebView2()
        wv.CoreWebView2InitializationCompleted = FakeEvent()
        self.assertIsNone(wv.EnsureCoreWebView2Async(None))
        return wv

    def test_the_main_window_waits_and_other_windows_do_not(self):
        self.assertTrue(lazypage.install())
        wv = self.make_main()
        self.assertEqual(FakeBase.started, [], "WebView2 started at sign-in")
        self.assertTrue(lazypage.held())
        lazypage.restore()                       # pywebview's before_show of the main window
        self.assertIs(self.ec.WebView2, FakeBase)
        other = self.ec.WebView2()               # the widget, the tray panel: as before
        self.assertEqual(other.EnsureCoreWebView2Async(None), "task")
        self.assertEqual(FakeBase.started, [other])
        self.assertIsInstance(wv, FakeBase)

    def test_load_starts_it_once_on_the_window_thread_and_tells_who_waits(self):
        lazypage.install()
        wv = self.make_main()
        lazypage.restore()
        ready = []
        lazypage.on_ready(lambda: ready.append(1))
        win = types.SimpleNamespace(native=FakeForm(wv))
        self.assertTrue(lazypage.load(win))
        self.assertEqual(FakeBase.started, [wv])
        self.assertFalse(lazypage.held())
        self.assertFalse(lazypage.load(win), "only once")
        self.assertEqual(FakeBase.started, [wv])
        wv.CoreWebView2InitializationCompleted.fire(ok=False)
        self.assertEqual(ready, [])
        wv.CoreWebView2InitializationCompleted.fire()
        self.assertEqual(ready, [1])
        # pywebview's own later calls (load_html) go through as usual
        self.assertEqual(wv.EnsureCoreWebView2Async(None), "task")

    def test_asked_for_before_the_window_exists_it_simply_loads_when_made(self):
        lazypage.install()
        self.assertFalse(lazypage.load(types.SimpleNamespace(native=None)))   # the user clicked very early
        wv = self.ec.WebView2()
        self.assertEqual(wv.EnsureCoreWebView2Async(None), "task")
        self.assertEqual(FakeBase.started, [wv])


@unittest.skipUnless(os.name == "nt", "WinForms")
class RealControl(unittest.TestCase):
    """pywebview's real WebView2 class: the subclass holds the call, and .NET still sees a WebView2 (winmgr.wv_visible
    reads its private controller field by reflection). No browser is started."""

    def test_held_on_the_real_class(self):
        try:
            import webview.platforms.edgechromium as ec
        except Exception as e:  # noqa: BLE001
            self.skipTest(f"no pywebview .NET backend: {e}")
        base = ec.WebView2
        lazypage._state.update(base=None, module=None, held=None, released=False, ready=[])
        self.addCleanup(lazypage._state.update, base=None, module=None, held=None, released=False, ready=[])
        self.addCleanup(setattr, ec, "WebView2", base)
        self.assertTrue(lazypage.install())
        wv = ec.WebView2()
        lazypage.restore()
        self.assertIs(ec.WebView2, base)
        self.assertIsNone(wv.EnsureCoreWebView2Async(None))
        self.assertIsNone(wv.CoreWebView2)
        self.assertEqual(wv.GetType().FullName, "Microsoft.Web.WebView2.WinForms.WebView2")
        from System.Reflection import BindingFlags
        self.assertIsNotNone(wv.GetType().GetField("_coreWebView2Controller", BindingFlags.NonPublic | BindingFlags.Instance))
        import System.Windows.Forms as WinForms
        form = WinForms.Form()
        form.Controls.Add(wv)
        self.assertEqual(form.Controls.Count, 1)
        form.Dispose()


class Win:
    """pywebview's window: evaluate_js recorded."""
    def __init__(self):
        self.ran = []
        self.native = None
        self.shown = False
        self.moved = None

    def evaluate_js(self, code):
        self.ran.append(code)

    def show(self):
        self.shown = True

    def restore(self):
        pass

    def move(self, x, y):
        self.moved = (x, y)


def wait_for(cond, t=3):
    end = time.monotonic() + t
    while not cond() and time.monotonic() < end:
        time.sleep(0.02)
    return cond()


def fake_splash(splash):
    """The start screen stood in for, in sys.modules and as the package's attribute: `from .. import splash` reads the
    attribute first once another test has imported the real module."""
    import contextlib
    import stellarhub
    stack = contextlib.ExitStack()
    stack.enter_context(mock.patch.dict(sys.modules, {"stellarhub.splash": splash}))
    stack.enter_context(mock.patch.object(stellarhub, "splash", splash, create=True))
    return stack


class PageLater(unittest.TestCase):
    def api(self, page="deferred"):
        a = Api()
        a._window = Win()
        a._visible = False
        a._page = page
        for p in (mock.patch.object(a, "_tele_refresh"), mock.patch("stellarhub.lazypage.load", return_value=True),
                  mock.patch.object(threading, "Timer")):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(lambda: [s.stop() for s in a._senders.values()])
        return a

    def test_nothing_is_sent_to_a_page_not_asked_for(self):
        a = self.api()
        a._js("SH.emit('profile', {})")
        a._emit_all("weekly", {})
        self.assertEqual(a._senders, {})
        self.assertEqual(a._early, [])

    def test_once_asked_for_it_gets_everything_after_its_start_in_order_but_no_live_samples(self):
        a = self.api()
        a._js("A")
        self.assertTrue(a._load_page())
        self.assertFalse(a._load_page(), "only once")
        a._js("B")
        a._js("sample", lossy=True)
        a._js("C")
        self.assertEqual(a._senders, {})
        with mock.patch("stellarhub.api._warm_later"):
            r = a.ui_ready()
        self.assertFalse(r, "loaded in the background: still hidden")
        self.assertTrue(wait_for(lambda: a._window.ran == ["B", "C"]), a._window.ran)
        a._js("D")
        self.assertTrue(wait_for(lambda: a._window.ran == ["B", "C", "D"]))
        self.assertEqual(a._page, "ready")

    def test_opening_the_window_shows_the_start_screen_and_reveals_when_the_page_is_ready(self):
        a = self.api()
        splash = types.SimpleNamespace(show=mock.Mock(), close=mock.Mock())
        with fake_splash(splash), mock.patch("stellarhub.winmgr.work_area"):
            self.assertTrue(a.show_main())
            self.assertTrue(a._visible)
            self.assertEqual(a._page, "loading")
            splash.show.assert_called_once()
            self.assertTrue(a._reveal_pending)
            self.assertFalse(a._window.shown, "not before the page has drawn")
            a.show_main()                     # a second click meanwhile changes nothing
            splash.show.assert_called_once()
            a._js("SH.go('settings')")        # the tray's Settings: kept for the booted page
            with mock.patch("stellarhub.api._warm_later"):
                r = a.ui_ready()
        self.assertEqual(r, "late", "on screen, but no start sound")
        self.assertTrue(a._window.shown)
        self.assertFalse(a._reveal_pending)
        self.assertTrue(wait_for(lambda: "SH.go('settings')" in a._window.ran))

    def test_a_page_that_never_says_it_is_ready_still_shows_the_window(self):
        a = self.api()
        splash = types.SimpleNamespace(show=mock.Mock(), close=mock.Mock())
        with fake_splash(splash), mock.patch("stellarhub.winmgr.work_area"):
            a.show_main()
            a._reveal()                        # the 45 s timer
            self.assertTrue(a._window.shown)
            self.assertEqual(a._page, "ready")
            splash.show.assert_called_once()   # and no start screen again
            a.show_main()
            splash.show.assert_called_once()

    def test_opened_while_it_loads_in_the_background(self):
        a = self.api()
        a._load_page()                         # the quiet moment came first
        splash = types.SimpleNamespace(show=mock.Mock(), close=mock.Mock())
        with fake_splash(splash), mock.patch("stellarhub.winmgr.work_area"):
            a.show_main()
            splash.show.assert_called_once()
            self.assertFalse(a._window.shown)
            with mock.patch("stellarhub.api._warm_later"):
                self.assertEqual(a.ui_ready(), "late")
            self.assertTrue(a._window.shown)

    def test_what_waits_for_a_page_that_never_comes_is_bounded(self):
        a = self.api()
        a._load_page()
        for i in range(700):
            a._js(f"x{i}")
        self.assertEqual(len(a._early), 600)
        self.assertEqual(a._early[-1], "x699")

    def test_a_normal_start_is_untouched(self):
        a = self.api(page=None)
        a._visible = True
        with mock.patch("stellarhub.api._warm_later"):
            self.assertIs(a.ui_ready(), True)
        a._js("X")
        self.assertTrue(wait_for(lambda: a._window.ran == ["X"]))
        self.assertFalse(a._load_page())


class DeferDecision(unittest.TestCase):
    def launch(self, *argv):
        return startup.Launch(["run.py", *argv])

    def test_only_a_start_in_the_tray_without_the_widget(self):
        self.assertFalse(startup.defer_page(self.launch(), {}))
        self.assertTrue(startup.defer_page(self.launch("--tray"), {}))
        self.assertFalse(startup.defer_page(self.launch("--tray"), {"widgetWasOpen": True}))

    def test_the_hold_is_put_in_last_before_the_window(self):
        """lazypage.install imports pywebview's WebView2 module (.NET): measured on the start path it put the tray icon
        4 s later, so it goes where the window needs that module anyway; the decision itself comes first (nothing is
        queued for a page that is not coming), and a hold that could not be put in loads the page as before."""
        src = open(os.path.join(ROOT, "stellarhub", "app.py"), encoding="utf-8").read()
        decided = src.index('api._page = "deferred"')
        tray = src.index('_phase("tray started")')
        install = src.index("if defer and not lazypage.install():")
        start = src.index("webview.start(")
        self.assertLess(decided, tray)
        self.assertLess(tray, install)
        self.assertLess(src.index("startup.set_browser_args()"), install)
        self.assertLess(install, start)
        self.assertIn("api._page = None   # the page loads now", src[install:start])
        self.assertIn("winmgr.grant_media(window) if api._page is None else None", src)


class BackgroundLoad(unittest.TestCase):
    def run_later(self, busy, full=0, **kw):
        a = types.SimpleNamespace(_page="deferred", loads=0)

        def load():
            a.loads += 1
            a._page = "loading"
        a._load_page = load
        seq = iter(busy)

        def cpu(prev):
            return next(seq, busy[-1]), object()
        with mock.patch.object(startup, "_cpu_busy", side_effect=cpu), \
                mock.patch("stellarhub.engine.autopilot.fullscreen_state", return_value=full):
            t = startup.page_later(a, first=0.0, every=0.02, quiet=35.0, **kw)
            t.join(3)
        return a, t

    def test_loads_once_the_processor_is_quiet(self):
        a, t = self.run_later([None, 90.0, 80.0, 20.0], last=60)
        self.assertEqual(a.loads, 1)
        self.assertFalse(t.is_alive())

    def test_at_the_latest_it_no_longer_waits_for_quiet(self):
        a, t = self.run_later([95.0], last=0.15)
        self.assertEqual(a.loads, 1)

    def test_never_while_something_is_full_screen(self):
        a = types.SimpleNamespace(_page="deferred", _load_page=mock.Mock())
        with mock.patch.object(startup, "_cpu_busy", return_value=(5.0, None)), \
                mock.patch("stellarhub.engine.autopilot.fullscreen_state", return_value=3):
            t = startup.page_later(a, first=0.0, every=0.02, last=0.0)
            time.sleep(0.3)
            a._page = "loading"          # (the user opened it: the thread ends)
            t.join(2)
        a._load_page.assert_not_called()
        self.assertFalse(t.is_alive())

    def test_the_processor_measure(self):
        b, prev = startup._cpu_busy(None)
        self.assertIsNone(b)
        sum(i * i for i in range(200000))
        b, _ = startup._cpu_busy(prev)
        self.assertTrue(b is None or 0 <= b <= 100)


class Telemetry(unittest.TestCase):
    def test_started_at_once_for_a_page_that_loads_later_and_never_twice(self):
        from stellarhub.api import engine_api
        sampler = mock.Mock()
        api = types.SimpleNamespace(_sampler=None, _tele_refresh=mock.Mock(), _pending_rate=None, _tele_push=None,
                                    settings_get=lambda: {"teleRate": 1000})
        win = types.SimpleNamespace(events=types.SimpleNamespace(loaded=FakeEvent()))
        with mock.patch("stellarhub.engine.telemetry.Sampler", return_value=sampler), mock.patch.object(engine_api, "watch_devices"):
            engine_api.attach_telemetry(api, win, now=True)
            self.assertTrue(wait_for(lambda: sampler.start.called))
            win.events.loaded.fns[0]()       # the page loads later: WebView2 is told it is hidden, no second start
            self.assertTrue(wait_for(lambda: api._tele_refresh.call_count >= 2))
        self.assertEqual(sampler.start.call_count, 1)


if __name__ == "__main__":
    unittest.main()
