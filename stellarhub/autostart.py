"""The "open with Windows" entry (HKCU Run key), written only when the user turns the setting on (Settings, the
installer's option) and removed when it is turned off.

A start never writes it on its own (issue #40: a new program that puts its own Run entry in place at every start, or
back after something removed it, is what Defender's Behavior:Win32/Persistence.A!ml and other behaviour engines
match): an entry that is already right is left alone, a missing one is not made again (the setting is turned off
instead, so the switch says the truth), and only an entry that still starts a StellarHub that is no longer there (the
program was moved) is pointed at this copy."""
import os
import sys

from . import config, settings

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE = "StellarHub"


def command():
    exe, args = config.launch_cmd("--tray")
    return f'"{exe}" {args}'


def current():
    """The entry as it is now, or None when there is none."""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as k:
            v = winreg.QueryValueEx(k, VALUE)[0]
            return v if isinstance(v, str) else None
    except OSError:
        return None


def write(on):
    """Adds or removes the entry; an entry that is already as asked is not written again. OSError when the registry
    refuses."""
    cur = current()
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


def set_enabled(on):
    """Open with Windows (minimized to the tray). The portable version never adds itself: a USB drive is not
    always there."""
    if config.PORTABLE and on:
        return False
    try:
        write(on)
        return True
    except OSError:
        return False


def program_of(value):
    """The program a Run value starts: the quoted first part, or everything before the first switch."""
    v = (value or "").strip()
    if v.startswith('"'):
        return v[1:].split('"', 1)[0]
    return v.split(" --", 1)[0].strip()


def sync():
    """At start, with "open with Windows" on: nothing to do when the entry is there and opens a program that exists
    (this copy, or another one the user turned it on in last). An entry whose StellarHub is gone (the program was
    moved) is pointed at this copy. A missing one is never made again: someone removed it (Task Manager's Disable
    keeps it; a cleaner, an antivirus or the user's own tools don't), so the setting is turned off and the switch
    shows it. Returns what it did: None, "repointed" or "off"."""
    if config.PORTABLE or not settings.read().get("startWithWindows"):
        return None
    cur = current()
    if cur is None:
        print("[autostart] the Run entry is gone (removed outside StellarHub): the setting is turned off, the entry "
              "is not made again", flush=True)
        try:
            settings.update({"startWithWindows": False})
        except OSError:
            pass
        return "off"
    if cur == command():
        return None
    prog = program_of(cur)
    if os.path.basename(prog).lower() not in ("stellarhub.exe", "python.exe", "pythonw.exe") or os.path.exists(prog):
        return None   # a copy that is still there (or not ours at all): left as it is
    try:
        write(True)
        return "repointed"
    except OSError:
        return None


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
