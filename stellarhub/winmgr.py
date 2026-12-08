"""Window mechanics that need no app state: DPI scale, where the tray panel goes, rounded corners, the dark title bar,
camera and microphone permission, WebView2 visibility, tool-window styles and always-on-top. Everything here takes
the window (or its handle) it works on; which window is which lives in the Api."""
import ctypes
import threading
import time

from . import config


def work_area():
    """The primary monitor's work area (device pixels), or None."""
    try:
        import ctypes.wintypes as wt
        wa = wt.RECT()
        ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(wa), 0)  # SPI_GETWORKAREA
        return wa
    except Exception:
        return None


# The main window in logical px (pywebview multiplies them by the scale). Below 1100 x 700 CSS px the interface uses
# its compact layout (the page scrolls), so the window may be smaller than that.
MAIN_SIZE, MAIN_MIN = (1600, 960), (1024, 576)


def main_window_sizes(work=None, scale=None):
    """(size, min_size) of the main window in logical px, both inside the primary monitor's work area. A minimum
    larger than the screen is never allowed: 1100 x 700 at 150 % on a handheld's 1080p screen is 1650 x 1050 device
    px, taller than its 1008 px work area, and Windows would keep the window that tall, its bottom (the dock with it)
    off the screen."""
    if work is None:
        wa = work_area()
        work = (wa.right - wa.left, wa.bottom - wa.top) if wa else None
    if scale is None:
        scale = sys_scale()
    if not work or work[0] <= 0 or work[1] <= 0 or not scale or scale <= 0:
        return MAIN_SIZE, MAIN_MIN
    ww, wh = int(work[0] / scale), int(work[1] / scale)
    size = (min(MAIN_SIZE[0], ww), min(MAIN_SIZE[1], wh))
    return size, (min(MAIN_MIN[0], ww), min(MAIN_MIN[1], wh))


