"""Linux: how pywebview is driven (base.window). Qt (PySide6 + QtWebEngine: the same Chromium as WebView2) by default,
WebKitGTK with STELLARHUB_LINUX_GUI=gtk. Phase 1 keeps the desktop's own title bar: no custom frame, no off-screen
placement for a start screen (there is none). window.native is pywebview's QMainWindow (Qt) or the Gtk.Window.
Under Wayland a program cannot place its windows nor keep one above the others: is_minimized() and keep_on_top() say
so (None / False). Owner: WP-A."""
import os

# Decision D1: Qt (PySide6 + QtWebEngine, the same Chromium as WebView2). STELLARHUB_LINUX_GUI=gtk selects WebKitGTK
# instead (for a CI runner or a distro where Qt is the problem); nothing else should need to know which one runs.
GUI = "gtk" if os.environ.get("STELLARHUB_LINUX_GUI") == "gtk" else "qt"

_DROP = ("easy_drag", "shadow")


def wayland():
    """The session is Wayland and Qt / GTK draw through it (not XWayland)."""
    e = os.environ
    if e.get("QT_QPA_PLATFORM", "").startswith("xcb") or e.get("GDK_BACKEND", "").startswith("x11"):
        return False
    return bool(e.get("WAYLAND_DISPLAY")) or e.get("XDG_SESSION_TYPE") == "wayland"


def create_kwargs(base):
    kw = {k: v for k, v in dict(base).items() if k not in _DROP}
    kw["frameless"] = False
    for k in ("x", "y"):
        if kw.get(k) is not None and kw[k] <= -10000:
            kw[k] = None
    if not kw.get("hidden"):
        kw.setdefault("maximized", True)   # as on Windows, where the main window opens maximized
    return kw


def start_kwargs():
    from ... import config
    return {"gui": GUI, "private_mode": False, "storage_path": config.WEB_DIR}


def after_shown(window, api):
    return None


def zoom(window, factor):
    return False   # the interface zooms with CSS itself


def is_minimized(window):
    if wayland():
        return None   # Wayland does not tell a program that it was minimized
    try:
        native = window.native
        if hasattr(native, "isMinimized"):          # Qt
            return bool(native.isMinimized())
        st = native.get_window().get_state()        # GTK 3
        from gi.repository import Gdk
        return bool(st & Gdk.WindowState.ICONIFIED)
    except Exception:  # noqa: BLE001
        return None


def keep_on_top(window, on):
    """pywebview's own on_top (Qt: WindowStaysOnTopHint; GTK: set_keep_above); False under Wayland, which ignores it."""
    if wayland():
        return False
    try:
        window.on_top = bool(on)
        return True
    except Exception:  # noqa: BLE001
        return False
