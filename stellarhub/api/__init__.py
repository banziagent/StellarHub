"""The API the interface sees: everything public in Api can be called from JS as window.pywebview.api.<name>.

The methods live in one mixin per area (settings, main window, widget, tray panel, engine and telemetry); this class
holds the state they share (the windows, the tray, the sampler) and the way to talk to the UI without waiting."""
import json
import threading
import time

from .. import CODENAME, VERSION, config, winmgr
from ..jssender import Sender
from ..log import phase
from .engine_api import EngineApi
from .main_window import MainWindowApi
from .settings_api import SettingsApi
from .tray_panel import TrayPanelApi
from .widget import WidgetApi

UPDATES_WARM_AFTER = 60  # seconds after the window shows
_updates_warm = []


def _warm_updates():
    from .. import platform
    if platform.POSIX:      # Windows Update / Defender's state (secstatus): Windows only, as the Privacy module
        return
    try:
        from ..engine import secstatus
        secstatus.warm_updates()
    except Exception:
        pass


def _warm_later():
    """Once per run: Privacy > Protection's Windows update list, refreshed a minute after the start if Windows changed
    it (engine/secstatus.warm_updates), never at start-up cost (not even its import)."""
    if _updates_warm:
        return
    t = threading.Timer(UPDATES_WARM_AFTER, _warm_updates)
    t.daemon = True
    _updates_warm.append(t)
    t.start()


