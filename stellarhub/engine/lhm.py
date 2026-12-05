"""The processor's own temperature with no other app open: LibreHardwareMonitorLib (stellarhub/vendor/lhm, MPL-2.0)
through PawnIO, a signed kernel driver by namazso (pendientes #21).

Windows has no API for the processor's sensors, and StellarHub ships no driver of its own. PawnIO is installed by the
user, from its own winget package, only after a click and a clear confirmation (install below, never on its own: no
self-persistence, issue #40). When it is installed and running and StellarHub runs as administrator, this module
loads LibreHardwareMonitorLib (the .NET Framework build, for the runtime pythonnet already uses here), opens only its
CPU and motherboard groups and reads them on the telemetry's slow thread, at its usual 2 s.

- Lazy: nothing is imported or loaded until engine/sensors.py has asked every cheaper source (ACPI, HWiNFO, Core Temp,
  LibreHardwareMonitor's WMI, AMD's driver) and none answered. Without administrator rights or without PawnIO it
  stops at a registry / service check (read-only, kept 10 s), never loading .NET for it.
- One Computer instance for the session; closed when the telemetry stops (quit) or when PawnIO goes away.
- Anything LibreHardwareMonitorLib throws is caught: no reading, a line in the log, another try in 10 minutes. A
  processor it has no temperature sensor for is not asked again this session.
- The library talks only to \\\\?\\GLOBALROOT\\Device\\PawnIO; it contains no WinRing0 (tests/test_lhm.py checks the
  shipped DLL's bytes and hash).
"""
import ctypes
import os
import sys
import threading
import time
import winreg
from ctypes import wintypes as wt

EXPORTS = {"status"}
JOBS = {"install"}

WINGET_ID = "namazso.PawnIO"
PAGE = "https://pawnio.eu/"
SERVICE = "PawnIO"
DLL = "LibreHardwareMonitorLib.dll"
SOURCE = "PawnIO"        # the name the interface shows: "from PawnIO"
MAINBOARD = True         # the motherboard group too: the processor fan, when the board names it
PROBE_S = 10.0           # how long the driver's state is kept
RETRY_S = 600.0          # after LibreHardwareMonitorLib failed

_ok = lambda c: c is not None and 15 < c < 125  # noqa: E731  (a plausible processor temperature, as sensors.py)


def vendor_dir():
    """stellarhub/vendor/lhm: in the source tree, or in the installed app's folder (PyInstaller's _MEIPASS)."""
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(base, "stellarhub", "vendor", "lhm")


def elevated():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


# ---------------------------------------------------------------- PawnIO: installed? running? (read-only)
_adv = ctypes.WinDLL("advapi32", use_last_error=True)
_adv.OpenSCManagerW.restype = wt.HANDLE
_adv.OpenSCManagerW.argtypes = [wt.LPCWSTR, wt.LPCWSTR, wt.DWORD]
_adv.OpenServiceW.restype = wt.HANDLE
_adv.OpenServiceW.argtypes = [wt.HANDLE, wt.LPCWSTR, wt.DWORD]
_adv.QueryServiceStatus.argtypes = [wt.HANDLE, ctypes.c_void_p]
_adv.CloseServiceHandle.argtypes = [wt.HANDLE]
SC_MANAGER_CONNECT, SERVICE_QUERY_STATUS, SERVICE_RUNNING = 0x0001, 0x0004, 4


def _service_state(name=SERVICE):
    """The driver service's state (4 = running), or None when there is no such service. Only asks the Service
    Control Manager for its status: nothing is started or changed."""
    scm = _adv.OpenSCManagerW(None, None, SC_MANAGER_CONNECT)
    if not scm:
        return None
    try:
        h = _adv.OpenServiceW(scm, name, SERVICE_QUERY_STATUS)
        if not h:
            return None
        try:
            st = (wt.DWORD * 7)()  # SERVICE_STATUS: type, current state, ...
            return int(st[1]) if _adv.QueryServiceStatus(h, st) else None
        finally:
            _adv.CloseServiceHandle(h)
    finally:
        _adv.CloseServiceHandle(scm)


def _version():
    """PawnIO's version as its installer registers it (where LibreHardwareMonitorLib looks too)."""
    for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\PawnIO",
                                0, winreg.KEY_READ | view) as k:
                return str(winreg.QueryValueEx(k, "DisplayVersion")[0])[:40]
        except OSError:
            continue
    return None