def tool_window_style(hwnd):
    """Tool window: no taskbar button, no Alt+Tab, shows on every virtual desktop. Raises on failure."""
    u = ctypes.windll.user32
    GWL_EXSTYLE, WS_EX_TOOLWINDOW, WS_EX_APPWINDOW = -20, 0x00000080, 0x00040000
    u.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    u.SetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
    ex = u.GetWindowLongPtrW(ctypes.c_void_p(hwnd), GWL_EXSTYLE)
    u.SetWindowLongPtrW(ctypes.c_void_p(hwnd), GWL_EXSTYLE, (ex | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW)


def keep_topmost(hwnd, alive, name="widget-top"):
    """A thread puts the window back on top every so often (without activating or moving it) while alive() says so.
    The taskbar is also "always on top" and, when touched, it jumps in front of everything."""
    u = ctypes.windll.user32
    HWND_TOPMOST = ctypes.c_void_p(-1)
    FLAGS = 0x0001 | 0x0002 | 0x0010 | 0x0200  # NOSIZE | NOMOVE | NOACTIVATE | NOOWNERZORDER

    def keep():
        while alive():
            try:
                u.SetWindowPos(ctypes.c_void_p(hwnd), HWND_TOPMOST, 0, 0, 0, 0, FLAGS)
            except Exception:
                break
            time.sleep(0.35)
    threading.Thread(target=keep, daemon=True, name=name).start()


def cursor_monitor_geometry(pw, ph):
    """Where the tray panel goes right now: (x, y, w, h) in device pixels, from the cursor and its monitor."""
    import ctypes.wintypes as wt
    u = ctypes.windll.user32
    pt = wt.POINT()
    u.GetCursorPos(ctypes.byref(pt))
    mon = u.MonitorFromPoint(pt, 2)

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(mi)
    u.GetMonitorInfoW(mon, ctypes.byref(mi))
    return panel_geometry((pt.x, pt.y), rect(mi.rcWork), rect(mi.rcMonitor), sys_scale(), pw, ph)


def show_topmost(form, x, y, w, h, hand_foreground_from=None):
    """Shows a WinForms window topmost at that rectangle and gives it the foreground (window thread)."""
    u = ctypes.windll.user32
    hwnd = form.Handle.ToInt32()
    if hand_foreground_from:  # the tray click lets this process take the foreground: hand it to the panel
        u.SetForegroundWindow(ctypes.c_void_p(hand_foreground_from))
    u.SetWindowPos(ctypes.c_void_p(hwnd), ctypes.c_void_p(-1), x, y, w, h, 0x0040)  # TOPMOST, SHOWWINDOW
    form.Show()
    form.Activate()
    u.SetForegroundWindow(ctypes.c_void_p(hwnd))


def _dump_threads(title):
    """Every Python thread's stack into the log, so a freeze reported by a user says where it was waiting."""
    import sys
    import traceback
    names = {t.ident: t.name for t in threading.enumerate()}
    lines = [f"[hang] {title}"]
    for ident, frame in sys._current_frames().items():
        lines.append(f"--- thread {names.get(ident, ident)}")
        lines.extend(x.rstrip("\n") for x in traceback.format_stack(frame)[-10:])
    print("\n".join(lines), flush=True)


def watch_ui(window, busy_fn=None, every=2.0, limit=8.0, quiet_fn=None, quiet_every=10.0):
    """Freeze detector: posts a no-op to the window thread every `every` seconds. If the window does not run it
    within `limit` seconds (Windows would call it "not responding"), or an evaluate_js has waited that long for the
    page, every thread's stack goes to the log once per freeze. Costs little while the window is healthy, but each
    check wakes two threads (this one and the window's, which takes the GIL to run the no-op): while quiet_fn() says
    nothing of StellarHub is on screen (hidden in the tray, minimized), it looks every `quiet_every` seconds instead,
    so a freeze there is still logged, a few seconds later."""
    def run():
        form = None
        while form is None:
            form = getattr(window, "native", None)
            time.sleep(0.5)
        try:
            from System import Action  # (only once the window exists: .NET may still be loading before that)
        except ImportError:
            return  # no WinForms window (macOS, Linux): nothing posts to it this way
        stuck = False
        while True:
            ev = threading.Event()
            try:
                form.BeginInvoke(Action(ev.set))
            except Exception:
                try:
                    gone = bool(form.IsDisposed)
                except Exception:
                    gone = True
                if gone:
                    return  # the window is gone
                time.sleep(every)  # its handle is not made yet (a slow start): it used to stop watching for good
                continue
            ok = ev.wait(limit)
            try:
                busy = busy_fn() if busy_fn is not None else 0
            except Exception:
                busy = 0
            if (not ok or busy > limit) and not stuck:
                stuck = True
                _dump_threads("the window thread has not answered for %.0f s" % limit if not ok
                              else "an evaluate_js has waited %.0f s for the page" % busy)
            elif ok and busy <= limit and stuck:
                stuck = False
                print("[hang] the window answers again", flush=True)
            time.sleep(_watch_pause(every, quiet_fn, quiet_every))
    threading.Thread(target=run, daemon=True, name="ui-watchdog").start()


def _watch_pause(every, quiet_fn, quiet_every):
    """How long the freeze detector waits before its next check: longer while nothing is on screen."""
    try:
        if quiet_fn is not None and quiet_fn():
            return max(every, quiet_every)
    except Exception:  # noqa: BLE001  never stop watching over a question about the windows
        pass
    return every


def wv_visible(window, on, trim=False):
    """Tells WebView2 whether the window can be seen. A WebView2 whose window is hidden in the tray keeps
    painting and running requestAnimationFrame at full speed (measured: 11% GPU and over 100% CPU for a window
    nobody sees) unless its controller gets IsVisible = False. The WinForms control keeps that controller in a
    private field, and does not update it when the form is hidden.
    trim: the window is put away for a while (the main window hidden in the tray): WebView2 is also asked to keep
    its memory low (MemoryUsageTargetLevel.Low, Microsoft's advice for an inactive WebView), and back to Normal as
    soon as trim is False again. Scripts keep running either way."""
    if window is None:
        return
    try:
        from System import Action
        from System.Reflection import BindingFlags
        form = window.native

        def apply():
            try:
                wv = form.webview
                f = wv.GetType().GetField("_coreWebView2Controller", BindingFlags.NonPublic | BindingFlags.Instance)
                c = f.GetValue(wv) if f is not None else None
                if c is not None and c.IsVisible != on:
                    c.IsVisible = on
            except Exception as e:
                print("webview visibility:", e)
            _memory_target(form, trim)
        form.BeginInvoke(Action(apply))
    except Exception:
        pass


def _memory_target(form, low):
    """WebView2's memory target (window thread): Low while put away, Normal otherwise. A runtime without it is left
    as it is."""
    try:
        core = form.webview.CoreWebView2
        if core is None:
            return
        from Microsoft.Web.WebView2.Core import CoreWebView2MemoryUsageTargetLevel as Level
        want = Level.Low if low else Level.Normal
        if core.MemoryUsageTargetLevel != want:
            core.MemoryUsageTargetLevel = want
    except Exception:
        pass


# ---------- the page fills the window (issue #44) ----------
# At a 125 % scale the window sometimes showed the page in its top-left 1024 x 576 pixels only, the rest black and
# the right side cut: exactly the window's 1280 x 720 divided by 1.25. The page itself was laid out for the whole window
# (its search box, 30 % of the width, measured 384 px), so what lost the size was WebView2's own windows, not the page.
# StellarHub's window is system-DPI aware (pywebview, the manifest); WebView2 draws in its browser process, which is
# per-monitor aware, in windows of its own laid in ours. A system-aware window gets no WM_DPICHANGED, and WinForms
# passes the size to WebView2 only when the control's size changes: after a display change (the screen turned off and
# on, a graphics driver reset or update, a monitor or remote session coming and going) the browser's windows could keep
# a size in other units, and nothing set it again until the window was resized by hand. So the app checks, at the
# moments that matter (the window shown, restored or activated, a display or DPI change, a long job ended, the page
# resized), that WebView2's controller bounds, its windows and the page's own size all match the window, and fits
# WebView2 again (its bounds, sent again) when they do not. Measured in a thread of its own that is per-monitor aware,
# so every size is in real pixels whatever window it belongs to.

def view_mismatch(host, control, bounds, kids=(), page=None, same_dpi=True, tol=3):
    """What does not match the window: a list of 'control' (the WebView2 control does not fill the window's client
    area), 'bounds' (WebView2's controller bounds are not the control's size), 'child' (WebView2's window inside the
    control is not its size: the issue's 1024 x 576 in 1280 x 720), 'page' (the page's size times its pixel ratio is
    not the control's). Empty when everything matches.
    host, control, bounds: (w, h) in pixels (host and control in real pixels, bounds as the window thread sees it);
    kids: (w, h) of the control's visible child windows (real pixels); page: (innerWidth, innerHeight, devicePixelRatio)
    from the page, or None; same_dpi: the window's monitor is at the scale the process renders at (on another one
    Windows stretches the window, and only the bounds can be compared). A minimized or hidden window (no size) never
    mismatches."""
    if not control or control[0] <= 0 or control[1] <= 0:
        return []
    cw, ch = control
    near = lambda a, b, t=tol: abs(a[0] - b[0]) <= t and abs(a[1] - b[1]) <= t
    out = []
    if same_dpi and host and host[0] > 0 and host[1] > 0 and not near(host, control):
        out.append("control")
    if bounds and not near(bounds, control):
        out.append("bounds")
    if same_dpi:
        ks = [k for k in kids or () if k and k[0] > 0 and k[1] > 0]
        if ks and not near(max(ks, key=lambda k: k[0] * k[1]), control):
            out.append("child")
        if page and page[0] and page[1] and page[2]:
            w, h, r = page
            t = max(tol, r * 2 + 1)                 # whole CSS pixels times the ratio: up to one of them either way
            if not near((w * r, h * r), control, t):
                out.append("page")
    return out


class FitGate:
    """When a fix may run: at most one every `gap` seconds, and at most `most` in a row for one window size; a
    difference that fitting again does not cure is then left alone (and told once) until the window's size changes
    or a check finds everything right."""

    def __init__(self, gap=2.0, most=3):
        self.gap, self.most, self.last, self.size, self.tries = gap, most, -1e9, None, 0

    def allow(self, now, size):
        if size != self.size:
            self.size, self.tries = size, 0
        if now - self.last < self.gap or self.tries >= self.most:
            return False
        self.last, self.tries = now, self.tries + 1
        return True

    def ok(self):
        self.tries = 0


_fit = {"gate": FitGate(), "busy": 0.0, "told": None}   # busy: when the check under way began (0: none)


def _controller(wv):
    """The WinForms WebView2 control's CoreWebView2Controller (a private field), or None."""
    from System.Reflection import BindingFlags
    f = wv.GetType().GetField("_coreWebView2Controller", BindingFlags.NonPublic | BindingFlags.Instance)
    return f.GetValue(wv) if f is not None else None


def _real_sizes(form_hwnd, ctl_hwnd):
    """{host, control, kids, same_dpi, iconic} in real pixels: measured with this thread per-monitor aware, so no size
    is scaled for us, whatever the window's own awareness (WebView2's browser windows are per-monitor aware)."""
    from ctypes import wintypes
    u32 = ctypes.WinDLL("user32")            # its own function objects: the argument types set here stay here
    H = ctypes.c_void_p
    u32.SetThreadDpiAwarenessContext.restype, u32.SetThreadDpiAwarenessContext.argtypes = H, [H]
    for n in ("GetClientRect", "GetWindowRect"):
        getattr(u32, n).argtypes = [H, ctypes.POINTER(wintypes.RECT)]
    u32.GetParent.restype, u32.GetParent.argtypes = H, [H]
    u32.IsIconic.argtypes = [H]
    u32.GetWindowLongW.argtypes = [H, ctypes.c_int]
    u32.MonitorFromWindow.restype, u32.MonitorFromWindow.argtypes = H, [H, wintypes.DWORD]
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, H, H)
    u32.EnumChildWindows.argtypes = [H, proc, H]
    old = None
    try:
        old = u32.SetThreadDpiAwarenessContext(H(-4))     # PER_MONITOR_AWARE_V2
    except (AttributeError, OSError):
        pass
    try:
        def client(h):
            r = wintypes.RECT()
            return (r.right - r.left, r.bottom - r.top) if u32.GetClientRect(h, ctypes.byref(r)) else None
        kids = []

        def each(h, _):
            # a direct child that is shown itself (WS_VISIBLE: its own style, whether or not the window is on screen)
            if (u32.GetParent(h) or 0) == ctl_hwnd and u32.GetWindowLongW(h, -16) & 0x10000000:
                r = wintypes.RECT()
                if u32.GetWindowRect(h, ctypes.byref(r)):
                    kids.append((r.right - r.left, r.bottom - r.top))
            return True
        u32.EnumChildWindows(H(ctl_hwnd), proc(each), None)
        same = True
        try:
            x, y = wintypes.UINT(), wintypes.UINT()
            mon = u32.MonitorFromWindow(H(form_hwnd), 2)        # MONITOR_DEFAULTTONEAREST
            if ctypes.windll.shcore.GetDpiForMonitor(H(mon), 0, ctypes.byref(x), ctypes.byref(y)) == 0:
                same = x.value == round(sys_scale() * 96)
        except (AttributeError, OSError):
            pass
        return {"host": client(H(form_hwnd)), "control": client(H(ctl_hwnd)), "kids": kids, "same_dpi": same,
                "iconic": bool(u32.IsIconic(H(form_hwnd)))}
    finally:
        if old:
            try:
                u32.SetThreadDpiAwarenessContext(H(old))
            except OSError:
                pass


