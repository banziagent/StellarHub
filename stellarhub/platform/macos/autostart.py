"""macOS: open at login, in the menu bar (base.autostart): a LaunchAgent of the user,
~/Library/LaunchAgents/io.github.estebanarosemena.stellarhub.plist (RunAtLoad, ProgramArguments [exe, ..., --tray]).
macOS 13+ tells the user "a background item was added": that is expected. launchd reads the file at the next login;
nothing is loaded now (the app is running already). The command is the same text as on Windows ('"<exe>" --tray'),
kept as ProgramArguments (no shell between). Owner: WP-A."""
import os
import shlex

LABEL = "io.github.estebanarosemena.stellarhub"
_UNREAD = object()


def plist_path():
    return os.path.join(os.path.expanduser("~"), "Library", "LaunchAgents", LABEL + ".plist")


def command():
    from ... import autostart
    return autostart.command()


def program_of(value):
    from ... import autostart
    return autostart.program_of(value)


def argv_of(cmd):
    """The command's program and arguments ('"/A b/StellarHub" --tray' -> ["/A b/StellarHub", "--tray"])."""
    return shlex.split(cmd or "")


def command_of(argv):
    """The command text of ProgramArguments, in command()'s form: the program and any path quoted, switches bare."""
    if not argv:
        return None
    return " ".join(a if a.startswith("--") else f'"{a}"' for a in argv)


def current():
    """The command the LaunchAgent starts, None when there is none (or it is disabled, or unreadable)."""
    import plistlib
    try:
        with open(plist_path(), "rb") as fh:
            d = plistlib.load(fh)
    except Exception:  # noqa: BLE001  (missing, unreadable, not a plist)
        return None
    if not isinstance(d, dict) or d.get("Disabled") is True:
        return None
    args = d.get("ProgramArguments")
    if not isinstance(args, list) or not args or not all(isinstance(a, str) for a in args):
        prog = d.get("Program")
        return command_of([prog]) if isinstance(prog, str) else None
    return command_of(args)


def plist_for(cmd):
    return {"Label": LABEL, "ProgramArguments": argv_of(cmd), "RunAtLoad": True, "ProcessType": "Interactive",
            "LimitLoadToSessionType": "Aqua"}


def write(on, *, now=_UNREAD):
    """Adds or removes the LaunchAgent; one already as asked is not written again. OSError when it cannot be."""
    cur = current() if now is _UNREAD else now
    if (cur == command()) if on else (cur is None):
        return
    path = plist_path()
    if not on:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        return
    import plistlib
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "wb") as fh:
        plistlib.dump(plist_for(command()), fh)
    os.replace(tmp, path)


def remove_if_ours():
    """The uninstaller: drops the LaunchAgent when it starts this copy."""
    import sys
    cur = current()
    if cur and os.path.normcase(sys.executable) in os.path.normcase(cur):
        write(False, now=cur)
