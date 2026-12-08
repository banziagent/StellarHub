"""The "open with Windows" entry (HKCU Run key), written only when the user turns the setting on (Settings, the
installer's option) and removed when it is turned off.

A start never writes it on its own (issue #40: a new program that puts its own Run entry in place at every start, or
back after something removed it, is what Defender's Behavior:Win32/Persistence.A!ml and other behaviour engines
match): an entry that is already right is left alone, a missing one is not made again (the setting is turned off
instead, so the switch says the truth), and only an entry that still starts a StellarHub that is no longer there (the
program was moved) is pointed at this copy.

The entry itself is the platform's (stellarhub/platform/<os>/autostart.py): the Run value on Windows (the code that
was here), a LaunchAgent on macOS, an XDG autostart .desktop file on Linux. The rules above are the same everywhere."""
import os

from . import config, settings

# the programs an entry that starts StellarHub runs: the exe (Windows; macOS's bundle executable and the Linux build are
# named StellarHub), or Python with run.py from source
OURS = ("stellarhub.exe", "python.exe", "pythonw.exe", "stellarhub", "python", "python3")


def _layer():
    from .platform import get
    return get("autostart")


def command():
    exe, args = config.launch_cmd("--tray")
    return f'"{exe}" {args}'


def current():
    """The entry as it is now, or None when there is none."""
    return _layer().current()


def write(on):
    """Adds or removes the entry; an entry that is already as asked is not written again. OSError when the system
    refuses."""
    _layer().write(on, now=current())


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
    if os.path.basename(prog).lower() not in OURS or os.path.exists(prog):
        return None   # a copy that is still there (or not ours at all): left as it is
    try:
        write(True)
        return "repointed"
    except OSError:
        return None


def remove_if_ours():
    """The uninstaller: drops the entry when it points at this copy."""
    try:
        _layer().remove_if_ours()
    except OSError:
        pass
