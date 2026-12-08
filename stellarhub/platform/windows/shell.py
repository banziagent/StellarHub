"""Windows: the desktop around the app (base.shell), handed to the code StellarHub uses today (is_admin is the check
config.py had: config.is_admin() and paths' elevation check ask it now). Owner: WP-A."""
import os

_TOPMOST = 0x00040000


def is_admin():
    """Running elevated: the check config.is_admin() always made (it now asks here)."""
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def open_path(path):
    os.startfile(path)


def reveal(path):
    import subprocess
    subprocess.Popen(["explorer.exe", "/select,", os.path.normpath(path)], creationflags=subprocess.CREATE_NO_WINDOW)


def open_url(url):
    import webbrowser
    webbrowser.open(url)


def language():
    from ... import i18n
    return i18n.windows_language()


def system_dark():
    from ... import winmgr
    light = winmgr.apps_light()
    return None if light is None else not light


def alert(title, text):
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, str(text), str(title), 0x10 | _TOPMOST)  # error icon, topmost
    except Exception:  # noqa: BLE001  nothing to show it on
        import sys
        print(f"{title}: {text}", file=sys.stderr)


def confirm(title, text):
    try:
        import ctypes
        # Yes/No with the question icon; 6 = IDYES
        return ctypes.windll.user32.MessageBoxW(None, str(text), str(title), 0x04 | 0x20 | _TOPMOST) == 6
    except Exception:  # noqa: BLE001
        return False
