"""Memory given back while StellarHub waits in the tray (3.4, Discussion #32).

A window hidden in the tray still held its whole interface: WebView2's browser, graphics, network and renderer
processes, the page with every module it had opened, and its 3D view (~350 MB at Home, 700 MB and more after visiting
the modules, for an app that sits in the tray all day). Once the window has been hidden in the tray for a while
(Settings > Performance > "Free memory in the tray": 10 minutes by default; 30 minutes, 1 hour or never), the main
window's WebView2 control is closed (unload); opening the window again makes a new one in its place (reload), and the
page loads and comes back to where the user was (the module, its tab, the settings section, the scroll and the search
fields: SH.resume's ticket, js/admin-resume.js) behind the start screen, as a start in the tray does (lazypage.py).

Why closed and not navigated away: measured in Edge (the same engine), a page sent to about:blank or to another
address keeps its renderer process and most of its memory (the old page waits in the back/forward cache): 370 -> 355
MB. Closing the control ends the renderer, and once no StellarHub window uses WebView2 (the tray panel is closed after
the same time hidden; the widget, while it is open, keeps it) its browser, graphics and utility processes end too.

Never while something runs: an engine job (an install, a scan, a cleanup, an uninstall, a backup...), any activity
the page follows (SH.activity: the user's own and the ones a module started by itself, the benchmark), a box waiting
for an answer, or the start screen up. The page is asked last (Api._free_ask -> SH.pageFree.ask -> Api.page_free)
and refuses if any of that is going on; Python checks its side again before closing anything.

A page left closed for a long time loads again on its own, hidden, every UPDATES_EVERY_S (once the PC is quiet and
nothing is full screen, as at a start in the tray): what the page does by itself (the check for StellarHub's own
updates, Home's quiet look at app updates) still happens; it is closed again after the same time hidden."""
import threading
import time

DEFAULT_MIN = 0                    # 3.4.0: off until it has been tried on more PCs (Settings > Performance)
CHOICES = (0, 10, 30, 60)          # minutes; 0: never
CHECK_S = 30.0                     # how often the watcher looks
ASK_AGAIN_S = 120.0                # a page that said "not now" is asked again this long after
UPDATES_EVERY_S = 6 * 3600.0       # a page closed this long loads again (hidden) for its own checks
QUIET_CPU = 35.0                   # % of the whole processor over the last CHECK_S for that background load


def minutes(s):
    """The setting (trayFree, a string from the page's segmented control) as minutes; 0 = never."""
    v = (s or {}).get("trayFree", DEFAULT_MIN)
    try:
        v = int(float(v))
    except (TypeError, ValueError):
        return DEFAULT_MIN
    return v if v in CHOICES else DEFAULT_MIN


def due(now, hidden_since, page_since, mins, busy=False):
    """True when the page has been out of sight long enough to be let go: hidden in the tray (hidden_since, not None)
    for `mins` minutes, counted from when it was hidden or from when the page (re)loaded, whichever is later."""
    if not mins or hidden_since is None or busy:
        return False
    since = max(hidden_since, page_since or 0.0)
    return now - since >= mins * 60.0


# ---------------------------------------------------------------- the control (window thread)
_kept = {}   # window uid -> what reload needs (the user data folder) and the handlers given to the new control


def unload(window, on_done=None):
    """Closes the main window's WebView2 control (on the window's thread). on_done(ok) afterwards, off that thread."""
    try:
        from System import Action
        form = window.native
    except Exception as e:  # noqa: BLE001
        print("[page] could not free the page:", e, flush=True)
        return False

    def go():
        ok = False
        try:
            browser = form.browser
            wv = browser.webview
            _kept[window.uid] = {"folder": browser.user_data_folder}
            form.Controls.Remove(wv)
            wv.Dispose()   # the controller closes; WebView2's processes end once no other control uses them
            ok = True
        except Exception as e:  # noqa: BLE001
            print("[page] could not free the page:", e, flush=True)
        if on_done:
            threading.Thread(target=on_done, args=(ok,), daemon=True, name="page-freed").start()
    form.BeginInvoke(Action(go))
    return True


def reload(window, after=()):
    """A new WebView2 control in the main window, made the way pywebview made the first one (its EdgeChrome: same user
    data folder, same handlers, the page's address); after: functions of (window) run on the window thread once it is
    made (the hooks StellarHub put on the first control: requests, camera and microphone, colors)."""
    try:
        from System import Action
        from webview.platforms import edgechromium
        form = window.native
    except Exception as e:  # noqa: BLE001
        print("[page] could not load the page again:", e, flush=True)
        return False
    folder = (_kept.get(window.uid) or {}).get("folder")

    def go():
        try:
            browser = edgechromium.EdgeChrome(form, window, folder or form.browser.user_data_folder)
            form.browser = browser
            form.webview = browser.webview
        except Exception as e:  # noqa: BLE001
            print("[page] could not load the page again:", e, flush=True)
            return
        for fn in after:
            try:
                fn(window)
            except Exception as e:  # noqa: BLE001
                print("[page] after reload:", e, flush=True)
    form.BeginInvoke(Action(go))
    print("[page] loading the interface again", flush=True)
    return True


# ---------------------------------------------------------------- the watcher
def watch(api, every=CHECK_S):
    """A thread that, every `every` seconds, lets the page go when due (asking it first) and loads a long-closed one
    in the background for its own checks. Cheap: a few attribute reads; the settings come from memory."""
    def run():
        prev = None
        while not api._quitting:
            time.sleep(every)
            try:
                prev = step(api, time.monotonic(), prev)
            except Exception as e:  # noqa: BLE001
                print("[page] watcher:", e, flush=True)
    t = threading.Thread(target=run, daemon=True, name="page-free")
    t.start()
    return t


def _cpu(prev):
    try:
        from .startup import _cpu_busy
        return _cpu_busy(prev)
    except Exception:  # noqa: BLE001
        return None, prev


def _fullscreen():
    try:
        from .engine import autopilot
        return autopilot.fullscreen_state()
    except Exception:  # noqa: BLE001
        return 0


def _jobs_running():
    try:
        from .engine import jobs
        return bool(jobs.running())
    except Exception:  # noqa: BLE001
        return True


def step(api, now, prev=None):
    """One look (see watch). Returns the processor reading for the next one."""
    s = api.settings_get() or {}
    mins = minutes(s)
    busy, prev = _cpu(prev)
    if api._page == "unloaded":
        if now - (api._freed_at or now) >= UPDATES_EVERY_S and not _fullscreen() and busy is not None and busy < QUIET_CPU:
            print("[page] loads in the background for its own checks", flush=True)
            api._load_page()
        return prev
    # the tray panel: closed after the same time hidden (made again at the next click); while it lives, WebView2's
    # browser process stays for it
    api._panel_free(now, mins)
    if api._page not in (None, "ready") or api._reveal_pending or api._quitting or api._tray is None:
        return prev
    hidden = None if api._visible else api._hidden_at
    if due(now, hidden, api._page_at, mins, busy=_jobs_running() or api._taskbar_busy()):
        if now - api._free_asked >= ASK_AGAIN_S:
            api._free_asked = now
            api._free_ask()
    return prev