def fit_webview(window, why="", page=None):
    """Checks that WebView2 fills the window (see above) and fits it again if not. Any thread; it never waits for the
    window thread. why: what asked (for the log); page: the page's (innerWidth, innerHeight, devicePixelRatio)."""
    if window is None or time.monotonic() - _fit["busy"] < 5:   # one at a time (one that never came back frees it after 5 s)
        return
    try:
        from System import Action
        form = window.native
    except Exception:
        return
    _fit["busy"] = time.monotonic()

    def look():                                     # window thread: what only it may read
        try:
            wv = form.webview
            c = _controller(wv)
            if c is None or not form.Visible:
                _fit["busy"] = 0.0
                return
            seen = {"form": form.Handle.ToInt64(), "ctl": wv.Handle.ToInt64(), "size": (wv.ClientSize.Width, wv.ClientSize.Height),
                    "bounds": (c.Bounds.Width, c.Bounds.Height), "rs": float(c.RasterizationScale)}
        except Exception as e:
            _fit["busy"] = 0.0
            print("[view] check:", e, flush=True)
            return
        threading.Thread(target=judge, args=(seen,), daemon=True, name="view-check").start()

    def judge(seen):
        try:
            m = _real_sizes(seen["form"], seen["ctl"])
            if m["iconic"]:
                return
            # the bounds against the control's size as the window thread sees it (both in its units); the rest in real pixels
            bad = view_mismatch(m["host"], m["control"], None, m["kids"], page, m["same_dpi"])
            if seen["bounds"] != seen["size"] and view_mismatch(None, seen["size"], seen["bounds"]):
                bad.insert(0, "bounds")
            gate = _fit["gate"]
            if not bad:
                gate.ok()
                _fit["told"] = None
                return
            info = "%s: window %s, control %s, bounds %s, WebView2 windows %s, page %s, scale %.3f, same dpi %s" % (
                ", ".join(bad), m["host"], m["control"], seen["bounds"], m["kids"], page, seen["rs"], m["same_dpi"])
            if not gate.allow(time.monotonic(), m["host"]):
                if _fit["told"] != info:
                    _fit["told"] = info
                    print("[view] still different after fitting (%s), left alone: %s" % (why, info), flush=True)
                return
            print("[view] fitting WebView2 to the window (%s): %s" % (why, info), flush=True)
            form.BeginInvoke(Action(lambda: _refit(form, "control" in bad)))
        except Exception as e:
            print("[view] check:", e, flush=True)
        finally:
            _fit["busy"] = 0.0

    try:
        form.BeginInvoke(Action(look))
    except Exception:
        _fit["busy"] = 0.0


