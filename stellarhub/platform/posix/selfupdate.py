"""macOS and Linux (shared): the parts of StellarHub's own updates that are the same on both (base.selfupdate): the
one-updater lock, starting a program detached with a clean environment, waiting for a process to end. Imports
nothing at module level that Windows lacks (the tests import every platform module everywhere)."""
import hashlib
import os
import subprocess
import sys
import time

FROZEN = bool(getattr(sys, "frozen", False))


class Refused(Exception):
    """An update step that did not go ahead; `why` is what state.json says ("apply", "signature", "admin", ...)."""

    def __init__(self, why, msg=""):
        super().__init__(msg or why)
        self.why = why


# What PyInstaller's bootloader puts in the environment for THIS program (its own library folder first in
# LD_LIBRARY_PATH, the _PYI_* markers) and what PySide6's runtime hook points into this program's folder: another
# StellarHub started from here (the updater, the new version) must set up its own, not inherit paths into a folder that
# is about to change (the old AppImage's mount, the old bundle).
_OURS = ("APPDIR", "APPIMAGE", "ARGV0", "OWD", "QTWEBENGINEPROCESS_PATH", "QT_PLUGIN_PATH", "QML2_IMPORT_PATH",
         "QTWEBENGINE_RESOURCES_PATH", "QTWEBENGINE_LOCALES_PATH")


def clean_env(env=None):
    env = dict(os.environ if env is None else env)
    for k in list(env):
        if k.startswith("_PYI_") or k in _OURS:
            env.pop(k)
    for k in ("LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH"):
        orig = env.pop(k + "_ORIG", None)
        if orig is not None:
            env[k] = orig
        elif FROZEN:
            env.pop(k, None)
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"  # (PyInstaller 6: a new instance, not a child of this one)
    return env


def spawn(argv):
    if not argv:
        return False
    try:
        subprocess.Popen([str(a) for a in argv], env=clean_env(), cwd=os.path.expanduser("~"), close_fds=True,
                         start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
        return True
    except OSError as e:
        print("[update] could not start", argv[0], e, flush=True)
        return False


def wait_pid(pid, seconds):
    try:
        import psutil
        psutil.Process(int(pid)).wait(timeout=seconds)
    except (ValueError, TypeError):
        return True
    except Exception as e:  # noqa: BLE001  NoSuchProcess (already gone) is the usual case
        return type(e).__name__ != "TimeoutExpired"
    return True


def lock(folder, wait, cancelled):
    import fcntl
    try:
        fh = open(os.path.join(folder, "updater.lock"), "a+b")
    except OSError:
        return True
    end = time.monotonic() + wait
    while True:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fh
        except OSError:
            if time.monotonic() > end or cancelled():
                fh.close()
                return None
            time.sleep(.5)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def writable(folder):
    """Can this user make and replace files in `folder`? (os.access answers False on a read-only volume too.)"""
    return bool(folder) and os.path.isdir(folder) and os.access(folder, os.W_OK | os.X_OK)


def under(path, root):
    path, root = os.path.realpath(path), os.path.realpath(root)
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)
