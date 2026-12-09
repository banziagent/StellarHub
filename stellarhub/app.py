"""StellarHub: the entry point. main() only wires the pieces together:

  config      constants and locations            startup    everything before the window exists
  settings    settings.json                      instance   single-instance lock and handoff
  elevation   administrator mode and its task    autostart  "open with Windows"
  winmgr      window mechanics (DPI, corners...) api        what the interface can call (pywebview js_api)
  log         [phase] timeline and the log file  jssender   ordered evaluate_js per window
  platform    what differs on macOS and Linux (4.0.0): the window, the tray, the lock... (stellarhub/platform)

The names below are re-exported because tests, the engine (autopilot, hangar read SETTINGS) and run.py use them.

STELLARHUB_SMOKE=1 (tools/smoke_start.py): the start is checked from the inside. Once the page is ready, the script in
STELLARHUB_SMOKE_JS runs in it and hands its findings to Api.smoke_report; they go to STELLARHUB_SMOKE_OUT (JSON) with
the telemetry samples and the page's errors, and the app quits. STELLARHUB_SMOKE=nowindow does the same start without
a window (a session with no desktop): the engine calls of STELLARHUB_SMOKE_CALLS and a few telemetry samples."""
import ctypes
import json
import os
import sys
import threading
import time

from . import config, instance, platform, startup, winmgr
from .api import Api
from .api.engine_api import attach_telemetry
from .config import APP_ID, BG, DATA_DIR, FROZEN, ISOLATED, PORTABLE, SETTINGS, UI_DIR, WEB_DIR, base_dir, is_admin  # noqa: F401
from .i18n import tr
from .instance import ask_running_to_show as _ask_running_to_show, listen_single as _listen_single  # noqa: F401
from .jssender import Sender as _Sender  # noqa: F401
from .log import LogOnce as _LogOnce, fatal as _fatal, phase as _phase, rotate_log as _rotate_log  # noqa: F401
from .platform import caps
from .startup import refresh_ui_cache  # noqa: F401
from .winmgr import panel_geometry as _panel_geometry, style_titlebar  # noqa: F401

WINDOWS = platform.OS == "windows"
# the web view's helper processes that outlive the window a moment (they hold files of its profile)
_WEBVIEW_HELPERS = ("msedgewebview2.exe",) if WINDOWS else ("qtwebengineprocess", "webkitwebprocess", "webkitnetworkprocess")
SMOKE = os.environ.get("STELLARHUB_SMOKE") or ""


def _drop_test_profile(wait=3.0, retry_for=6.0):
    """An isolated test copy (STELLARHUB_ISOLATED=1) gets a WebView2 profile of its own in %TEMP%
    (stellarhub_isolated_<pid>, config.WEB_DIR); it is removed when that copy quits, once its WebView2 processes are
    gone, so test runs do not pile them up in the temp folder (hundreds were left, slowing every cleanup scan).
    WebView2's helpers are only found while its browser process lives (they are its children, not this process's),
    and on a busy PC some still held a file or two when the folder was removed: 6 runs in 14 left a skeleton of
    folders behind. The removal is retried (bounded) until the folder is gone; main() then ends the process with
    _leave() (see there). (macOS, Linux: the web view's own helpers, QtWebEngineProcess / WebKit's, the same way.)"""
    import shutil
    try:
        import psutil
        kids = [k for k in psutil.Process().children(recursive=True) if k.name().lower() in _WEBVIEW_HELPERS]
        psutil.wait_procs(kids, timeout=wait)
    except Exception:
        pass
    if os.path.basename(WEB_DIR).startswith("stellarhub_isolated_"):  # never anything but that folder
        end = time.monotonic() + retry_for
        while True:
            shutil.rmtree(WEB_DIR, ignore_errors=True)
            if not os.path.exists(WEB_DIR) or time.monotonic() > end:
                break
            time.sleep(0.2)