def _refit(form, layout):
    """Window thread: the control laid out over the window again if it was not, and WebView2's bounds sent again (one
    pixel shorter, then right, so it really resizes its windows even if it believes it has that size already)."""
    try:
        from System.Drawing import Rectangle
        wv = form.webview
        if layout:
            form.PerformLayout()
        c = _controller(wv)
        if c is None:
            return
        w, h = wv.ClientSize.Width, wv.ClientSize.Height
        if w <= 1 or h <= 1:
            return
        c.Bounds = Rectangle(0, 0, w, h - 1)
        c.Bounds = Rectangle(0, 0, w, h)
        try:
            c.NotifyParentWindowPositionChanged()
        except Exception:
            pass
    except Exception as e:
        print("[view] fit:", e, flush=True)


def watch_view(window):
    """Window thread, once WebView2 is ready: checks the fit when WebView2's scale changes, when Windows' display
    settings change (also half a second and three seconds later, once the screens have settled), when the computer
    wakes up and when the window is activated."""
    if getattr(window, "_sh_view_watch", False):
        return
    window._sh_view_watch = True
    form = window.native

    def later(why, *delays):
        def go():
            for d in delays:
                time.sleep(d)
                fit_webview(window, why)
        threading.Thread(target=go, daemon=True, name="view-later").start()
    try:
        c = _controller(form.webview)
        if c is not None:
            def on_scale(sender, args):
                try:
                    print("[view] WebView2 scale now %.3f" % float(sender.RasterizationScale), flush=True)
                except Exception:
                    pass
                later("scale changed", 0.3)
            c.RasterizationScaleChanged += on_scale
    except Exception as e:
        print("[view] scale watch:", e, flush=True)
    try:
        from Microsoft.Win32 import SystemEvents
        SystemEvents.DisplaySettingsChanged += lambda s, e: later("display settings changed", 0.5, 2.5)
        SystemEvents.PowerModeChanged += lambda s, e: later("power mode changed", 2.0)
    except Exception as e:
        print("[view] display watch:", e, flush=True)
    try:
        form.Activated += lambda s, e: later("activated", 0.2)
    except Exception as e:
        print("[view] activation watch:", e, flush=True)
    later("ready", 1.0)


