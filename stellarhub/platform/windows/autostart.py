"""Windows: "Open with Windows" (base.autostart), the StellarHub value of HKCU\\...\\Run. The registry code that
stellarhub/autostart.py always had, moved here unchanged; stellarhub/autostart.py keeps the rules (never written on its
own, sync(), the portable copy) and asks this module. command() and program_of() are that module's (plain text, no
registry), so the two never call each other in a circle. Owner: WP-A."""
import os
import sys

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE = "StellarHub"
_UNREAD = object()


def command():
    from ... import autostart
    return autostart.command()


def program_of(value):
    from ... import autostart
    return autostart.program_of(value)


def current():
    """The entry as it is now, or None when there is none."""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as k:
            v = winreg.QueryValueEx(k, VALUE)[0]
            return v if isinstance(v, str) else None
    except OSError:
        return None


def write(on, *, now=_UNREAD):
    """Adds or removes the entry; an entry that is already as asked is not written again. OSError when the registry
    refuses. now: the entry as the caller has just read it (stellarhub/autostart.write), so it is not read twice."""
    cur = current() if now is _UNREAD else now
    if (cur == command()) if on else (cur is None):
        return
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, VALUE, 0, winreg.REG_SZ, command())
        else:
            try:
                winreg.DeleteValue(k, VALUE)
            except FileNotFoundError:
                pass


def remove_if_ours():
    """The uninstaller: drops the entry when it points at this copy."""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as k:
            cur = winreg.QueryValueEx(k, VALUE)[0]
            if os.path.normcase(sys.executable) in os.path.normcase(cur):
                winreg.DeleteValue(k, VALUE)
    except OSError:
        pass
