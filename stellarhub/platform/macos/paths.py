"""macOS: where an installed copy keeps things (base.paths): Apple's folders for an app in the user's Library.
Owner: WP-A."""
import os


def _library(*parts):
    return os.path.join(os.path.expanduser("~"), "Library", *parts)


def data_dir():
    return _library("Application Support", "StellarHub")


def local_dir():
    return _library("Caches", "StellarHub")


def log_dir():
    return _library("Logs", "StellarHub")


def machine_dir():
    # no machine-wide folder an ordinary user can write: the backups that belong to this Mac stay with the user's data
    return data_dir()


def lock_dir():
    """Where the single-instance lock file goes (posix/instance.py): the cache folder."""
    return local_dir()
