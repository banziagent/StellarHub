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
        self._page = None
        self._early = []            # what the main window was sent while its page was on its way: sent at ui_ready

    def _attach(self, window):
        self._window = window

    def _load_page(self):
        """A start in the tray: the main window's page starts loading now (lazypage.load). True when it was held."""
        with self._lock:
            if self._page != "deferred":
                return False
            self._page = "loading"
        phase("page asked for")
        from .. import lazypage
        lazypage.load(self._window)
        return True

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
        # appsLight: Windows' apps theme for Match Windows (light mode, 3.0.0); None when it can't be read
        return {"version": VERSION, "codename": CODENAME, "admin": config.is_admin(), "portable": config.PORTABLE,
                "adminTask": elevation.uses_admin_task(), "appsLight": winmgr.apps_light()}

    _reveal_pending = False

    def _reveal(self):
        """The start screen gives way to the window: the window comes up already painted and the card fades out on top
        of it (a crossfade). The page is NOT faded in from transparent here: that left a fraction of a second of empty
        dark window between the card and the interface, seen as a blink."""
        if not self._reveal_pending:
            return
        self._reveal_pending = False
        self._page_ready()  # (a page that loaded later and never said it was ready: the window shows anyway, at 45 s)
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
            if w is self._window and self._page in ("deferred", "loading"):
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

    def log_js_error(self, msg):
        """UI errors go to the log (stellarhub.log), to help diagnose problems."""
        print("[ui]", str(msg)[:2000], flush=True)
        return True

