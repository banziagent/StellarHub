"""Linux: where an installed copy keeps things (base.paths): the XDG Base Directory folders, each with its standard
default when the variable is unset or not an absolute path (the specification says to ignore a relative one).
Owner: WP-A."""
import os

_DEFAULTS = {"XDG_CONFIG_HOME": (".config",), "XDG_DATA_HOME": (".local", "share"), "XDG_CACHE_HOME": (".cache",),
             "XDG_STATE_HOME": (".local", "state")}


def _xdg(var):
    v = os.environ.get(var) or ""
    if os.path.isabs(v):
        return v
    return os.path.join(os.path.expanduser("~"), *_DEFAULTS[var])


def data_dir():
    return os.path.join(_xdg("XDG_CONFIG_HOME"), "StellarHub")


def local_dir():
    return os.path.join(_xdg("XDG_CACHE_HOME"), "StellarHub")


def log_dir():
    return os.path.join(_xdg("XDG_STATE_HOME"), "StellarHub")


def machine_dir():
    return os.path.join(_xdg("XDG_DATA_HOME"), "StellarHub")


def lock_dir():
    """Where the single-instance lock file goes (posix/instance.py): $XDG_RUNTIME_DIR (per user, per login, removed
    at sign-out), else the cache folder."""
    v = os.environ.get("XDG_RUNTIME_DIR") or ""
    return v if os.path.isabs(v) and os.path.isdir(v) else local_dir()
