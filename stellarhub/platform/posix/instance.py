"""macOS and Linux (shared): one StellarHub per session (base.instance). An exclusive fcntl.flock on a lock file, held
open for the life of the process (the system lets it go when the process ends, even when it is killed). Where the file
is: lock_dir() of the system's module (macOS: ~/Library/Caches/StellarHub; Linux: $XDG_RUNTIME_DIR, which is per
user and per login, else the cache folder). An isolated test copy (STELLARHUB_ISOLATED=1) has a lock of its own, named
like its mutex on Windows (stellarhub/instance.lock_suffix()). Owner: WP-A."""
import os
import time

_held = {}  # path -> the open file whose lock this process holds (never closed: it is the lock)


def _lock_dir():
    from ... import platform
    try:
        return platform.get("paths").lock_dir()
    except Exception:  # noqa: BLE001  a folder that cannot be found still leaves the temp folder
        import tempfile
        return tempfile.gettempdir()


def lock_path():
    """The lock file of this session (and of this test copy)."""
    from ... import instance
    return os.path.join(_lock_dir(), "stellarhub" + instance.lock_suffix() + ".lock")


def _try(path):
    """(fd, busy): an open file with the lock taken, or (None, True) when another process holds it, or (None, False)
    when the file cannot be made or opened at all."""
    import fcntl
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        fd = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_CLOEXEC", 0), 0o600)
    except OSError:
        return None, False
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None, True
    return fd, False


def claim(wait=0.0):
    """True if this process now holds the lock (also when it already did); keeps trying `wait` seconds."""
    path = lock_path()
    if path in _held:
        return True
    end = time.monotonic() + (wait or 0)
    while True:
        fd, _busy = _try(path)
        if fd is not None:
            try:
                os.ftruncate(fd, 0)
                os.write(fd, str(os.getpid()).encode())
            except OSError:
                pass
            _held[path] = fd
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(0.1)


def exists():
    """Another process holds the lock now. This process holding it does not count. (A free lock is taken for an
    instant to find out, and let go at once.)"""
    path = lock_path()
    if path in _held:
        return False
    if not os.path.exists(path):
        return False
    fd, busy = _try(path)
    if fd is None:
        return busy  # (a file that cannot be opened at all is not taken for a running copy)
    os.close(fd)  # closing lets the lock go
    return False


def session_id(pid=None):
    """Who the process belongs to, as the single instance needs it: its user (the real uid), so each user signed in
    on the machine gets their own StellarHub and port, while every terminal and launcher of one user finds the same
    running copy (os.getsid() differs between two terminals of the same login: a second copy started from another
    terminal then looked for the first on another port). 0 when unknown, and for root."""
    try:
        if pid is None or int(pid) == os.getpid():
            return int(os.getuid())
        import psutil
        return int(psutil.Process(int(pid)).uids().real)
    except Exception:  # noqa: BLE001  (no such process, no access: "the system does not say")
        return 0


__all__ = ['claim', 'exists', 'session_id']
