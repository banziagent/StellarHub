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


def _read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read().strip()
    except OSError:
        return ""


def chromium_sandbox():
    """(usable: bool, why: str): can QtWebEngine's Chromium build its sandbox here? It needs unprivileged user
    namespaces. Ubuntu 23.10+ lets only programs with an AppArmor profile that allows them (`userns,`) create usable
    ones (kernel.apparmor_restrict_unprivileged_userns = 1): the .deb installs such a profile for /opt/stellarhub
    (packaging/linux/apparmor-profile), so the installed program keeps its sandbox; an AppImage can live anywhere, no
    profile can name it, and there Chromium would refuse to start its pages at all. Some kernels turn them off
    entirely (user.max_user_namespaces = 0, Debian's kernel.unprivileged_userns_clone = 0)."""
    if _read("/proc/sys/user/max_user_namespaces") == "0":
        return False, "user namespaces are off (user.max_user_namespaces = 0)"
    if _read("/proc/sys/kernel/unprivileged_userns_clone") == "0":
        return False, "unprivileged user namespaces are off (kernel.unprivileged_userns_clone = 0)"
    if _read("/proc/sys/kernel/apparmor_restrict_unprivileged_userns") == "1":
        label = _read("/proc/self/attr/apparmor/current") or _read("/proc/self/attr/current")
        if label.split(" ")[0] != "stellarhub":
            return False, f"AppArmor allows user namespaces only to programs with a profile (this one: {label or '?'})"
    return True, ""


def _sandbox():
    """QtWebEngine reads QTWEBENGINE_DISABLE_SANDBOX when it starts: the sandbox is turned off only where the system
    does not let Chromium build it (chromium_sandbox), and never against what the environment already says. The
    interface only ever loads StellarHub's own local files, so the page runs no code from the web either way; the
    sandbox is a second wall, kept wherever the system allows it."""
    if GUI != "qt":
        return
    if "QTWEBENGINE_DISABLE_SANDBOX" in os.environ:
        print("[window] Chromium sandbox:", "off (QTWEBENGINE_DISABLE_SANDBOX)" if os.environ.get(
            "QTWEBENGINE_DISABLE_SANDBOX") == "1" else "as the environment says", flush=True)
        return
    ok, why = chromium_sandbox()
    if ok:
        print("[window] Chromium sandbox: on", flush=True)
    else:
        os.environ["QTWEBENGINE_DISABLE_SANDBOX"] = "1"
        print(f"[window] Chromium sandbox: off ({why})", flush=True)


def start_kwargs():
    from ... import config
    _sandbox()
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
