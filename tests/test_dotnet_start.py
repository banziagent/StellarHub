""".NET at the start (3.1): the session-end hook and the Windows theme watch never lost to the prefetch thread's pythonnet
load (2 starts in 106 logged "session end hook: No module named 'Microsoft'"), and a sign-out, restart or shutdown is
never held up by the window, hook or no hook. The race runs in a child process (a fresh interpreter); the window part
uses a WinForms form of the test's own and sends it the message Windows sends (the PC's session is never touched)."""
import os
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

os.environ["STELLARHUB_NO_DIALOGS"] = "1"
os.environ["STELLARHUB_NO_SPLASH"] = "1"

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _has_pythonnet():
    try:
        import importlib.util
        return importlib.util.find_spec("clr") is not None and importlib.util.find_spec("pythonnet") is not None
    except Exception:
        return False


# A thread loads pythonnet the way the prefetch does; the main thread asks for .NET the moment the `clr` module it will
# get is the finished one (AddReference there) but pythonnet may still be adding its import hook: that is the window
# the log caught. With dotnet.load() the main thread waits for the hook instead.
RACE = r"""
import os, sys, threading, time
sys.path.insert(0, ROOT)
from stellarhub import dotnet
t = threading.Thread(target=lambda: __import__('clr'))
t.start()
while not hasattr(sys.modules.get('clr'), 'AddReference'):
    time.sleep(0)  # (a bare spin starved the loading thread of the GIL: 25 s)
try:
    WAY(sys)
    from Microsoft.Win32 import SystemEvents
    print('ok', flush=True)
except Exception as e:
    print('failed:', e, flush=True)
t.join()  # (leaving with the load still under way kept the child alive for many seconds)
os._exit(0)
"""


@unittest.skipUnless(sys.platform == "win32" and _has_pythonnet(), "needs pythonnet on Windows")
class DotnetRace(unittest.TestCase):
    def _run(self, way):
        code = "ROOT = %r\n" % ROOT + RACE.replace("WAY(sys)", way)
        return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60,
                              creationflags=0x08000000)

    def test_load_waits_for_a_load_under_way_on_another_thread(self):
        for _ in range(3):
            r = self._run("dotnet.load().AddReference('System')")
            self.assertEqual(r.stdout.strip(), "ok", r.stdout + r.stderr[-800:])

    def test_the_race_is_real_without_it(self):
        # what 3.0.0 did (import clr, AddReference, import): the same child fails at least once in a few runs. If a
        # future pythonnet closes the window itself this only stops proving anything; it never fails the suite.
        fails = sum("No module named 'Microsoft'" in self._run("import clr; clr.AddReference('System')").stdout
                    for _ in range(3))
        if not fails:
            self.skipTest("this pythonnet no longer shows the window")
        self.assertGreater(fails, 0)


class DotnetLoad(unittest.TestCase):
    def test_a_load_that_never_finishes_is_not_waited_for_forever(self):
        from stellarhub import dotnet
        fake_pn = type(sys)("pythonnet")
        fake_pn._LOADED = False
        with mock.patch.dict("sys.modules", {"clr": type(sys)("clr"), "pythonnet": fake_pn}):
            t0 = time.monotonic()
            with self.assertRaises(ImportError):
                dotnet.load(timeout=0.1)
            self.assertLess(time.monotonic() - t0, 2)
            fake_pn._LOADED = True
            self.assertIs(dotnet.load(timeout=0.1), sys.modules["clr"])

    def test_no_pythonnet_raises_import_error(self):
        from stellarhub import dotnet
        with mock.patch.dict("sys.modules", {"clr": None}):
            with self.assertRaises(ImportError):
                dotnet.load(timeout=0.1)