def _leave():
    """This copy has nothing more to do (the running copy was shown, the elevated copy or the installer took over).
    The prefetch thread may be halfway through loading .NET (pythonnet) by now, and any normal exit, os._exit too,
    shuts that runtime down: it then failed with an unhandled .NET exception ("GIL must always be released...", exit
    code 0xE0434352), a crash report for Windows Error Reporting at every second double click, and such a copy stayed
    in the background for up to 25 s. The process is ended at once instead, with nothing left to save. (macOS,
    Linux: no .NET; os._exit ends it just as directly.)"""
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:
        pass
    if WINDOWS:
        try:
            k32 = ctypes.windll.kernel32
            k32.GetCurrentProcess.restype = ctypes.c_void_p
            k32.TerminateProcess(ctypes.c_void_p(k32.GetCurrentProcess()), 0)
        except Exception:
            pass
    os._exit(0)


class _Off:
    """A Windows-only feature on a system without it (caps): attached, ticked and restored as on Windows, doing
    nothing."""

    def __getattr__(self, name):
        return lambda *a, **k: None


class _Ticker:
    """macOS, Linux: no Autopilot (caps), so nothing runs the 10-second checks of Health over time and the Weekly
    report (autopilot.on_tick on Windows): a thread of their own does, at the same pace."""
    TICK = 10.0

    def __init__(self):
        self._fns, self._thread = [], None

    def on_tick(self, fn):
        if callable(fn) and fn not in self._fns:
            self._fns.append(fn)
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, daemon=True, name="ticks")
            self._thread.start()

    def _run(self):
        failed = set()
        while True:
            time.sleep(self.TICK)
            for fn in list(self._fns):
                try:
                    fn()
                except Exception as e:  # noqa: BLE001  one failing check never stops the others
                    if fn not in failed:
                        failed.add(fn)
                        print("tick:", e, flush=True)


def _scheduler():
    """What runs the features' 10-second checks: the Autopilot's loop, or a ticker where there is no Autopilot."""
    if caps.has("autopilot"):
        from .engine import autopilot
        return autopilot
    return _Ticker()


def _profiles():
    if caps.has("profiles"):
        from .engine import profiles
        return profiles
    return _Off()