TIP_CLSID = "{4CE576FA-83DC-4F88-951C-9D0782B4E376}"   # UIHostNoLaunch: the running TabTip, never a new one
TIP_IID = "{37C994E7-432B-4834-A2F7-DCE1F13B834B}"     # ITipInvocation


def show_touch_keyboard():
    """Windows' touch keyboard, for a controller user who opens a text field (a handheld has no keys). Asks the
    running TabTip through ITipInvocation::Toggle; when TabTip is not running it is started instead (it comes up with
    its keyboard). Never raises; True when Windows took the request. Only the interface's controller mode calls it."""
    import os
    try:
        ole32 = ctypes.windll.ole32

        class GUID(ctypes.Structure):
            _fields_ = [("d1", ctypes.c_ulong), ("d2", ctypes.c_ushort), ("d3", ctypes.c_ushort), ("d4", ctypes.c_ubyte * 8)]

        def guid(text):
            g = GUID()
            if ole32.CLSIDFromString(ctypes.c_wchar_p(text), ctypes.byref(g)) != 0:
                raise OSError("bad GUID")
            return g
        clsid, iid = guid(TIP_CLSID), guid(TIP_IID)
        ole32.CoInitializeEx(None, 2)  # already initialised in another mode is fine: the call below works either way

        def create():
            obj = ctypes.c_void_p()
            hr = ole32.CoCreateInstance(ctypes.byref(clsid), None, 0x4, ctypes.byref(iid), ctypes.byref(obj))  # local server
            return obj if hr == 0 and obj.value else None
        obj = create()
        if obj is None:
            base = os.environ.get("CommonProgramW6432") or os.environ.get("CommonProgramFiles") or r"C:\Program Files\Common Files"
            exe = os.path.join(base, "microsoft shared", "ink", "TabTip.exe")
            if not os.path.isfile(exe):
                return False
            os.startfile(exe)
            return True
        vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        toggle = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p)(vtbl[3])
        release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtbl[2])
        try:
            return toggle(obj, ctypes.c_void_p(ctypes.windll.user32.GetDesktopWindow())) == 0
        finally:
            release(obj)
    except Exception as e:
        print("touch keyboard:", e, flush=True)
        return False


