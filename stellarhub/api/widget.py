"""The always-on-top widget window."""
import ctypes
import json
import threading

from .. import config, platform, startup, winmgr
from ..i18n import tr

EDGES = ("w", "e", "n", "nw", "ne", "s", "sw", "se")


def _screens():
    """pywebview's screens with a size ([] when it cannot say): macOS / Linux place and check the widget with them."""
    try:
        import webview
        return [s for s in webview.screens if s.width > 0 and s.height > 0]
    except Exception:
        return []


class WidgetApi:
    # macOS / Linux (4.0.0): the smallest and largest size the page allows (widget_limits, logical px), applied by
    # widget_resize and the page's own resize drag (widget_drag_size): there is no system resize loop to give them to
    _widget_lim = None

    def widget_toggle(self, width=400, height=190):
        """Opens or closes the widget. Returns True if it ends up open."""
        import webview
        if self._widget is not None:
            self.widget_close()
            return False
        w, h = max(160, min(1100, int(width or 400))), max(32, min(600, int(height or 190)))
        x = y = None
        saved = self._widget_saved_pos(w)
        if saved:
            x, y = saved
        elif platform.POSIX:
            # the top-right corner of the first screen, where the system lets a program place its windows (not under
            # Wayland: the compositor places it, and nothing is asked)
            scr = _screens() if self._widget_can_place() else []
            if scr:
                x, y = scr[0].x + scr[0].width - w - 28, scr[0].y + 72
        else:
            try:
                wa = winmgr.work_area()  # (primary)
                dpi = winmgr.sys_scale()
                x, y = int(wa.right / dpi) - w - 28, int(wa.top / dpi) + 72
            except Exception:
                try:
                    scr = webview.screens[0]
                    x, y = scr.width - w - 28, 72
                except Exception:
                    pass
        self._widget = webview.create_window(
            tr("StellarHub widget"), url=startup.window_url("widget.html"), js_api=self,
            width=w, height=h, x=x, y=y, frameless=True, easy_drag=True, on_top=True, min_size=(120, 30),
            resizable=False, background_color=config.bg(winmgr.is_light(), winmgr.theme()), focus=False,
        )
        wref = self._widget
        self._widget.events.closed += lambda: self._widget_gone(wref)
        self._widget.events.shown += lambda: (winmgr.round_corners(wref), self._widget_keep_on_top(wref), self._widget_track(wref))
        self.settings_set({"widgetWasOpen": True})
        self._tele_refresh()
        self._tray and self._tray.refresh()
        self._js("SH.emit('widget', {on: true})")
        return True

    def _widget_keep_on_top(self, w):
        """The taskbar is also "always on top" and, when touched, it jumps in front of everything.
        - Tool window: shows on every virtual desktop and does not appear in Alt+Tab.
        - A thread puts it back on top every so often (without activating or moving it) while the widget exists.
        macOS / Linux: pywebview's own on_top (create_window) is all there is."""
        if platform.POSIX:
            return
        try:
            hwnd = w.native.Handle.ToInt32()
        except Exception:
            return
        try:
            winmgr.tool_window_style(hwnd)
        except Exception as e:
            print("widget style:", e)
        # (_quit_started, not _quitting: Windows signing out sets that one, and a sign-out called off left the widget
        # no longer kept on top for the rest of the session)
        winmgr.keep_topmost(hwnd, lambda: self._widget is w and not self._quit_started)

    def _widget_saved_pos(self, w):
        """Where the widget was left: (x, y) in logical px for create_window, or None when there is nothing saved or
        that spot is no longer on any screen (monitor unplugged). The right edge is what is kept: the widget
        resizes with its top-right corner fixed."""
        pos = self.settings_get().get("widgetPos")
        try:
            right, top = float(pos["r"]), float(pos["y"])
        except Exception:
            return None
        if platform.POSIX:
            return self._widget_saved_pos_posix(right, top, w)
        k = winmgr.sys_scale()
        x, y = int(right - w), int(top)
        if not winmgr.on_screen(int((x + w / 2) * k), int((y + 12) * k)) or not winmgr.on_screen(int((x + w - 24) * k), int((y + 12) * k)):
            return None
        return x, y

    @staticmethod
    def _widget_can_place():
        """False where a program can neither place its windows nor learn where they are (Linux under Wayland): there
        the widget's position is not asked for, not saved, and nothing tries to move it. True everywhere else."""
        if not platform.POSIX:
            return True
        try:
            under_wayland = getattr(platform.get("window"), "wayland", None)
            return not (under_wayland and under_wayland())
        except Exception:
            return True

    @staticmethod
    def _widget_saved_pos_posix(right, top, w):
        """_widget_saved_pos on macOS / Linux: (x, y) in logical px when that spot is on the screens pywebview knows
        (inside all of them together; any spot when it knows none), None under Wayland or when it is off screen."""
        if not WidgetApi._widget_can_place():
            return None
        x, y = int(right - w), int(top)
        scr = _screens()
        if scr:
            left, up = min(s.x for s in scr), min(s.y for s in scr)
            rt, down = max(s.x + s.width for s in scr), max(s.y + s.height for s in scr)
            if not (left <= x + w / 2 < rt and up <= y + 12 < down and left <= x + w - 24 < rt):
                return None
        return x, y

    def _widget_track(self, w):
        """Saves the position (debounced) every time the widget is moved or resized; also the size is in
        widgetSize_<mode>, saved by widget_drag_resize (macOS / Linux: widget_drag_size)."""
        if platform.POSIX:
            if self._widget_can_place():
                def changed(*_):
                    t = self._widget_pos_timer
                    if t is not None:
                        t.cancel()
                    t = self._widget_pos_timer = threading.Timer(0.6, lambda: self._widget_save_pos(w))
                    t.daemon = True
                    t.start()
                try:
                    w.events.moved += changed
                    w.events.resized += changed
                except Exception:
                    pass
            return
        try:
            from System import Action, EventHandler
            form = w.native

            def changed(sender, args):
                t = self._widget_pos_timer
                if t is not None:
                    t.cancel()
                t = self._widget_pos_timer = threading.Timer(0.6, lambda: self._widget_save_pos(w))
                t.daemon = True
                t.start()
            form.BeginInvoke(Action(lambda: (form.add_LocationChanged(EventHandler(changed)), form.add_SizeChanged(EventHandler(changed)))))
        except Exception as e:
            print("widget track:", e)

    def _widget_save_pos(self, w):
        if self._widget is not w:
            return
        if platform.POSIX:
            if not self._widget_can_place():
                return          # Wayland: where it is is the compositor's to know
            try:
                x, y, width = w.x, w.y, w.width
                if x is None or y is None or not width or x <= -10000:
                    return
                self.settings_set({"widgetPos": {"r": round(x + width, 1), "y": round(y, 1)}})
            except Exception:
                pass
            return
        try:
            form = w.native
            loc, size = form.Location, form.Size
            if loc.X <= -30000:
                return
            k = winmgr.sys_scale()
            self.settings_set({"widgetPos": {"r": round((loc.X + size.Width) / k, 1), "y": round(loc.Y / k, 1)}})
        except Exception as e:
            print("widget pos:", e)

    def _widget_gone(self, w=None):
        if w is not None and self._widget is not w:
            return  # it was an earlier widget that has already been replaced
        self._widget = None
        if w is not None:
            self._sender_drop(w)
        self._tray and self._tray.refresh()
        self._js("SH.emit('widget', {on: false})")

    def widget_close(self):
        """It closes a moment after replying: if the call comes from the widget itself, destroying it
        while pywebview is still returning the result to it can leave it hanging."""
        w = self._widget
        if w is not None:
            self._widget_save_pos(w)
        self._widget = None
        if w is not None:
            def kill():
                self._sender_drop(w)
                try:
                    w.destroy()
                except Exception:
                    pass
            threading.Timer(0.08, kill).start()
        self.settings_set({"widgetWasOpen": False}) if not self._quitting else None
        self._tele_refresh()
        self._tray and self._tray.refresh()
        self._js("SH.emit('widget', {on: false})")
        return True

    def widget_mode(self, mode):
        """The widget's own small/large button: saves it and tells the main window."""
        mode = "mini" if mode == "mini" else "full"
        self.settings_set({"widgetMode": mode})
        self._js(f"SH.state.settings.widgetMode='{mode}'; SH.emit('widget-mode','{mode}')")
        return mode

    def widget_is_open(self):
        return self._widget is not None

    def widget_update(self, conf):
        """Widget settings changed in the main window: applied instantly."""
        if self._widget is not None:
            self._js(f"window.SH && SH.widgetApply && SH.widgetApply({json.dumps(conf)})", self._widget)
        return True

    def widget_resize(self, width, height):
        """Resizes it keeping the top-right corner fixed (the widget usually lives on the right)."""
        if self._widget is not None:
            try:
                from webview.window import FixPoint
                fix = FixPoint.NORTH | FixPoint.EAST
                if platform.POSIX:
                    width, height = self._widget_clamp(width, height)
                    if not self._widget_can_place():
                        fix = FixPoint.NORTH | FixPoint.WEST    # Wayland: the window cannot be moved; no try
                self._widget.resize(int(width), int(height), fix_point=fix)
            except Exception as e:
                print("widget_resize:", e)
        return True

    def _widget_clamp(self, width, height):
        """(width, height) as ints within widget_limits (macOS / Linux); as they are while no limits came yet."""
        width, height = int(width), int(height)
        lim = self._widget_lim
        if lim:
            if lim[2] >= lim[0]:
                width = max(lim[0], min(lim[2], width))
            if lim[3] >= lim[1]:
                height = max(lim[1], min(lim[3], height))
        return width, height

    def widget_drag_size(self, edge, width, height, end=False):
        """macOS / Linux: the page's own resize drag on the widget's edges (there is no system resize loop to hand it
        to, as on Windows). The widget takes width x height (CSS px: logical px), within widget_limits, with the edge
        opposite the dragged one fixed (Wayland: where the compositor keeps it; a program cannot move its window
        there). With end=True the size is saved for the current size mode, as Windows' loop does. Windows: False."""
        w = self._widget
        if not platform.POSIX or w is None or edge not in EDGES:
            return False
        try:
            from webview.window import FixPoint
            W, H = self._widget_clamp(width, height)
            if self._widget_can_place():
                fix = (FixPoint.EAST if "w" in edge else FixPoint.WEST) | (FixPoint.SOUTH if "n" in edge else FixPoint.NORTH)
            else:
                fix = FixPoint.NORTH | FixPoint.WEST
            w.resize(W, H, fix_point=fix)
        except Exception:
            return False
        if end:
            mode = self.settings_get().get("widgetMode") or "full"
            self.settings_set({f"widgetSize_{mode}": [W, H]})
        return True

    def widget_limits(self, min_w, min_h, max_w, max_h, scale=None):
        """Smallest and largest size the user can drag the widget to (device pixels), computed by the widget
        from what it shows. Windows enforces them during the resize loop. macOS / Linux: kept in logical px (device
        px / `scale`, the page's devicePixelRatio) for widget_resize and widget_drag_size, which apply them."""
        w = self._widget
        if w is None:
            return False
        if platform.POSIX:
            try:
                k = float(scale or 1) or 1.0
                self._widget_lim = tuple(int(round(float(v) / k)) for v in (min_w, min_h, max_w, max_h))
                return True
            except (TypeError, ValueError):
                return False
        try:
            from System import Action
            from System.Drawing import Size
            form = w.native

            def apply():
                form.MinimumSize = Size(int(min_w), int(min_h))
                form.MaximumSize = Size(int(max_w), int(max_h))
            form.BeginInvoke(Action(apply))
            return True
        except Exception as e:
            print("widget_limits:", e)
            return False

    def widget_drag_resize(self, edge):
        """The user drags an edge of the widget: Windows' own resize loop (smooth, like any window).
        When it ends, the new size is saved for that widget size mode so it is kept next time."""
        w = self._widget
        hit = {"w": 10, "e": 11, "n": 12, "nw": 13, "ne": 14, "s": 15, "sw": 16, "se": 17}.get(edge)
        if w is None or not hit or platform.POSIX:   # macOS / Linux: the page drags itself (widget_drag_size)
            return False
        try:
            from System import Action
            form = w.native
            u = ctypes.windll.user32

            def go():
                if not (u.GetAsyncKeyState(0x01) & 0x8000):
                    return  # the button was already released: do not start a loop stuck to the cursor
                u.ReleaseCapture()
                u.SendMessageW(form.Handle.ToInt32(), 0x00A1, hit, 0)  # WM_NCLBUTTONDOWN: blocks until released
                mode = self.settings_get().get("widgetMode") or "full"
                self.settings_set({f"widgetSize_{mode}": [w.width, w.height]})
                self._js("window.SH && SH.widgetResized && SH.widgetResized()", w)
            form.BeginInvoke(Action(go))
            return True
        except Exception as e:
            print("widget_drag_resize:", e)
            return False