class Api(SettingsApi, MainWindowApi, WidgetApi, TrayPanelApi, EngineApi):
    """Everything public in this class can be called from JS as window.pywebview.api.<name>."""

    def __init__(self):
        self._window = None
        self._chrome = None
        self._widget = None
        self._tray = None
        self._panel = None          # the tray panel (left click on the tray icon), created on first use
        self._panel_ready = False
        self._panel_shown = False
        self._panel_hidden_at = 0.0
        self._sampler = None
        self._visible = True
        self._minimized = False
        self._quitting = False
        self._told_tray = False
        self._lock = threading.Lock()
        self._senders = {}          # window -> Sender
        self._widget_pos_timer = None
        self._light = False         # light mode (3.0.0): what the interface resolved last (set_color_mode)
        # A start in the tray that loads the page later (lazypage.py, round 5): "deferred" (not asked for yet),
        # "loading" (on its way) or "ready" (ui_ready came). None: the page loads at the start, as always.
        # "unloaded": let go after a while in the tray (pagefree.py, 3.4); it loads again like a deferred one.
        self._page = None
        self._early = []            # what the main window was sent while its page was on its way: sent at ui_ready
        self._hidden_at = None      # time.monotonic() when the main window went to the tray (None: not hidden)
        self._page_at = 0.0         # when the page last said it was ready (ui_ready)
        self._free_asked = -1e9     # when the page was last asked whether it can be let go (pagefree.step)
        self._freed_at = None       # when it was let go
        self._free_back = None      # where the user was (SH.resume's ticket), for the page that loads again
        self._tb_state = "none"     # the page's activities on the taskbar button (taskbar_progress)

    def _attach(self, window):
        self._window = window

    def _load_page(self):
        """A start in the tray: the main window's page starts loading now (lazypage.load). A page let go in the tray
        (pagefree.py): a new WebView2 control is made and the page comes back to where the user was. True when the page
        was not there and is now on its way."""
        with self._lock:
            was = self._page
            if was not in ("deferred", "unloaded"):
                return False
            self._page = "loading"
            if was == "unloaded" and self._free_back:
                # the first thing the new page is told (at its ui_ready, before anything queued after this)
                self._early.insert(0, f"window.SH && SH.pageFree && SH.pageFree.back({json.dumps(self._free_back)})")
        phase("page asked for")
        if was == "deferred":
            from .. import lazypage
            lazypage.load(self._window)
            return True
        from .. import pagefree, startup
        light = self._light
        pagefree.reload(self._window, after=(startup.skip_request_events, winmgr.grant_media,
                                             lambda w: winmgr.apply_color_mode(w, light, edge=False)))
        return True

    # ---------- the page let go while in the tray (pagefree.py, 3.4) ----------
    def _taskbar_busy(self):
        """An activity the page follows is on the taskbar button (progress or busy)."""
        return self._tb_state in ("normal", "indeterminate")

    def _free_ask(self):
        """The window has been in the tray long enough: the page is asked whether it can be let go (SH.pageFree.ask
        answers through page_free, or not at all when something is going on)."""
        self._js("window.SH && SH.pageFree && SH.pageFree.ask()")

    def _can_free(self, now=None):
        from .. import pagefree
        now = time.monotonic() if now is None else now
        try:
            from ..engine import jobs
            busy = bool(jobs.running())
        except Exception:
            busy = True
        mins = pagefree.minutes(self.settings_get())
        hidden = None if self._visible else self._hidden_at
        return (self._page in (None, "ready") and not self._reveal_pending and not self._quitting and self._tray is not None
                and pagefree.due(now, hidden, self._page_at, mins, busy=busy or self._taskbar_busy()))

    def page_free(self, ticket=None):
        """The page says it can be let go (SH.pageFree.ask), with where the user is. Checked again here, then the
        main window's WebView2 control is closed a moment later (after this answer has gone back to the page)."""
        if not self._can_free():
            return False
        tk = ticket if isinstance(ticket, dict) and len(json.dumps(ticket)) < 20000 else None

        def go():
            from .. import pagefree
            with self._lock:
                if not self._can_free():
                    return
                self._page = "unloaded"
                self._freed_at = time.monotonic()
                self._free_back = tk
                self._early = []
            self._told_shown = None          # the next page is told whether the window is on screen
            with self._lock:                 # what was queued for the old page goes with it (a new sender is made)
                sd = self._senders.pop(self._window, None)
            if sd is not None:
                sd.stop()
            phase("page let go in the tray")
            pagefree.unload(self._window)
        t = threading.Timer(1.5, go)
        t.daemon = True
        t.start()
        return True

    def _panel_free(self, now, mins):
        """The tray panel, hidden for `mins` minutes, is closed (made again at the next click): while it lives,
        WebView2's processes stay for it."""
        pw = self._panel
        if pw is None or self._panel_shown or not mins or not self._panel_hidden_at:
            return False
        if time.time() - self._panel_hidden_at < mins * 60:
            return False
        try:
            pw.destroy()
            return True
        except Exception as e:
            print("tray panel:", e)
            return False

    def _begin_reveal(self):
        """The user opened a window whose page is not there yet: the start screen comes up and the window shows once
        the page has drawn its first frame (ui_ready -> _reveal), as at a normal start; at worst 45 s later."""
        self._reveal_pending = True
        try:
            from .. import splash
            splash.show()
        except Exception as e:
            print("splash:", e)
        t = threading.Timer(45, self._reveal)
        t.daemon = True
        t.start()

    def _page_ready(self):
        """ui_ready of a page that loaded later: what was sent to it meanwhile goes now, in order, to a page that has
        booted (a command sent before its scripts ran, like the tray's Settings, would have been lost)."""
        with self._lock:
            if self._page is None or self._page == "ready":
                return False
            self._page = "ready"
            early, self._early = self._early, []
        for code in early:
            self._js(code)
        if self._freed_at is not None:
            # a page made again after it was let go: WebView2's visibility and memory target (wv_visible) are set
            # for the new control, and the page is told whether the window is on screen
            threading.Thread(target=self._tele_refresh, daemon=True, name="tele-refresh").start()
        return True

    def _on_screen(self):
        """Whether any StellarHub window can be seen: the main window (shown, not minimized), the tray panel or the
        widget. While none can, background checks of the windows themselves (the freeze detector) slow down."""
        return bool((self._visible and not self._minimized) or self._panel_shown or self._widget is not None)

    # ---------- information ----------
    def info(self):
        # adminTask: "Always open as administrator" opens without the Windows prompt (an all-users install's task);
        # False: Windows asks at each start (per-user, portable or source copies: elevation.uses_admin_task)
        from .. import elevation
        from ..platform import OS, caps
        # appsLight: Windows' apps theme for Match Windows (light mode, 3.0.0); None when it can't be read
        # platform, caps (4.0.0): the system and what exists on it (stellarhub/platform/caps.py; all True on Windows)
        return {"version": VERSION, "codename": CODENAME, "admin": config.is_admin(), "portable": config.PORTABLE,
                "adminTask": elevation.uses_admin_task(), "appsLight": winmgr.system_light(),
                "platform": OS, "caps": caps.current()}

    _reveal_pending = False

    def _reveal(self):
        """The start screen gives way to the window: the window comes up already painted and the card fades out on top
        of it (a crossfade). The page is NOT faded in from transparent here: that left a fraction of a second of empty
        dark window between the card and the interface, seen as a blink."""
        if not self._reveal_pending:
            return
        self._reveal_pending = False
        self._page_ready()  # (a page that loaded later and never said it was ready: the window shows anyway, at 45 s)
        if self._freed_at is None:  # (a page let go in the tray: the window is where the user left it)
            try:  # from off screen to the primary monitor, where show_main maximizes it
                wa = winmgr.work_area()
                self._window.move(wa.left + 60, wa.top + 40)
            except Exception as e:
                print("reveal:", e)
        self.show_main()
        try:
            from .. import splash
            threading.Timer(.22, splash.close).start()  # the maximized window gets a frame or two to repaint first
        except Exception:
            pass

    def phase(self, name):
        """The UI reports its own steps (boot data loaded...) into the start timeline in the log."""
        phase("ui: " + str(name)[:40])
        return True

    def ui_ready(self):
        """The interface finished its first frame: logs how long the start took, from the process launch. Answers
        whether the window is on screen now (False when it started hidden in the tray): the UI plays the start sound."""
        phase("ui_ready")
        self._page_at = time.monotonic()
        late = self._page_ready()
        self._reveal()
        phase("revealed")
        shown = bool(self._visible)
        _warm_later()
        try:
            import psutil
            secs = time.time() - psutil.Process().create_time()
            print(f"[startup] interface ready in {secs:.2f} s ({'installed' if config.FROZEN else 'source'}, "
                  f"{'administrator' if config.is_admin() else 'normal'})", flush=True)
        except Exception:
            pass
        # a page that loaded later because the user opened the window: on screen, but not the start of the app ("late":
        # no start sound, as when a start in the tray was opened later)
        return "late" if late and shown else shown

    def _js(self, code, target=None, lossy=False):
        """Notifies the UI WITHOUT waiting, and in order (one sender thread per window)."""
        w = target or self._window
        if w is None:
            return
        with self._lock:
            if w is self._window and self._page in ("deferred", "loading", "unloaded"):
                # a start in the tray whose page is not there yet: nothing to tell it before it is asked for (it reads
                # everything when it starts); once asked for, kept for its ui_ready (live samples are not)
                if self._page == "loading" and not lossy:
                    if len(self._early) >= Sender.LIMIT:  # (a page that never comes: bounded, like a sender's queue)
                        del self._early[0]
                    self._early.append(code)
                return
            sd = self._senders.get(w)
            if sd is None:
                sd = self._senders[w] = Sender(w)
        sd.put(code, lossy)

    def _emit_all(self, event, data=None):
        """SH.emit(event, data) in every window that is open (main window, widget, tray panel), without waiting: what
        the engine tells the whole interface (3.0.0: 'profile', 'weekly')."""
        code = f"window.SH && SH.emit && SH.emit({json.dumps(str(event))}, {json.dumps(data)})"
        for w in (self._window, self._widget, self._panel):
            if w is not None:
                self._js(code, w)

    def _feature_hooks(self):
        """How Health over time, Profiles and the Weekly report (engine/health.py, profiles.py, weekly.py) reach the user:
        their attach(**hooks). emit(event, data) to every window; notify(text, title, on_click) a Windows notification
        from the tray icon (on_click: what a click on it does); is_shown() whether the main window is on screen;
        open_sheet(kind) shows the window and asks the page for that sheet (SH.emit('opensheet', {kind}))."""
        def notify(text, title="StellarHub", on_click=None):
            if self._tray is not None:
                self._tray.notify(text, title, on_click=on_click)

        def open_sheet(kind):
            try:
                self.show_main()
            except Exception as e:
                print("open_sheet:", e)
            self._js(f"window.SH && SH.emit && SH.emit('opensheet', {json.dumps({'kind': str(kind)})})")

        return {"emit": self._emit_all, "notify": notify, "is_shown": lambda: bool(self._visible and not self._minimized),
                "open_sheet": open_sheet}

    def _sender_drop(self, w):
        with self._lock:
            sd = self._senders.pop(w, None)
        if sd is not None:
            sd.stop()
        tr = self.__dict__.get("_tele_runners", {}).pop(w, None)  # the closed window's telemetry runner and thread
        if tr is not None:
            tr.stop()

    _smoke_done = True   # (only a STELLARHUB_SMOKE start arms it: app._smoke_arm)

    def smoke_report(self, findings=None):
        """STELLARHUB_SMOKE (tools/smoke_start.py): the page's findings. Written with the app's own (telemetry
        samples, the page's errors; app._smoke_base) once a few samples came (10 s at most), then the app quits. In any
        other start it does nothing."""
        if self._smoke_done:
            return False
        self._smoke_done = True

        def finish():
            from .. import app
            end = time.monotonic() + 10
            while len(getattr(self, "_smoke_tele", [])) < 3 and time.monotonic() < end:
                time.sleep(0.25)
            report = app._smoke_base(self)
            page = dict(findings) if isinstance(findings, dict) else {}
            if page.pop("timeout", False):   # (app._smoke_arm: the page never answered in time)
                report.update({"timeout": True, "uiReady": bool(page.pop("uiReady", False))})
            report.update({"mode": "window", "page": page, "shot": app._smoke_shot()})
            app._smoke_write(report)
            self.quit(True)
        threading.Thread(target=finish, daemon=True, name="smoke-report").start()
        return True

    def log_js_error(self, msg):
        """UI errors go to the log (stellarhub.log), to help diagnose problems."""
        print("[ui]", str(msg)[:2000], flush=True)
        errs = getattr(self, "_smoke_errors", None)   # (a STELLARHUB_SMOKE start reports them)
        if errs is not None and len(errs) < 50:
            errs.append(str(msg)[:500])
        return True