def main():
    if startup.run_command(sys.argv):
        return
    launch = startup.prepare()
    if startup.elevate_early(launch):
        _leave()  # the elevated copy (the administrator task) took over before this one drew anything
    startup.start_prefetch()  # imports and the tray icon load while the start screen comes up
    startup.show_splash(launch)
    if not startup.acquire(launch):
        _leave()
    if not startup.start_background_work(launch):
        _leave()  # the installer (or the new portable copy) takes over and opens StellarHub again, updated
    if not startup.webview2_present():
        startup.no_webview2()
        _leave()
    if SMOKE == "nowindow":
        _smoke_without_window()
        _leave()
    import webview
    _phase("webview imported")
    wnd = platform.get("window")  # how this system's pywebview is driven (edgechromium, cocoa, qt)

    api = Api()
    api._visible = not launch.hidden  # before anything can show the window (a second copy's "show" via listen_single)
    api._hidden_at = None if api._visible else time.monotonic()
    # opened with Windows, in the tray: the page loads when the user opens the window or once the PC is quiet (lazypage).
    # Decided now (nothing is queued for a page that is not coming); the hold itself is put in last before the window
    defer = startup.defer_page(launch)
    if defer:
        from . import lazypage
        api._page = "deferred"
    _phase("api built")
    title = tr("StellarHub (administrator)") if caps.has("admin") and is_admin() else "StellarHub"
    if caps.has("customChrome"):
        from .chrome import Chrome
        _phase("chrome imported")

    (win_w, win_h), win_min = winmgr.main_window_sizes()
    api._light = winmgr._light[0] = winmgr.mode_light()  # light mode (3.0.0): the windows open in it, nothing flashes
    window = webview.create_window(**wnd.create_kwargs(dict(
        title=title, url=startup.page_url(), js_api=api,
        width=win_w, height=win_h, min_size=win_min, frameless=True, easy_drag=False, shadow=True,
        background_color=config.bg(api._light, winmgr.theme()), text_select=False, hidden=launch.hidden,
        x=-32000 if launch.splash else None, y=-32000 if launch.splash else None,
    )))
    api._attach(window)
    if SMOKE:
        _smoke_arm(api, window)
    if launch.splash:
        api._reveal_pending = True
        t = threading.Timer(45, api._reveal)  # whatever happens, never leave only the start screen
        t.daemon = True
        t.start()

    def on_state(maxed):  # called from the window thread: never wait here
        api._js(f"window.SH && SH.emit('win', {{max: {'true' if maxed else 'false'}}})")

    if caps.has("customChrome"):
        api._chrome = Chrome(window, on_state)
        api._chrome.light = api._light
        # with the start screen up, the window is placed and maximized when it is revealed (Api._reveal)
        window.events.shown += lambda: (None if api._reveal_pending else api._chrome.setup(start_max=True),
                                        winmgr.grant_media(window) if api._page is None else None)
    window.events.shown += lambda: wnd.after_shown(window, api)
    if defer:  # the frame is made as before; its WebView2 starts later, and camera/microphone are granted then
        window.events.before_show += lazypage.restore
        lazypage.on_ready(lambda: winmgr.grant_media(window))
    window.events.closing += api._on_closing
    window.events.before_show += lambda: startup.allow_shutdown_close(api, window)  # a sign-out is never held up
    window.events.before_show += lambda: startup.skip_request_events(window)  # the page's files load without Python
    for ev in (window.events.minimized, window.events.restored, window.events.maximized):
        ev += api._win_state

    api._tray = platform.get("tray").Tray(api)

    def start_tray():  # the icon is drawn and registered off the start path (the window does not wait for it)
        try:
            if api._tray.start() is False:   # no tray on this desktop (GNOME without AppIndicator...)
                print("tray: none on this desktop: closing the window quits", flush=True)
                api._tray = None
        except Exception as e:  # without a tray the app still works; the X quits completely
            print("tray:", e)
            api._tray = None
    threading.Thread(target=start_tray, daemon=True, name="tray-start").start()

    _phase("tray started")
    instance.listen_single(api)

    # engine: long-task notifications and real telemetry
    from .engine import jobs
    jobs.set_emitter(lambda ev, data: api._js(f"window.SH && SH.emit({json.dumps(ev)}, {json.dumps(data)})",
                                              lossy=isinstance(data, dict) and data.get("kind") == "progress"))
    attach_telemetry(api, window, now=defer)

    # Autopilot: runs the routines while the app is open, also hidden in the tray (Windows: caps autopilot)
    if caps.has("autopilot"):
        try:
            from .engine import autopilot
            if not ISOLATED:  # a test copy must not run the user's routines or write their Autopilot state
                autopilot.attach((lambda title, text: api._tray.notify(text, title)) if api._tray else None)
        except Exception as e:
            print("autopilot:", e)

    # 3.0.0: Health over time, Profiles and the Weekly report. How they reach the windows and the tray (attach), their
    # checks on the Scheduled Tasks loop (not in an isolated test copy: its scheduler does not run), and a profile left
    # on by a crash or a quit undone before the window shows. (macOS, Linux: no Profiles, and a ticker of their own
    # instead of the Autopilot's loop: _scheduler, _profiles)
    try:
        from .engine import health, weekly
        autopilot, profiles = _scheduler(), _profiles()
        hooks = api._feature_hooks()
        for m in (health, profiles, weekly):
            m.attach(**hooks)
            if not ISOLATED:
                autopilot.on_tick(m.tick)
        profiles.restore_left_over()
    except Exception as e:
        print("features:", e)

    # 3.4.0: shutting down and restarting (issue #35, Discussion #39): the countdowns and "Shut down or restart at a
    # time" reach the windows and the tray; a shutdown handed to Windows when StellarHub last quit is taken back
    if caps.module_allowed("powerctl"):
        try:
            from .engine import powerctl
            powerctl.attach(**api._feature_hooks(), tray_refresh=lambda: api._tray and api._tray.refresh())
            powerctl.start()
        except Exception as e:
            print("powerctl:", e)

    # freeze detector: if the window or the page stops answering, every thread's stack goes to the log once
    if WINDOWS:
        winmgr.watch_ui(window, lambda: max([s.busy_for() for s in list(api._senders.values())] or [0]),
                        quiet_fn=lambda: not api._on_screen())
    window.events.loaded += lambda: _phase("page loaded")
    if defer:
        startup.page_later(api)
    if WINDOWS:
        from . import pagefree
        pagefree.watch(api)  # the page is let go after a while in the tray (Settings > Performance), loads again on opening
    _phase("engine attached")
    startup.refresh_ui_cache()
    # last before the window: it needs .NET (pythonnet), which the prefetch thread is still loading. Here the work above
    # (tray, engine, telemetry, UI cache) overlaps with that load instead of queueing after it (~0.2 s off the start)
    startup.let_windows_shut_down(api)
    startup.watch_system_theme(api)  # Match Windows (light mode): Windows switching light/dark reaches every window
    startup.set_browser_args()  # sounds may play without a click (the start sound)
    startup.widen_ui_server()   # 4.0.1: the page's ~25 files at once must not be refused on a slow start
    if defer and not lazypage.install():  # (it imports pywebview's WebView2 module: here, not on the tray's path)
        api._page = None   # the page loads now, as at any other start
    _phase("window created, starting webview")
    webview.start(debug=launch.debug, http_server=True, http_port=startup.ui_port(), **wnd.start_kwargs())
    if api._tray is not None:
        api._tray.stop()
    if getattr(api, "_handoff", False):  # no gap on screen: wait (bounded) until the new copy's start screen is up
        try:
            from . import splash
            end = time.monotonic() + 5
            while time.monotonic() < end and not splash.other_showing():
                time.sleep(0.05)
        except Exception:
            pass
    if ISOLATED:
        _drop_test_profile()
        # ended without the DLLs' exit routines: with os._exit (ExitProcess) WebView2's own made its EBWebView folder
        # again in the folder just removed, and 5 runs in 6 left an empty stellarhub_isolated_<pid>\EBWebView behind
        _leave()
    # The window is gone and settings are saved as they change. Background scans still running in thread pools
    # (winget, PowerShell...) would keep the process alive until they finish, so end it now.
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:
        pass
    os._exit(0)