_probe = {"at": -1e9, "val": None}


def pawnio(fresh=False):
    """{installed, running, version}: the driver's service and its uninstall entry, kept PROBE_S seconds."""
    now = time.monotonic()
    if fresh or _probe["val"] is None or now - _probe["at"] > PROBE_S:
        try:
            state = _service_state()
        except Exception:
            state = None
        try:
            ver = _version()
        except Exception:
            ver = None
        _probe.update(at=now, val={"installed": state is not None or ver is not None, "running": state == SERVICE_RUNNING,
                                   "version": ver})
    return dict(_probe["val"])


# ---------------------------------------------------------------- LibreHardwareMonitorLib
_lock = threading.RLock()
_st = {"pc": None, "cpus": [], "boards": [], "types": None, "failed": -1e9, "error": None, "unsupported": False,
       "opened": False, "last": None}


def _log(*a):
    print("[lhm]", *a, flush=True)


def rank(name):
    """Which of a processor's temperature sensors stands for it: 0 the package / Tctl-Tdie, 1 the hottest core or CCD,
    2 an average, 3 any other; None for what is not a temperature of the processor (the distance to TjMax)."""
    n = (name or "").lower()
    if "distance" in n or "tjmax" in n:
        return None
    if "package" in n or (("tctl" in n or "tdie" in n) and "ccd" not in n):
        return 0
    if "max" in n:
        return 1
    if "average" in n:
        return 2
    return 3


def pick_cpu(readings):
    """readings: [(sensor name, °C or None)] of the processors' temperature sensors. The best ranked plausible value,
    the highest of that rank (two sockets), rounded; or None."""
    best = None
    for name, v in readings:
        r = rank(name)
        if r is None or not _ok(v):
            continue
        if best is None or r < best[0] or (r == best[0] and v > best[1]):
            best = (r, v)
    return round(best[1]) if best else None


def pick_fan(readings):
    """readings: [(fan name, rpm or None)] from the motherboard's controller. Only a fan the board's own profile names
    as the processor's ("CPU Fan", "CPU_FAN"): plain "Fan #1" could be any fan, so none is guessed."""
    for name, v in readings:
        n = (name or "").lower()
        if "cpu" in n and "opt" not in n and v is not None and 100 < v < 10000:
            return round(v)
    return None


def _fail(e):
    _st.update(failed=time.monotonic(), error=f"{type(e).__name__}: {e}"[:300])
    _log("unavailable:", _st["error"])
    _close_locked()


def _open():
    """Loads the library and opens one Computer with the CPU (and motherboard) groups. True when it is open."""
    t0 = time.perf_counter()
    try:
        path = os.path.join(vendor_dir(), DLL)
        if not os.path.isfile(path):
            raise FileNotFoundError(path)
        from ..dotnet import load
        clr = load()
        clr.AddReference(path)  # LoadFrom: System.Memory & co. come from the same folder
        from LibreHardwareMonitor.Hardware import Computer, HardwareType, SensorType  # noqa: E402 (needs the reference)
        pc = Computer()
        _st["pc"] = pc  # from here a failure (Open halfway, Hardware) closes it (_fail): it held PawnIO's handles
        pc.IsCpuEnabled = True
        pc.IsMotherboardEnabled = MAINBOARD
        pc.Open()
        cpus = [h for h in pc.Hardware if h.HardwareType == HardwareType.Cpu]
        boards = [h for h in pc.Hardware if h.HardwareType == HardwareType.Motherboard]
        _st.update(pc=pc, cpus=cpus, boards=boards, types=SensorType, opened=True, error=None)
        _log(f"opened in {time.perf_counter() - t0:.2f} s: {len(cpus)} processor(s), {len(boards)} board(s)")
        return True
    except Exception as e:
        _fail(e)
        return False


def _sample():
    """(°C, fan rpm) from the open Computer."""
    T = _st["types"]
    temps, fans = [], []
    for h in _st["cpus"]:
        h.Update()
        temps += [(str(s.Name), s.Value) for s in h.Sensors if s.SensorType == T.Temperature]
    for b in _st["boards"]:
        b.Update()
        for sub in b.SubHardware:  # the Super I/O chip(s)
            sub.Update()
            fans += [(str(s.Name), s.Value) for s in sub.Sensors if s.SensorType == T.Fan]
    return pick_cpu([(n, None if v is None else float(v)) for n, v in temps]), \
        pick_fan([(n, None if v is None else float(v)) for n, v in fans]), bool(temps)


