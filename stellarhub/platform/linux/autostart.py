"""Linux: open at login, in the tray (base.autostart): an XDG autostart entry, $XDG_CONFIG_HOME/autostart/
stellarhub.desktop (Exec="<exe>" --tray), which GNOME, KDE, Xfce, Cinnamon and MATE start at login. An entry the user
turned off in the desktop's own settings (Hidden=true, X-GNOME-Autostart-enabled=false) reads as none. The command is
the same text as on Windows ('"<exe>" --tray'); in the file it is escaped as the Desktop Entry spec asks. Owner: WP-A."""
import os

NAME = "stellarhub.desktop"
_UNREAD = object()


def desktop_path():
    from . import paths
    return os.path.join(os.path.dirname(paths.data_dir()), "autostart", NAME)   # $XDG_CONFIG_HOME/autostart


def command():
    from ... import autostart
    return autostart.command()


def program_of(value):
    from ... import autostart
    return autostart.program_of(value)


def exec_of(cmd):
    """The Exec= value of a command: inside the quotes \\ " ` $ are escaped with a backslash, and every % is doubled
    (Desktop Entry spec, "The Exec key")."""
    out, quoted = [], False
    for ch in cmd:
        if ch == '"':
            quoted = not quoted
            out.append(ch)
        elif quoted and ch in '\\`$':
            out.append("\\" + ch)
        elif ch == "%":
            out.append("%%")
        else:
            out.append(ch)
    return "".join(out).replace("\\", "\\\\")   # the value itself is a string: its backslashes are escaped again


def command_of(exec_value):
    """exec_of() read back."""
    v = exec_value.replace("\\\\", "\\").replace("%%", "%")
    out, i, quoted = [], 0, False
    while i < len(v):
        ch = v[i]
        if ch == '"':
            quoted = not quoted
        elif ch == "\\" and quoted and i + 1 < len(v) and v[i + 1] in '"\\`$':
            i += 1
            ch = v[i]
        out.append(ch)
        i += 1
    return "".join(out)


def _read():
    """The [Desktop Entry] keys of the file, {} when there is none."""
    keys, section = {}, None
    try:
        with open(desktop_path(), encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line.startswith("["):
                    section = line
                elif section == "[Desktop Entry]" and "=" in line and not line.startswith("#"):
                    k, v = line.split("=", 1)
                    keys.setdefault(k.strip(), v.strip())
    except (OSError, UnicodeDecodeError):
        return {}
    return keys


def current():
    keys = _read()
    if not keys.get("Exec"):
        return None
    if keys.get("Hidden", "").lower() == "true" or keys.get("X-GNOME-Autostart-enabled", "").lower() == "false":
        return None
    return command_of(keys["Exec"])


def entry_for(cmd):
    return ("[Desktop Entry]\n"
            "Type=Application\n"
            "Name=StellarHub\n"
            "Comment=StellarHub in the tray\n"
            f"Exec={exec_of(cmd)}\n"
            "Icon=stellarhub\n"
            "Terminal=false\n"
            "X-GNOME-Autostart-enabled=true\n")


def write(on, *, now=_UNREAD):
    """Adds or removes the autostart entry; one already as asked is not written again. OSError when it cannot be."""
    cur = current() if now is _UNREAD else now
    if (cur == command()) if on else (cur is None):
        return
    path = desktop_path()
    if not on:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(entry_for(command()))
    os.replace(tmp, path)


def remove_if_ours():
    """The uninstaller: drops the entry when it starts this copy."""
    import sys
    cur = current()
    if cur and os.path.normcase(sys.executable) in os.path.normcase(cur):
        write(False, now=cur)
