"""macOS: files and drives for the Storage Checker (base.fs). The drives and the listing are the shared POSIX ones;
the bin is the macOS Trash:

  - NSFileManager trashItemAtURL (pyobjc, which pywebview's Cocoa backend brings): the item moves into the Trash of
    its own volume (~/.Trash, or /Volumes/X/.Trashes/<uid>) and the system tells where it went;
  - without pyobjc, Finder (osascript `tell application "Finder" to delete`), which may ask once for permission to
    control Finder. Finder's own Put Back works for what it trashed.

restore() puts back what THIS run of StellarHub sent there (the place each item went is remembered in memory, the
Undo of the Storage Checker): macOS keeps its Put Back records in the Trash's private .DS_Store, which no public API
reads. Nothing is ever deleted for good: when neither way works, trash() answers False and the item stays. Owner: WP-B."""
import os
import subprocess
import threading

from ..posix.fs import drives, scandir, can_recycle, drive_type, mount_of, mounts_inside  # noqa: F401  (shared with Linux)

_where = {}          # original path -> [place in the Trash, ...] (latest last), this run only
_lock = threading.Lock()


def _nsfilemanager(path):
    """(handled, place in the Trash or None): handled False when pyobjc is not there."""
    try:
        from Foundation import NSFileManager, NSURL  # pyobjc (pywebview's Cocoa backend depends on it)
    except Exception:  # noqa: BLE001
        return False, None
    url = NSURL.fileURLWithPath_(path)
    ok, result, _err = NSFileManager.defaultManager().trashItemAtURL_resultingItemURL_error_(url, None, None)
    if not ok:
        return True, None
    return True, (str(result.path()) if result is not None else "")


def _finder(path):
    """Finder's delete (to the Trash); the place it went is not told."""
    esc = path.replace("\\", "\\\\").replace('"', '\\"')
    try:
        # the script on stdin, not after -e (test_av_behaviour keeps such switches out of every command line)
        r = subprocess.run(["osascript"], input=f'tell application "Finder" to delete (POSIX file "{esc}")'.encode("utf-8"),
                           capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0


def trash(path):
    """base.fs.trash."""
    path = os.path.abspath(path)
    if not os.path.lexists(path):
        return False
    handled, place = _nsfilemanager(path)
    if not handled:
        if not _finder(path):
            return False
        place = _guess(path)
    if os.path.lexists(path):
        return False
    if place:
        with _lock:
            _where.setdefault(os.path.normpath(path), []).append(place)
    return True


def _guess(path):
    """Where Finder put it: the newest item of that name in the user's Trash (None when not found)."""
    trash_dir = os.path.join(os.path.expanduser("~"), ".Trash")
    base = os.path.basename(path)
    stem, ext = os.path.splitext(base)
    best = None
    try:
        for n in os.listdir(trash_dir):
            if n == base or (n.startswith(stem + " ") and n.endswith(ext)):
                p = os.path.join(trash_dir, n)
                t = os.lstat(p).st_ctime
                if best is None or t > best[0]:
                    best = (t, p)
    except OSError:
        return None
    return best[1] if best else None


def restore(path):
    """base.fs.restore: the latest item this run sent to the Trash from `path` goes back (renamed back)."""
    path = os.path.normpath(os.path.abspath(path))
    with _lock:
        places = list(_where.get(path) or [])
    if not places or os.path.lexists(path):
        return False
    place = places[-1]
    if not os.path.lexists(place):
        return False
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        os.rename(place, path)
    except OSError:
        return False
    with _lock:
        left = _where.get(path) or []
        if place in left:
            left.remove(place)
        if not left:
            _where.pop(path, None)
    return True