def read():
    """(°C or None, processor fan rpm or None). Asked on the telemetry's slow thread when no cheaper source answered."""
    if not elevated():
        return None, None
    if not pawnio()["running"]:
        if _st["pc"] is not None:
            close()  # uninstalled or stopped meanwhile
        return None, None
    with _lock:
        if _st["unsupported"]:
            return None, None
        if _st["pc"] is None:
            if time.monotonic() - _st["failed"] < RETRY_S or not _open():
                return None, None
        try:
            t, fan, has_sensor = _sample()
        except Exception as e:
            _fail(e)
            return None, None
        if not has_sensor and fan is None:
            _st["unsupported"] = True  # this processor has no temperature sensor in the library: stop asking
            _log("no temperature sensor for this processor")
            _close_locked()
            return None, None
        _st["last"] = (time.monotonic(), t)
        return t, fan


def _close_locked():
    pc = _st["pc"]
    _st.update(pc=None, cpus=[], boards=[])
    if pc is not None:
        try:
            pc.Close()
        except Exception as e:
            _log("close:", e)


def close():
    """Lets go of the library's Computer (the telemetry stops: quit). Safe to call at any time, also never opened."""
    with _lock:
        _close_locked()


def forget():
    """After an install: the driver is probed again and a failed or unsupported load is retried."""
    _probe.update(at=-1e9, val=None)
    _st.update(failed=-1e9, unsupported=False)


# ---------------------------------------------------------------- for the interface
def status():
    """What the "Turn on CPU temperature" offer shows. state:
    reading (a temperature came in the last minute), ready (all set: the next reading loads the library),
    not_installed, restart (installed but not running: a restart finishes it), need_admin (StellarHub isn't elevated),
    unsupported (no sensor for this processor in the library), error (the library failed), unavailable (no DLL)."""
    p = pawnio(fresh=True)
    el = elevated()
    last = _st["last"]
    if not os.path.isfile(os.path.join(vendor_dir(), DLL)):
        state = "unavailable"
    elif not p["installed"]:
        state = "not_installed"
    elif not p["running"]:
        state = "restart"
    elif not el:
        state = "need_admin"
    elif _st["unsupported"]:
        state = "unsupported"
    elif last and time.monotonic() - last[0] < 60 and last[1] is not None:
        state = "reading"
    elif _st["error"] and _st["pc"] is None:
        state = "error"
    else:
        state = "ready"
    try:
        from .updater import _exe
        winget = bool(_exe("winget"))
    except Exception:
        winget = False
    from .hangar import _dry
    return {"state": state, "elevated": el, "installed": p["installed"], "running": p["running"], "version": p["version"],
            "winget": winget, "page": PAGE, "dry": _dry()}


def install(job):
    """Installs PawnIO with winget, the way App Hangar installs an app (its runner, progress, messages, agreements,
    the history), after the user's click and confirmation in the interface: never from anywhere else.
    `winget install --id namazso.PawnIO --exact --source winget --silent --accept-package-agreements
    --accept-source-agreements --disable-interactivity --no-upgrade`. Needs administrator mode (the interface asks
    for it first). Returns {ok, st, msg, info, reboot, status, dry}; progress as App Hangar's (data.items[0])."""
    from . import hangar
    dry = hangar._dry() or hangar.RUNNER is not None
    if not elevated() and not dry:
        return {"ok": False, "needAdmin": True}
    res = hangar.install(job, [{"id": WINGET_ID, "name": "PawnIO", "source": "winget"}], {"skipInstalled": True})
    item = (res.get("items") or [{}])[0]
    forget()
    st = status()
    ok = item.get("st") in ("done", "skip")
    return {"ok": ok, "st": item.get("st"), "msg": item.get("msg"), "info": item.get("info"),
            "reboot": bool(res.get("reboot")) or (ok and not res.get("dry") and st["state"] == "restart"),
            "status": st, "dry": bool(res.get("dry"))}
