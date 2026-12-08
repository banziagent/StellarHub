"""macOS: the desktop around the app (base.shell): Finder through `open`, the user's language and appearance from the
global preferences, alerts through osascript. Nothing here raises because a tool is missing. Owner: WP-A."""
import os

from ..posix.shell import is_admin, open_url  # noqa: F401  (shared with the other POSIX system)
from ..posix import shell as _px

_GLOBAL_PREFS = os.path.join("~", "Library", "Preferences", ".GlobalPreferences.plist")


def open_path(path):
    """Open a file or folder (or a URL) with its default app: /usr/bin/open."""
    if not _px.is_url(path) and not os.path.exists(path):
        raise FileNotFoundError(2, "No such file or folder", path)
    _px.spawn(["open", path])


def reveal(path):
    """Show `path` selected in a Finder window (open -R)."""
    if not os.path.exists(path):
        raise FileNotFoundError(2, "No such file or folder", path)
    _px.spawn(["open", "-R", path])


def _global_prefs():
    """The user's global preferences (the file cfprefsd writes; a few seconds behind a change at most), or {}."""
    try:
        import plistlib
        with open(os.path.expanduser(_GLOBAL_PREFS), "rb") as fh:
            d = plistlib.load(fh)
        return d if isinstance(d, dict) else {}
    except Exception:  # noqa: BLE001  (missing, unreadable, another format)
        return {}


def _apple_languages():
    langs = _global_prefs().get("AppleLanguages")
    if isinstance(langs, list) and langs:
        return [str(x) for x in langs]
    out = _px.output(["defaults", "read", "-g", "AppleLanguages"])   # ( "es-ES", "en-US" )
    if out:
        return [x.strip().strip('",') for x in out.strip().strip("()").split("\n") if x.strip().strip('",')]
    return []


def language():
    """The first language of System Settings > General > Language & Region that StellarHub has (the user's first
    choice decides: English when StellarHub does not have it); the locale variables when it cannot be read."""
    langs = _apple_languages()
    if langs:
        return _px.language_from(":".join(langs))
    e = os.environ
    return _px.language_from(e.get("LANGUAGE"), e.get("LC_ALL"), e.get("LC_MESSAGES"), e.get("LANG"))


def system_dark():
    """True in Dark appearance, False in Light (also "Auto" says which one is showing now), None when unknown."""
    if _px.which("defaults"):
        import subprocess
        try:
            r = subprocess.run(["defaults", "read", "-g", "AppleInterfaceStyle"], stdin=subprocess.DEVNULL,
                               capture_output=True, text=True, timeout=3)
            return r.returncode == 0 and r.stdout.strip().lower() == "dark"   # (the key is absent in Light)
        except (OSError, subprocess.SubprocessError):
            pass
    prefs = _global_prefs()
    if not prefs:
        return None
    return str(prefs.get("AppleInterfaceStyle") or "").lower() == "dark"


# AppleScript gets the texts as arguments (item n of argv), never pasted into the script: nothing to escape
_ALERT = ("on run argv", "display alert (item 1 of argv) message (item 2 of argv) as critical", "end run")
_CONFIRM = ("on run argv",
            "display dialog (item 2 of argv) with title (item 1 of argv) buttons {item 4 of argv, item 3 of argv} "
            "default button (item 3 of argv) with icon caution",
            "return button returned of result", "end run")


def _osascript(lines, *args, capture=False):
    """Run an AppleScript given on osascript's standard input ("-"), `args` as its argv."""
    argv = ["osascript", "-", *[str(a) for a in args]]
    script = "\n".join(lines) + "\n"
    if capture:
        return _px.output(argv, timeout=None, stdin_text=script)
    return _px.run_ok(argv, stdin_text=script)[0]


def alert(title, text):
    """A modal error alert (osascript); stderr when it cannot be shown. Never raises."""
    try:
        if _osascript(_ALERT, title, text):
            return
    except Exception:  # noqa: BLE001
        pass
    _px.stderr_alert(title, text)


def confirm(title, text):
    """A Yes/No question; True only for Yes, False when it cannot be shown."""
    try:
        from ... import i18n
        yes, no = i18n.tc("dialog", "Yes"), i18n.tc("dialog", "No")  # (platform-app.json)
        out = _osascript(_CONFIRM, title, text, yes, no, capture=True)
        return bool(out) and out.strip() == yes
    except Exception:  # noqa: BLE001
        return False