class SystemEventsHooks(unittest.TestCase):
    def test_a_failed_hook_is_tried_again_off_the_start_path(self):
        from stellarhub import startup
        calls = []
        done = threading.Event()

        def hook():
            calls.append(1)
            if len(calls) == 1:
                raise ModuleNotFoundError("No module named 'Microsoft'")
            done.set()
        clr = mock.MagicMock()
        with mock.patch("stellarhub.dotnet.load", return_value=clr):
            t0 = time.monotonic()
            self.assertFalse(startup._system_events("session end hook", hook, retry=(0.01, 0.01)))
            self.assertLess(time.monotonic() - t0, 0.5)  # the start never waits for the retry
            self.assertTrue(done.wait(3))
        self.assertEqual(len(calls), 2)
        clr.AddReference.assert_called_with("System")

    def test_a_working_hook_runs_once_and_never_raises(self):
        from stellarhub import startup
        hook = mock.MagicMock()
        with mock.patch("stellarhub.dotnet.load", return_value=mock.MagicMock()):
            self.assertTrue(startup._system_events("theme watch", hook, retry=(0.01,)))
        hook.assert_called_once()
        with mock.patch("stellarhub.dotnet.load", side_effect=ImportError("no pythonnet")):
            self.assertFalse(startup._system_events("theme watch", hook, retry=()))  # logged, never raised

    def test_both_hooks_go_through_the_wait(self):
        from stellarhub import startup
        api = mock.MagicMock()
        with mock.patch.object(startup, "_system_events") as se:
            startup.let_windows_shut_down(api)
            startup.watch_system_theme(api)
        self.assertEqual([c.args[0] for c in se.call_args_list], ["session end hook", "theme watch"])


@unittest.skipUnless(sys.platform == "win32" and _has_pythonnet(), "needs pythonnet on Windows")
class ShutdownNeverHeldUp(unittest.TestCase):
    """A form of the test's own with a handler that cancels every close, like pywebview's with _on_closing hiding to
    the tray. WM_QUERYENDSESSION sent to it (SendMessage to our own window: nothing else hears it) must answer TRUE."""
    WM_QUERYENDSESSION, WM_CLOSE = 0x0011, 0x0010

    def setUp(self):
        try:
            from stellarhub import dotnet
            dotnet.load().AddReference("System.Windows.Forms")
            import System.Windows.Forms as WF
            self.WF = WF
            self.form = WF.Form()
            self.form.ShowInTaskbar = False
            self.hwnd = int(str(self.form.Handle.ToInt64()))
        except Exception as e:
            self.skipTest(f"no WinForms here: {e}")
        self.addCleanup(self.form.Dispose)

        def cancel_all(sender, args):  # pywebview's on_closing with StellarHub's _on_closing: hide to the tray instead
            args.Cancel = True
        self.form.FormClosing += WF.FormClosingEventHandler(cancel_all)
        self._keep = cancel_all

    def _send(self, msg):
        import ctypes
        u = ctypes.windll.user32
        u.SendMessageW.restype = ctypes.c_ssize_t
        u.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
        return u.SendMessageW(self.hwnd, msg, 0, 0)

    def test_without_the_backstop_the_window_would_hold_windows_up(self):
        self.assertEqual(self._send(self.WM_QUERYENDSESSION), 0)

    def test_the_backstop_lets_the_session_end_and_marks_the_app_quitting(self):
        from stellarhub import startup
        api = mock.MagicMock()
        api._quitting = False
        win = mock.MagicMock()
        win.native = self.form
        with mock.patch.object(startup, "session_ending") as se:
            self.assertTrue(startup.allow_shutdown_close(api, win))
            self.assertEqual(self._send(self.WM_QUERYENDSESSION), 1)
            self.assertTrue(api._quitting)
            end = time.monotonic() + 2
            while not se.called and time.monotonic() < end:
                time.sleep(0.01)
            se.assert_called_once_with(api)
            self.assertEqual(self._send(self.WM_QUERYENDSESSION), 1)  # asked again: still yes, the session end once
            time.sleep(0.05)
            se.assert_called_once()
        self.assertFalse(self.form.IsDisposed)  # only asked: the window closes when the session really ends

    def test_an_ordinary_close_is_still_the_apps_to_decide(self):
        from stellarhub import startup
        api = mock.MagicMock()
        api._quitting = False
        win = mock.MagicMock()
        win.native = self.form
        startup.allow_shutdown_close(api, win)
        self._send(self.WM_CLOSE)
        self.assertFalse(self.form.IsDisposed)
        self.assertFalse(api._quitting)

    def test_no_form_is_logged_never_raised(self):
        from stellarhub import startup
        win = mock.MagicMock()
        win.native = None
        self.assertFalse(startup.allow_shutdown_close(mock.MagicMock(), win))


if __name__ == "__main__":
    unittest.main()