def sys_scale():
    """The scale this process renders at. pywebview makes it system-DPI aware: every window, on any monitor, is laid
    out at the primary monitor's scale (Windows stretches it on the others), so that is the one to size with."""
    try:
        return ctypes.windll.user32.GetDpiForSystem() / 96
    except Exception:
        return 1.0


def rect(r):
    return (r.left, r.top, r.right, r.bottom)


def panel_geometry(pt, work, mon, k, pw, ph):
    """Where the tray panel goes, in device pixels: (x, y, w, h). pt = the click, work/mon = (l, t, r, b) of the work
    area and of the monitor under it. This process is system-DPI aware: the page renders at the system scale k on
    every monitor and the coordinates Windows gives (cursor, monitors) are in that same space, so the panel is sized
    with k, not with the monitor's own scale. The taskbar is the edge where the work area is smaller than the monitor
    (any edge, any monitor); with an auto-hidden taskbar the edge closest to the click is used."""
    w, h, m = int(pw * k), int(ph * k), int(10 * k)
    wl, wt_, wr, wb = work
    ml, mt, mr, mb = mon
    gaps = {"bottom": mb - wb, "top": wt_ - mt, "right": mr - wr, "left": wl - ml}
    edge = max(gaps, key=gaps.get)
    if gaps[edge] <= 0:
        near = {"bottom": mb - pt[1], "top": pt[1] - mt, "right": mr - pt[0], "left": pt[0] - ml}
        edge = min(near, key=near.get)
    if edge == "bottom":
        x, y = pt[0] - w // 2, wb - h - m
    elif edge == "top":
        x, y = pt[0] - w // 2, wt_ + m
    elif edge == "right":
        x, y = wr - w - m, pt[1] - h // 2
    else:
        x, y = wl + m, pt[1] - h // 2
    x = max(wl + m, min(x, wr - w - m))
    y = max(wt_ + m, min(y, wb - h - m))
    return x, y, w, h


def on_screen(x, y):
    """Is this point (device pixels) on a connected monitor?"""
    try:
        import ctypes.wintypes as wt
        return bool(ctypes.windll.user32.MonitorFromPoint(wt.POINT(int(x), int(y)), 0))
    except Exception:
        return True


# ---------- light mode (3.0.0) ----------
PERSONALIZE = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
EDGE_DARK, EDGE_LIGHT = 0x00473A2C, 0x00E8DCD5  # #2C3A47 and #D5DCE8 in BGR: the edge Windows draws around a window
_light = [False]  # the mode the interface resolved last (Api.set_color_mode): windows created later start in it


def apps_light():
    """Windows' apps theme (Settings > Personalization > Colors > app mode): True light, False dark, None unknown."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, PERSONALIZE) as k:
            return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] != 0
    except Exception:
        return None


def system_light():
    """The system's light or dark mode for Match Windows on any system: True light, False dark, None unknown. Windows:
    apps_light() (platform shell.system_dark asks it); macOS: the appearance; Linux: the desktop's color scheme."""
    try:
        from .platform import get
        dark = get("shell").system_dark()
    except Exception:  # noqa: BLE001
        return None
    return None if dark is None else not dark


def mode_light(s=None):
    """Whether StellarHub is in light mode: the colorMode setting, for Match Windows the apps theme (dark if unknown)."""
    from . import settings
    m = settings.color_mode(settings.get() if s is None else s)
    return m == "light" or (m == "system" and system_light() is True)


