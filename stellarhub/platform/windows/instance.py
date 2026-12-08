"""Windows: one StellarHub per session (base.instance): the named mutex (Local\\StellarHub.SingleInstance, its name from
stellarhub/instance.mutex_name()), held for the whole life of the process, and the session a process runs in. The code
StellarHub has always used, moved here unchanged; stellarhub/instance.py keeps its names (claim_single_instance,
mutex_exists, session_id) and hands them to these. Owner: WP-A."""
import ctypes
import os
import time

_MUTEX = None  # held for the whole life of the process


def _name():
    from ... import instance
    return instance.mutex_name()


def session_id(pid=None):
    """The Windows session a process runs in (this one by default); 0 when Windows does not say."""
    sid = ctypes.c_ulong(0)
    try:
        if ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid() if pid is None else int(pid), ctypes.byref(sid)):
            return sid.value
    except Exception:
        pass
    return 0


def exists():
    """True if another copy holds the single-instance mutex (an elevated copy's mutex can't be opened from a
    normal one: access denied also means it exists)."""
    k32 = ctypes.windll.kernel32
    k32.OpenMutexW.restype = ctypes.c_void_p
    h = k32.OpenMutexW(0x00100000, False, _name())  # SYNCHRONIZE
    err = k32.GetLastError()
    if h:
        k32.CloseHandle(ctypes.c_void_p(h))
        return True
    return err == 5


def claim(wait=0.0):
    """One StellarHub per Windows session, normal or elevated: a named mutex. True if this copy got it. With
    `wait` (a copy started by the scheduled task or relaunched as administrator) it keeps trying that many
    seconds, to give the previous copy time to exit."""
    global _MUTEX
    k32 = ctypes.windll.kernel32
    k32.CreateMutexW.restype = ctypes.c_void_p
    end = time.monotonic() + wait
    name = _name()
    while True:
        h = k32.CreateMutexW(None, False, name)
        err = k32.GetLastError()
        if h and err != 183:  # 183 = ERROR_ALREADY_EXISTS
            _MUTEX = h
            return True
        if h:
            k32.CloseHandle(ctypes.c_void_p(h))
        # no handle with error 5 = it exists but belongs to an elevated copy: also "already running"
        if time.monotonic() >= end:
            return False
        time.sleep(0.1)
