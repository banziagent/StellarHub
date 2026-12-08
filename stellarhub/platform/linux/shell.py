"""Linux: the desktop around the app (base.shell): xdg-open, the file manager over D-Bus, the locale variables, the
desktop's color scheme (the XDG portal, else GNOME's settings), zenity / kdialog boxes. Nothing here raises because a
tool is missing. Owner: WP-A."""
import os

from ..posix.shell import is_admin, open_url  # noqa: F401  (shared with the other POSIX system)
from ..posix import shell as _px


def open_path(path):
    """Open a file or folder (or a URL) with its default program: xdg-open, else gio open."""
    if not _px.is_url(path) and not os.path.exists(path):
        raise FileNotFoundError(2, "No such file or folder", path)
    for argv in (["xdg-open", path], ["gio", "open", path]):
        if _px.which(argv[0]):
            _px.spawn(argv)
            return
    raise FileNotFoundError(2, "No program to open it (xdg-open)", path)


def reveal(path):
    """Show `path` selected in the file manager (org.freedesktop.FileManager1.ShowItems: Files, Dolphin, Nemo,
    Thunar...); without that service, the folder that holds it is opened."""
    if not os.path.exists(path):
        raise FileNotFoundError(2, "No such file or folder", path)
    from urllib.parse import quote
    uri = "file://" + quote(os.path.abspath(path))
    if _px.output(["gdbus", "call", "--session", "--dest", "org.freedesktop.FileManager1", "--object-path",
                   "/org/freedesktop/FileManager1", "--method", "org.freedesktop.FileManager1.ShowItems",
                   f"['{uri}']", ""]) is not None:
        return
    if _px.run_ok(["dbus-send", "--session", "--print-reply", "--dest=org.freedesktop.FileManager1",
                   "/org/freedesktop/FileManager1", "org.freedesktop.FileManager1.ShowItems",
                   f"array:string:{uri}", "string:"], timeout=3) == (True, 0):
        return
    open_path(os.path.dirname(os.path.abspath(path)) or "/")


def language():
    """LANGUAGE, LC_ALL, LC_MESSAGES, LANG: the first one set decides."""
    e = os.environ
    return _px.language_from(e.get("LANGUAGE"), e.get("LC_ALL"), e.get("LC_MESSAGES"), e.get("LANG"))


def parse_portal(out):
    """The color-scheme the XDG portal answers ("(<<uint32 1>>,)"; 1 dark, 2 light, 0 no preference): True, False or
    None."""
    import re
    m = re.search(r"uint32\s+(\d+)", out or "")
    if not m:
        return None
    return {1: True, 2: False}.get(int(m.group(1)))


def parse_gsettings(scheme, theme):
    """GNOME's color-scheme ('prefer-dark' / 'prefer-light' / 'default') and gtk-theme ('Adwaita-dark'): True, False or
    None."""
    s = (scheme or "").strip().strip("'\"").lower()
    if s == "prefer-dark":
        return True
    if s == "prefer-light":
        return False
    t = (theme or "").strip().strip("'\"").lower()
    if t:
        return t.endswith("-dark") or t.endswith(":dark")
    return False if s == "default" else None


def system_dark():
    """True when the desktop asks apps for dark mode, False for light, None when it cannot be read."""
    dark = parse_portal(_px.output(["gdbus", "call", "--session", "--timeout", "2", "--dest",
                                    "org.freedesktop.portal.Desktop", "--object-path", "/org/freedesktop/portal/desktop",
                                    "--method", "org.freedesktop.portal.Settings.Read", "org.freedesktop.appearance",
                                    "color-scheme"]))
    if dark is not None:
        return dark
    if not _px.which("gsettings"):
        return None
    scheme = _px.output(["gsettings", "get", "org.gnome.desktop.interface", "color-scheme"])
    theme = _px.output(["gsettings", "get", "org.gnome.desktop.interface", "gtk-theme"])
    return parse_gsettings(scheme, theme)


def _box(kind, title, text):
    """zenity or kdialog: (shown, answered yes)."""
    if _px.which("zenity"):
        ok, rc = _px.run_ok(["zenity", "--error" if kind == "error" else "--question", "--no-markup",
                             "--title", str(title), "--text", str(text)])
        return ok, rc == 0
    if _px.which("kdialog"):
        ok, rc = _px.run_ok(["kdialog", "--title", str(title), "--error" if kind == "error" else "--yesno", str(text)])
        return ok, rc == 0
    return False, False


def alert(title, text):
    """A modal error box (zenity / kdialog); stderr when neither is there. Never raises."""
    try:
        if _box("error", title, text)[0]:
            return
    except Exception:  # noqa: BLE001
        pass
    _px.stderr_alert(title, text)


def confirm(title, text):
    """A Yes/No question; True only for Yes, False when it cannot be shown."""
    try:
        shown, yes = _box("question", title, text)
        return shown and yes
    except Exception:  # noqa: BLE001
        return False
