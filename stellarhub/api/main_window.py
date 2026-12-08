"""The main window: custom frame, zoom, close/hide in the tray, quit, show, administrator relaunch, and how long work
the user started is followed from outside the page (taskbar button progress, tray notification when it ends)."""
import json
import re
import sys
import threading
import time

from .. import config, elevation, paths, platform, settings, winmgr
from ..i18n import tr


class MainWindowApi:
    # ---------- color mode (WP1) ----------
    def set_color_mode(self, light):
        """Light mode (3.0.0): SH.applyMode() tells the engine the mode it resolved, so every window's frame follows:
        Windows' dark-mode attribute, the edge (chrome.py for the main window) and the color behind the page. Also called
        by startup.watch_system_theme after Windows switches (pywebview's own handler flips the attribute back)."""
        light = bool(light)
        self._light = light
        winmgr._light[0] = light
        for w in (self._window, self._widget, self._panel):
            if w is not None:
                winmgr.apply_color_mode(w, light, edge=w is not self._window)
        if self._chrome is not None:
            try:
                self._chrome.set_light(light)
            except Exception as e:
                print("color mode:", e)
        return True

    # ---------- custom window frame ----------
    def win_drag(self):
        self._chrome and self._chrome.drag()

    def win_resize(self, edge):
        self._chrome and self._chrome.resize(edge)

    def win_toggle_max(self):
        return self._chrome.toggle_max() if self._chrome else False

    def win_min(self):
        self._chrome and self._chrome.minimize()

    def win_close(self):
        self.close_main()

    def win_state(self):
        return {"max": bool(self._chrome and self._chrome.max), "frameless": self._chrome is not None}

    # ---------- window ----------
    def set_zoom(self, factor):
        """Real WebView2 zoom (the same as Ctrl + wheel), not CSS scaling. False where the web view has no zoom of its
        own (macOS, Linux: platform window.zoom): the interface then scales itself with CSS."""
        try:
            factor = max(0.75, min(2.0, float(factor)))
            return bool(platform.get("window").zoom(self._window, factor))
        except Exception:
            return False

    _tip_at = -1e9

    def touch_keyboard(self):
        """A text field opened with the controller: Windows' touch keyboard comes up (winmgr.show_touch_keyboard). The
        request toggles it, so a second one within a few seconds (the keyboard is most likely still up) is skipped."""
        now = time.monotonic()
        if now - self._tip_at < 4:
            return False
        self._tip_at = now
        return winmgr.show_touch_keyboard()

    def relaunch_admin(self, ticket=None, always=False):
        """Opens an elevated copy and closes this one. If the user says no in UAC, nothing changes. ticket: where the
        user was and what they asked for (stellarhub/resume.py); the elevated copy gets its hash on its command line.
        Answers True (Windows said yes: this copy quits), False (Windows said no), "busy" (a task the user started
        still runs here: quitting now would cut it off, so nothing is asked) or "isolated" (an isolated test copy,
        STELLARHUB_ISOLATED=1: it never asks Windows and never reopens, so a test can't raise a real UAC prompt or
        start a second, elevated StellarHub next to the user's)."""
        if config.ISOLATED:
            print("[start] relaunch as administrator: not in an isolated test copy", flush=True)
            return "isolated"
        if config.is_admin():
            return True
        try:
            from ..engine import jobs
            if jobs.running():
                return "busy"
        except Exception:
            pass
        from .. import resume
        extra = ()
        if always and elevation.uses_admin_task():
            # "Always open as administrator" was just turned on here: the elevated copy makes the task for it (a start
            # never makes a missing task on its own: elevation.sync_admin_task). On the UAC request's command line,
            # which a program running as the user can't change
            extra += (elevation.WANT_TASK_ARG,)
        if ticket is not None:
            token = resume.save(ticket)
            if token:
                extra += ("--resume", token)
        # The start screen goes up first, marked for the elevated copy to take over (splash.hand_over): that copy then
        # shows this very card instead of a second one on top of it. The elevated copy waits for this one to exit (it
        # frees the single-instance lock and the WebView2 data).
        sp = None
        try:
            from .. import splash
            splash.show()
            splash.status(tr("Opening as administrator…"))
            splash.hand_over()
            sp = splash
        except Exception:
            pass
        r = elevation.relaunch_elevated(extra)
        if r:
            self._handoff = True  # main() keeps the start screen up until the new copy has taken it over
            threading.Timer(0.05, lambda: self.quit(True)).start()
            return True
        print("[start] relaunch as administrator: Windows did not give permission", flush=True)
        if extra:
            resume.discard()
        if sp is not None:
            sp.hand_over(False)
            sp.close()
        return False

    def resume_take(self):
        """The elevated copy's interface, once at boot: the ticket the normal copy left for it (stellarhub/resume.py),
        or None. Only for the copy started with --resume <hash>, and only when it really is elevated."""
        import sys
        from .. import resume
        token = resume.token_from_argv(sys.argv)
        if not token or not config.is_admin():
            return None
        try:
            return resume.take(token)
        except Exception as e:
            print("resume ticket:", e, flush=True)
            return None

    def close_main(self):
        """The X: with "close to the tray" on it only hides the window; otherwise it quits the app."""
        if self._tray is not None and self.settings_get().get("trayOnClose", True):
            self._window.hide()
            self._visible = False
            self._hidden_at = time.monotonic()
            self._tele_refresh()
            if not self._told_tray:
                self._told_tray = True
                self._tray.notify(tr("StellarHub is still running in the tray. Open it from here, or right-click > Quit to exit."))
            return "hidden"
        self.quit()
        return "quit"

    _ask_lock = threading.Lock()   # one "still running, quit anyway?" box at a time
    _quit_lock = threading.Lock()
    _quit_started = False
    _quit_ok = False
    _declined_at = -1e9

    def _confirm_quit(self):
        """The user asked to quit while engine jobs run (a driver or winget install, a backup, a restore point):
        say so and let them back out. True = go ahead (the jobs are cancelled and given a moment to stop).
        Only one box at a time: more close requests while it is up (the X again, the taskbar, the tray) wait for its
        answer instead of queueing a box each, which made "Yes" seem not to work (the next box came up)."""
        with self._ask_lock:
            if self._quitting or self._quit_started or self._quit_ok:
                return True  # an earlier box already said yes
            if time.monotonic() - self._declined_at < 1.0:
                return False  # it said no a moment ago: requests made while it was up get the same answer
            if not self._confirm_quit_ask():
                self._declined_at = time.monotonic()
                return False
            # remembered here, under the lock: the request that waited behind this box can get the lock before the
            # one that asked has started quitting, and a job still stopping (a winget install takes longer than the
            # 1.5 s given) put the same box up a second time
            self._quit_ok = True
            return True

    def _confirm_quit_ask(self):
        try:
            from ..engine import jobs
            busy = jobs.running()
        except Exception:
            return True
        if not busy:
            return True
        name = str(busy[0].get("text") or busy[0].get("name") or "")[:60]
        more = len(busy) - 1
        msg = tr("{x} is still running. Quit anyway?", x=name + (f" (+{more})" if more > 0 else ""))
        try:
            if not paths.dialogs_allowed():
                raise RuntimeError("no dialogs")  # a test copy: answer yes
            # a native box: it works the same from the window, the tray menu and the tray panel (Windows: Yes/No with
            # the question icon, topmost: platform shell.confirm)
            if not self._ask_yes_no(msg):
                return False
        except Exception:
            pass
        for j in busy:
            jobs.cancel(j.get("id"))
        end = time.monotonic() + 1.5
        while jobs.running() and time.monotonic() < end:
            time.sleep(0.1)
        return True

    def _ask_yes_no(self, msg):
        """A Yes/No question in a native box. Windows: the system's message box (shell.confirm). macOS, Linux: the
        window's own confirmation dialog (always there with the window; shell.confirm needs osascript / zenity /
        kdialog), the system's box when there is no window."""
        from .. import startup
        win = getattr(self, "_window", None)
        if startup.windows_desktop() or win is None:
            return platform.get("shell").confirm("StellarHub", msg)
        return bool(win.create_confirmation_dialog("StellarHub", msg))

    def quit(self, force=False):
        """force: the update, the installer or the administrator relaunch asked for it: never ask."""
        if not force and not self._quitting and not self._confirm_quit():
            return False
        with self._quit_lock:  # several requests (X, taskbar, tray) end the app once
            if self._quit_started:
                return True
            self._quit_started = True
        self._quitting = True
        try:  # a profile that is on (Gaming, Quiet) puts everything back first (3.0.0)
            from ..engine import profiles
            profiles.restore()
        except Exception as e:
            print("[quit] profile:", e)
        try:  # a shutdown or restart still pending is handed to Windows, so quitting doesn't lose it (Discussion #39)
            pc = sys.modules.get("stellarhub.engine.powerctl")
            if pc is not None:
                pc.quit_hand_over()
        except Exception as e:
            print("[quit] power:", e)
        try:
            hm = sys.modules.get("stellarhub.engine.health")   # the history keeps today's minutes (os._exit runs no atexit)
            if hm is not None:
                hm.quit_flush()
        except Exception as e:
            print("[quit] health:", e)
        if self._sampler:
            self._sampler.stop()
        try:
            from ..engine import autopilot
            autopilot.stop()
        except Exception:
            pass
        self.widget_close()
        pw = self._panel  # the tray panel is a window of its own: if it stays, the app does not end
        if pw is not None:
            try:
                pw.destroy()
            except Exception:
                pass
        if self._tray is not None:
            self._tray.stop()
        delay = 0.05
        if self._visible:
            # the user quit with the window on screen: its exit sound plays while it fades (not for an update or the
            # administrator relaunch, which reopen it)
            sound = not force and settings.plays_exit_sound(self.settings_get())
            self._js(f"window.SH && SH.leave && SH.leave({'true' if sound else 'false'})")
            delay = settings.EXIT_SOUND_WAIT if sound else 0.3
        threading.Timer(delay, lambda: self._window.destroy()).start()
        return True

    def _on_closing(self):
        """Alt+F4 or closing from the taskbar: same as the X. It runs on the window thread, so it decides
        and cancels right away; hiding or quitting happens afterwards, off this thread."""
        if self._quitting:
            return True
        if self._tray is not None and self.settings_get().get("trayOnClose", True):
            threading.Timer(0.01, self.close_main).start()
            return False
        threading.Timer(0.01, self.quit).start()
        return False

    def show_main(self):
        self._hidden_at = None
        if self._page in ("deferred", "loading", "unloaded"):   # a page not there yet (lazypage.py) or let go (pagefree.py)
            self._visible = True
            self._tele_refresh()
            if not self._reveal_pending:
                self._begin_reveal()
            self._load_page()
            if self._page == "ready":  # (its ui_ready came in the meantime)
                self._reveal()
            return True
        self._visible = True
        self._tele_refresh()
        tb = getattr(self, "_taskbar", None)
        if tb is not None:  # the taskbar button was made again: it gets its progress back
            t = threading.Timer(0.6, tb.reapply)
            t.daemon = True
            t.start()
        try:
            self._window.show()
            self._window.restore()
            if self._chrome and not getattr(self._chrome, "_done", False):
                self._chrome.setup(start_max=True)
                winmgr.grant_media(self._window)
            elif self._chrome and self._chrome.max:
                self._chrome._ui(self._chrome._maximize)
            from System import Action
            form = self._window.native
            form.BeginInvoke(Action(lambda: (form.Activate(), form.BringToFront())))
        except Exception:
            pass
        return True

    # ---------- long work the user started (SH.activity in core.js) ----------
    def taskbar_progress(self, state, value=0):
        """The aggregate of the user's running activities on StellarHub's taskbar button: state "none",
        "indeterminate", "normal" (value 0..1) or "error". Returns at once; a worker thread talks to the taskbar."""
        self._tb_state = str(state)
        if platform.POSIX:   # macOS / Linux: no taskbar button to draw on (caps taskbarProgress), nothing to report
            return False
        try:
            tb = getattr(self, "_taskbar", None)
            if tb is None:
                from ..taskbar import TaskbarProgress
                tb = self._taskbar = TaskbarProgress(self._taskbar_hwnd)
            return tb.set(state, value)
        except Exception as e:
            print("taskbar progress:", e, flush=True)
            return False

    def _taskbar_hwnd(self):
        """The main window's handle while it has a taskbar button (not while it is hidden in the tray). Read on the
        worker thread; the handle exists since the window does, and is kept once known."""
        if not self._visible or self._window is None:
            return None
        h = getattr(self, "_hwnd", None)
        if not h:
            try:
                h = self._hwnd = int(self._window.native.Handle.ToInt64())
            except Exception:
                return None
        return h

    def notify_activity(self, text, mod, tab=""):
        """Something the user started finished while the window was hidden or minimized: a Windows notification from
        the tray icon; clicking it opens the window on that module (and tab)."""
        if self._tray is None:
            return False
        mod = str(mod or "")
        tab = str(tab or "")
        mod = mod if re.fullmatch(r"[a-z]{2,24}", mod) else ""
        tab = tab if re.fullmatch(r"[a-z]{1,24}", tab) else ""

        def open_it():
            self.show_main()
            if mod:
                self._js(f"window.SH && SH.activity && SH.activity.open({json.dumps(mod)}, {{tab: {json.dumps(tab)}}})")
        self._tray.notify(str(text)[:200], "StellarHub", on_click=open_it)
        return True

    def _win_state(self, *_):
        """Minimized, restored or maximized (window thread): a minimized window is not 'visible' for the UI work."""
        minimized = platform.get("window").is_minimized(self._window)
        if minimized is None:   # (no window yet; Wayland does not say)
            return
        self._minimized = minimized
        # off the window thread: it reads the settings and stops the GPU session, none of which it may wait for
        threading.Thread(target=self._tele_refresh, daemon=True, name="tele-refresh").start()
        if not self._minimized:   # restored or maximized: WebView2 still fills the window (issue #44)
            t = threading.Timer(0.4, winmgr.fit_webview, args=(self._window, "restored"))
            t.daemon = True
            t.start()

    def view_check(self, w=None, h=None, dpr=None):
        """The page's size (innerWidth, innerHeight, devicePixelRatio) after a resize, a return to view or a long job:
        WebView2 is fitted to the window again if they differ (winmgr.fit_webview, issue #44)."""
        try:
            page = (float(w), float(h), float(dpr)) if w and h and dpr else None
        except (TypeError, ValueError):
            page = None
        winmgr.fit_webview(self._window, "page", page)
        return True

