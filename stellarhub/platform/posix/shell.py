"""macOS and Linux (shared): the desktop around the app (base.shell). What both do the same way, plus the helpers the
two systems' modules use: start a program without waiting for it, and run a short command for its output, both quiet
and never raising because the program is missing. Owner: WP-A."""
import os
import shutil
import subprocess
import sys

from ... import i18n

_URL_SCHEMES = ("http://", "https://", "mailto:", "file://")


def which(name):
    """The full path of a program on PATH, or None (shutil.which: the tests replace it)."""
    try:
        return shutil.which(name)
    except Exception:  # noqa: BLE001
        return None


def spawn(argv):
    """Start a program and return at once (never waits, never shows its output). OSError when it cannot be started;
    FileNotFoundError when the program is not there."""
    exe = which(argv[0]) if not os.path.isabs(argv[0]) else argv[0]
    if not exe:
        raise FileNotFoundError(2, "not found", argv[0])
    subprocess.Popen([exe, *argv[1:]], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, close_fds=True, start_new_session=True)


def _stdin(text):
    """subprocess.run's arguments for what the program reads: `text`, or nothing at all."""
    return {"input": text} if text is not None else {"stdin": subprocess.DEVNULL}


def output(argv, timeout=3.0, stdin_text=None):
    """The text a short command prints, or None when it is missing, fails or takes too long. stdin_text: what it
    reads (a script given to osascript on its standard input)."""
    exe = which(argv[0]) if not os.path.isabs(argv[0]) else argv[0]
    if not exe:
        return None
    try:
        r = subprocess.run([exe, *argv[1:]], capture_output=True, text=True, timeout=timeout, **_stdin(stdin_text))
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    if r.returncode != 0:
        return None
    return r.stdout


def run_ok(argv, timeout=None, stdin_text=None):
    """Run a command to its end (a dialog box: the user's answer); (started, exit code). Never raises."""
    exe = which(argv[0]) if not os.path.isabs(argv[0]) else argv[0]
    if not exe:
        return False, None
    try:
        r = subprocess.run([exe, *argv[1:]], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout,
                           text=True, **_stdin(stdin_text))
        return True, r.returncode
    except (OSError, subprocess.SubprocessError, ValueError):
        return False, None


def is_url(target):
    return isinstance(target, str) and target.lower().startswith(_URL_SCHEMES)


def is_admin():
    try:
        return os.geteuid() == 0
    except AttributeError:
        return False


def open_url(url):
    import webbrowser
    webbrowser.open(url)


def language_from(*values):
    """The language StellarHub has for locale values in order of precedence (LANGUAGE, LC_ALL, LC_MESSAGES, LANG: the
    first one that is set decides; LANGUAGE may list several, "fr:en"), from strings like "es_ES.UTF-8", "pt-BR",
    "zh_Hans"; "en" when the deciding value names none StellarHub has."""
    for v in values:
        parts = [p.strip() for p in str(v or "").split(":") if p.strip()]
        codes = [p.replace("-", "_").split("_")[0].split(".")[0].split("@")[0].lower() for p in parts]
        codes = [c for c in codes if c and c not in ("c", "posix")]
        if not codes:
            continue   # unset, or the "C" locale: the next variable decides
        for c in codes:
            if c in i18n.CODES:
                return c
        return "en"
    return "en"


def stderr_alert(title, text):
    try:
        print(f"{title}: {text}", file=sys.stderr, flush=True)
    except Exception:  # noqa: BLE001  (no stderr at all)
        pass


__all__ = ['is_admin', 'open_url']