def is_light():
    return _light[0]


def theme():
    """The theme setting (deep, dusk, eclipse): the window's background is its --void."""
    from . import settings
    t = (settings.get() or {}).get("theme")
    return t if isinstance(t, str) and t in config.THEME_BG else "deep"


def apply_color_mode(window, light, edge=True):
    """A window in light or dark mode: Windows' dark-mode attribute (20, which also styles its frame and menus), the edge
    Windows draws (34; the main window's own is chrome.py's) and the color behind the page while it paints or resizes."""
    _light[0] = bool(light)
    try:
        form = window.native
        hwnd = form.Handle.ToInt32()
    except Exception:
        return False
    try:
        dwm = ctypes.windll.dwmapi
        dark = ctypes.c_int(0 if light else 1)
        dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark), 4)
        if edge:
            border = ctypes.c_int(EDGE_LIGHT if light else EDGE_DARK)
            dwm.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(border), 4)
    except Exception:
        pass
    try:
        from System import Action
        from System.Drawing import ColorTranslator
        color = config.bg(light, theme())

        def paint():
            c = ColorTranslator.FromHtml(color)
            form.BackColor = c
            wv = getattr(form, "webview", None)
            if wv is not None:
                wv.DefaultBackgroundColor = c
        form.BeginInvoke(Action(paint))
    except Exception:
        pass
    return True


def round_corners(window):
    """Windows 11 rounded corners for frameless windows, with a subtle edge drawn by Windows
    (the widget UI draws no border of its own, so there is no double frame at the corners)."""
    try:
        hwnd = window.native.Handle.ToInt32()
        dwm = ctypes.windll.dwmapi
        pref = ctypes.c_int(2)  # DWMWCP_ROUND
        dwm.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), 4)
        border = ctypes.c_int(EDGE_LIGHT if _light[0] else EDGE_DARK)
        dwm.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(border), 4)
        dark = ctypes.c_int(0 if _light[0] else 1)
        dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark), 4)
    except Exception:
        pass


def grant_media(window):
    """Camera and microphone for StellarHub's own UI (Device Tester) without the browser prompt.
    The only thing that can block them is Windows privacy, and the app links to those settings."""
    state = {"done": False}

    def hook():
        """Runs on the window thread (WebView2 can only be touched from there). Returns True if it got hooked."""
        if state["done"]:
            return True
        form = window.native
        core = form.webview.CoreWebView2
        if core is None:
            return False
        from Microsoft.Web.WebView2.Core import CoreWebView2PermissionKind as K, CoreWebView2PermissionState as St

        def on_perm(sender, args):
            local = str(args.Uri).startswith(("http://127.0.0.1", "http://localhost"))
            if local and args.PermissionKind in (K.Camera, K.Microphone, K.ClipboardRead, K.Notifications):
                args.State = St.Allow
        core.PermissionRequested += on_perm
        state["done"] = True
        try:   # WebView2 is ready: from now on the page is kept fitted to the window (issue #44)
            watch_view(window)
        except Exception as e:
            print("[view] watch:", e, flush=True)
        return True

    def wait_and_hook():
        import time
        from System import Func, Boolean
        form = window.native
        for _ in range(100):
            try:
                if form.Invoke(Func[Boolean](hook)):
                    return
            except Exception as e:
                print("permissions:", e)
                return
            time.sleep(0.15)
    threading.Thread(target=wait_and_hook, daemon=True).start()


def style_titlebar(window):
    """A title bar in the color behind the page (Windows 11): the theme's --void in the mode in use (config.bg, as the
    windows themselves since #26; it was Deep space's dark color whatever the theme and mode)."""
    try:
        hwnd = window.native.Handle.ToInt32()
        dwm = ctypes.windll.dwmapi
        light = bool(_light[0])
        on = ctypes.c_int(0 if light else 1)
        dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(on), 4)  # dark mode
        bg = config.bg(light, theme())
        r, g, b = int(bg[1:3], 16), int(bg[3:5], 16), int(bg[5:7], 16)
        color = ctypes.c_int(r | (g << 8) | (b << 16))
        dwm.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(color), 4)  # title background
        text = ctypes.c_int(0x00201A14 if light else 0x00F6EDE8)
        dwm.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(text), 4)  # title text
    except Exception:
        pass