# ---------------------------------------------------------------- STELLARHUB_SMOKE (tools/smoke_start.py)
def _smoke_timeout():
    """s: whatever happens, a smoke start ends and says so (STELLARHUB_SMOKE_TIMEOUT, else 150)."""
    try:
        return max(10.0, float(os.environ.get("STELLARHUB_SMOKE_TIMEOUT") or 150))
    except ValueError:
        return 150.0


def _smoke_write(report):
    out = os.environ.get("STELLARHUB_SMOKE_OUT")
    text = json.dumps(report, default=str)
    print("[smoke]", text[:4000], flush=True)
    if out:
        try:
            with open(out + ".tmp", "w", encoding="utf-8") as fh:
                fh.write(text)
            os.replace(out + ".tmp", out)
        except OSError as e:
            print("[smoke] cannot write", out, e, flush=True)


def _smoke_shot():
    """STELLARHUB_SMOKE_SHOT=<file.png>: a picture of the screen with the window on it, taken with the system's own
    tool (macOS: screencapture; Linux under X11: ImageMagick's import) just before a window smoke start quits.
    Nothing where that tool is missing or refuses (no screen recording permission, Wayland, Windows)."""
    path = os.environ.get("STELLARHUB_SMOKE_SHOT")
    if not path or WINDOWS:
        return False
    import shutil
    import subprocess
    cmd = (["screencapture", "-x", path] if platform.OS == "macos" else
           ["import", "-window", "root", path] if shutil.which("import") and os.environ.get("DISPLAY") else None)
    if not cmd or not shutil.which(cmd[0]):
        return False
    try:
        subprocess.run(cmd, timeout=20, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as e:
        print("[smoke] no picture:", e, flush=True)
    return os.path.isfile(path)


def _smoke_base(api):
    from . import VERSION
    return {"os": platform.OS, "version": VERSION, "frozen": FROZEN, "phaseAt": round(_since(), 2), "uiReadyAt": getattr(api, "_smoke_ready_at", None),
            "tray": getattr(api, "_tray", None) is not None,
            "caps": caps.current(), "errors": list(getattr(api, "_smoke_errors", [])),
            "tele": list(getattr(api, "_smoke_tele", []))}


def _since():
    from .log import since_start
    return since_start()


def _smoke_sample(d):
    """What the smoke check keeps of a telemetry sample: are cpu, ram and ramTotal numbers?"""
    return {k: d.get(k) for k in ("cpu", "ram", "ramTotal") if isinstance(d, dict)}


def _smoke_arm(api, window):
    """The window start under test: telemetry samples and the page's errors are kept; once the page is ready the
    script of STELLARHUB_SMOKE_JS runs in it (it ends with pywebview.api.smoke_report(findings)); the app quits after
    the report, or after STELLARHUB_SMOKE_TIMEOUT with what it has."""
    api._smoke_errors, api._smoke_tele, api._smoke_done = [], [], False
    push = api._tele_push

    def tele(d):
        if len(api._smoke_tele) < 20:
            api._smoke_tele.append(_smoke_sample(d))
        return push(d)
    api._tele_push = tele   # (read when the sampler is built, after this: engine_api.attach_telemetry)
    script = ""
    path = os.environ.get("STELLARHUB_SMOKE_JS")
    if path:
        try:
            with open(path, encoding="utf-8") as fh:
                script = fh.read()
        except OSError as e:
            api._smoke_errors.append(f"smoke script: {e}")

    def run():
        end = time.monotonic() + _smoke_timeout()
        while not api._page_at and time.monotonic() < end:
            time.sleep(0.2)
        if api._page_at:
            api._smoke_ready_at = round(_since(), 2)
            _phase("smoke: page ready")
            time.sleep(1.0)
            try:
                window.evaluate_js(script or "pywebview.api.smoke_report({})")
            except Exception as e:  # noqa: BLE001
                api._smoke_errors.append(f"evaluate_js: {e}")
        while not api._smoke_done and time.monotonic() < end:
            time.sleep(0.2)
        if not api._smoke_done:
            api.smoke_report({"timeout": True, "uiReady": bool(api._page_at)})
    threading.Thread(target=run, daemon=True, name="smoke").start()


def _smoke_without_window():
    """STELLARHUB_SMOKE=nowindow: the start without a window (a desktop-less session, where no web view can open):
    the engine calls the page would make (STELLARHUB_SMOKE_CALLS: [[module, function, [args]], ...]) through the same
    Api, and a few telemetry samples from the real sampler."""
    from .engine.telemetry import Sampler
    api = Api()
    api._smoke_tele = []
    calls = []
    try:
        calls = json.loads(os.environ.get("STELLARHUB_SMOKE_CALLS") or "[]")
    except ValueError:
        pass
    results = {}
    for c in calls:
        mod, fn, args = c[0], c[1], (c[2] if len(c) > 2 else [])
        t0 = time.monotonic()
        r = api.engine(mod, fn, args)
        results[f"{mod}.{fn}"] = {"ok": bool(r.get("ok")), "error": r.get("error"),
                                  "ms": round((time.monotonic() - t0) * 1000)}
    got = threading.Event()

    def push(d):
        api._smoke_tele.append(_smoke_sample(d))
        if len(api._smoke_tele) >= 3:
            got.set()
    s = Sampler(push)
    s.set_rate(1.0)
    s.start()
    s.set_active(True, gpu=False)
    got.wait(20)
    s.stop()
    report = _smoke_base(api)
    report.update({"mode": "nowindow", "calls": results, "lock": instance.mutex_name()})
    _smoke_write(report)
