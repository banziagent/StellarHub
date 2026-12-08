"""Windows' "a device came or went" for the pages (3.1).

A page cannot see a USB drive, a monitor or a sound card being plugged in or out (WebView2 only tells it about
cameras and microphones). Windows sends every top-level window WM_DEVICECHANGE (and WM_DISPLAYCHANGE for the
monitors), so a hidden window of our own on its own thread listens, waits for the burst to settle (one plug sends
several messages) and calls back once with what changed: 'devices' (something was added or removed, a volume
included), 'volume' (a drive letter came or went) and/or 'display'. It costs nothing while nothing changes: the
thread sleeps in GetMessage. The modules decide what is worth reading again (cheap lists at once, slow ones on a
button or when they are shown).

macOS and Linux (4.0.0) have no such message for a program: a thread looks every POLL_S seconds at the mounted volumes
(psutil) and, on Linux, at the USB devices (/sys/bus/usb/devices), and tells the same names through the same Settler.
The window's types (WINFUNCTYPE) are made the first time the Windows watcher starts, so this module imports anywhere."""
import ctypes
import os
import threading
import time
from ctypes import wintypes

WM_DEVICECHANGE = 0x0219
WM_DISPLAYCHANGE = 0x007E
DBT_DEVNODES_CHANGED = 0x0007
DBT_DEVICEARRIVAL = 0x8000
DBT_DEVICEREMOVECOMPLETE = 0x8004
DBT_DEVTYP_VOLUME = 0x0002
SETTLE_S = 1.2

POLL_S = 3.0      # macOS / Linux: how often the volumes and USB devices are looked at
USB_DIR = "/sys/bus/usb/devices"

LRESULT = ctypes.c_ssize_t
_WIN_TYPES = []


def _win_types():
    """(WNDPROC, WNDCLASSW), made once: WINFUNCTYPE exists on Windows only."""
    if not _WIN_TYPES:
        wndproc = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

        class WNDCLASSW(ctypes.Structure):
            _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", wndproc), ("cbClsExtra", ctypes.c_int),
                        ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                        ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                        ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR)]
        _WIN_TYPES.extend((wndproc, WNDCLASSW))
    return _WIN_TYPES


class DEV_BROADCAST_HDR(ctypes.Structure):
    _fields_ = [("dbch_size", wintypes.DWORD), ("dbch_devicetype", wintypes.DWORD), ("dbch_reserved", wintypes.DWORD)]


class Settler:
    """Collects what changed and calls back once, SETTLE_S after the last message of a burst."""
    def __init__(self, on_change, settle=SETTLE_S):
        self.on_change, self.settle = on_change, settle
        self._what, self._timer, self._lock = set(), None, threading.Lock()

    def add(self, *what):
        with self._lock:
            self._what.update(what)
            if self._timer:
                self._timer.cancel()
            self._timer = threading.Timer(self.settle, self._fire)
            self._timer.daemon = True
            self._timer.start()

    def _fire(self):
        with self._lock:
            what, self._what, self._timer = sorted(self._what), set(), None
        if what:
            try:
                self.on_change(what)
            except Exception as e:
                print("devwatch:", e)


def classify(msg, wparam, lparam):
    """What a window message says changed, as a tuple of names (empty: nothing to tell)."""
    if msg == WM_DISPLAYCHANGE:
        return ("display",)
    if msg != WM_DEVICECHANGE:
        return ()
    if wparam == DBT_DEVNODES_CHANGED:
        return ("devices",)
    if wparam in (DBT_DEVICEARRIVAL, DBT_DEVICEREMOVECOMPLETE):
        try:
            kind = ctypes.cast(lparam, ctypes.POINTER(DEV_BROADCAST_HDR)).contents.dbch_devicetype if lparam else 0
        except (ValueError, OSError):
            kind = 0
        return ("devices", "volume") if kind == DBT_DEVTYP_VOLUME else ("devices",)
    return ()


_started = []


CLASS = "StellarHubDeviceWatch"  # (a test uses its own, so it never talks to another copy's window)


def snapshot():
    """(mounted volumes, USB devices) now, for the watcher without window messages; either is empty when unknown."""
    try:
        import psutil
        vols = frozenset(p.mountpoint for p in psutil.disk_partitions(all=False))
    except Exception:  # noqa: BLE001
        vols = frozenset()
    try:
        usb = frozenset(os.listdir(USB_DIR))
    except OSError:
        usb = frozenset()
    return vols, usb


def changes(before, after):
    """The names a change between two snapshots means (classify() for the watcher without window messages)."""
    if before[0] != after[0]:
        return ("devices", "volume")
    if before[1] != after[1]:
        return ("devices",)
    return ()


def _poll(settler, every):
    prev = snapshot()
    while True:
        time.sleep(every)
        try:
            cur = snapshot()
            what = changes(prev, cur)
            prev = cur
            if what:
                settler.add(*what)
        except Exception as e:  # noqa: BLE001  one bad look never ends the watcher
            print("devwatch:", e)


def start(on_change):
    """Start listening (once per process). on_change(list of names) runs on a timer thread."""
    if _started:
        return _started[0]
    settler = Settler(on_change)
    if getattr(ctypes, "WINFUNCTYPE", None) is None:   # macOS, Linux: no window messages for this; look every POLL_S
        t = threading.Thread(target=_poll, args=(settler, POLL_S), daemon=True, name="devwatch")
        t.start()
        _started.append((t, None, settler))
        return _started[0]
    WNDPROC, WNDCLASSW = _win_types()
    u32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
    u32.DefWindowProcW.restype = LRESULT
    u32.DefWindowProcW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    u32.CreateWindowExW.restype = wintypes.HWND

    def proc(hwnd, msg, wparam, lparam):
        what = classify(msg, wparam, lparam)
        if what:
            settler.add(*what)
            if msg == WM_DEVICECHANGE:
                return 1  # TRUE: never refuse a device query
        return u32.DefWindowProcW(hwnd, msg, wparam, lparam)
    cb = WNDPROC(proc)

    def run():
        try:
            hinst = k32.GetModuleHandleW(None)
            wc = WNDCLASSW(lpfnWndProc=cb, hInstance=hinst, lpszClassName=CLASS)
            u32.RegisterClassW(ctypes.byref(wc))
            # a real top-level window (never shown, no taskbar button): message-only windows get no broadcasts
            hwnd = u32.CreateWindowExW(0x80, CLASS, "StellarHub device watch", 0, 0, 0, 0, 0,
                                       None, None, hinst, None)  # WS_EX_TOOLWINDOW
            if not hwnd:
                print("devwatch: no window")
                return
            msg = wintypes.MSG()
            while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                u32.TranslateMessage(ctypes.byref(msg))
                u32.DispatchMessageW(ctypes.byref(msg))
        except Exception as e:
            print("devwatch:", e)
    t = threading.Thread(target=run, daemon=True, name="devwatch")
    t.start()
    _started.append((t, cb, settler))
    return _started[0]
