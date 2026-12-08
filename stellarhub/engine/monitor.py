"""Live Monitor: what the continuous telemetry does not bring. Processes per program (with their real icon), disks
with SMART, network (adapters, Wi-Fi, DNS, apps with connections), battery (powercfg report) and health (devices
with errors and critical events from the System log). Everything is read-only except end_process and set_dns
(the interface asks for confirmation first)."""
import ctypes
import os
import re
import socket
import subprocess
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from ctypes import wintypes

import psutil

from .. import platform as _platform
from ..i18n import tr
from .ps import ps_json, gather

EXPORTS = {"processes", "prepare", "end_process", "open_location", "disks", "network", "public_ip", "dns_test", "set_dns",
           "dns_undo", "battery_report", "health", "gpu_info", "memory_info", "icons"}

NO_WINDOW = 0x08000000
MB = 1024 ** 2
GB = 1024 ** 3
_lock = threading.Lock()
_POSIX = _platform.POSIX     # macOS / Linux (4.0.0): psutil and the platform layer instead of Windows' readers


def _admin():
    if _POSIX:
        return hasattr(os, "geteuid") and os.geteuid() == 0
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


# ======================================================================================= processes
_desc_cache = {}     # exe -> file description
_icon_cache = {}     # exe -> data URI or None
_static = {}         # pid -> (name, exe): does not change while the process lives
ICON_BUDGET = 0.6    # max seconds spent extracting icons per call (the rest arrive in the next calls)
SYS_DIRS = (os.environ.get("SystemRoot", r"C:\Windows").lower(),)
OWN = os.getpid()

# macOS / Linux (4.0.0): what Live Monitor never ends there. SYS_DIRS only knows Windows; on these systems end_process
# refuses (and the row offers no End task button, processes()' "sys") PID 0 and 1, the kernel and its threads (no
# program file, or a child of kthreadd), launchd, kernel_task, WindowServer, loginwindow, init, systemd and its own
# services, the display server and the desktop's shell (Xorg, Xwayland, gnome-shell, mutter, kwin_*, plasmashell), the
# login / session managers (gdm, sddm, lightdm, gnome-session), D-Bus, polkit, StellarHub itself (and the processes it
# started: its web view), every process of another user (uid) and every program under the system's own folders.
POSIX_KEEP_NAMES = frozenset({
    "launchd", "kernel_task", "windowserver", "loginwindow",                       # macOS
    "init", "systemd", "kthreadd", "xorg", "x", "xwayland", "gnome-shell", "mutter", "plasmashell", "kwin",
    "ksmserver", "gdm", "gdm3", "sddm", "lightdm", "dbus-daemon", "dbus-broker", "dbus-broker-launch", "polkitd",
    "stellarhub",
})
POSIX_KEEP_PREFIXES = ("systemd-", "kwin_", "gdm-", "sddm-", "lightdm-", "gnome-session", "polkit", "dbus-")
POSIX_KEEP_DIRS = ("/system/", "/usr/libexec/", "/sbin/", "/usr/sbin/", "/lib/systemd/", "/usr/lib/systemd/")
_pstat = {}          # macOS / Linux: pid -> (ppid, kept by _posix_keep without the process tree), as _static


def _my_uid():
    return os.getuid() if hasattr(os, "getuid") else None


def _posix_keep(pid, names, exe, uids, ppid):
    """True when StellarHub must never end this process on macOS / Linux (POSIX_KEEP_* above). `names`: the process'
    names as the system gives them (psutil's name, the program file's); `uids`: (real, effective, ...) or None when the
    system does not say, which keeps it too. StellarHub's own process tree is checked by the callers (_own_tree)."""
    if pid in (0, 1) or pid == OWN or ppid in (0, 2):      # the kernel, launchd / init, kthreadd and its threads
        return True
    if not exe:                                            # no program file: a kernel thread, or not ours to read
        return True
    low = exe.lower()
    if low.startswith(POSIX_KEEP_DIRS):
        return True
    for n in list(names or ()) + [os.path.basename(exe)]:
        n = (n or "").lower()
        if n and (n in POSIX_KEEP_NAMES or n.startswith(POSIX_KEEP_PREFIXES)):
            return True
    me = _my_uid()
    if me is None or not uids or len(uids) < 2 or uids[0] != me or uids[1] != me:
        return True                                        # another user's (or a set-uid program running as one)
    return False


def _own_tree(parent_of):
    """StellarHub's own process and every process under it (its web view's helpers), from {pid: ppid}."""
    kids = {}
    for pid, pp in parent_of.items():
        kids.setdefault(pp, []).append(pid)
    out, todo = {OWN}, [OWN]
    while todo:
        for k in kids.get(todo.pop(), ()):
            if k not in out:
                out.add(k)
                todo.append(k)
    return out


def _file_desc(path):
    """FileDescription of the .exe (what Task Manager shows)."""
    if path in _desc_cache:
        return _desc_cache[path]
    desc = None
    try:
        ver = ctypes.windll.version
        size = ver.GetFileVersionInfoSizeW(path, None)
        if size:
            buf = ctypes.create_string_buffer(size)
            ver.GetFileVersionInfoW(path, 0, size, buf)
            p = ctypes.c_void_p()
            ln = wintypes.UINT()
            if ver.VerQueryValueW(buf, r"\VarFileInfo\Translation", ctypes.byref(p), ctypes.byref(ln)) and ln.value >= 4:
                lang, cp = ctypes.cast(p, ctypes.POINTER(ctypes.c_ushort * 2)).contents
                for key in (f"\\StringFileInfo\\{lang:04x}{cp:04x}\\FileDescription", "\\StringFileInfo\\040904b0\\FileDescription"):
                    if ver.VerQueryValueW(buf, key, ctypes.byref(p), ctypes.byref(ln)) and ln.value > 1:
                        desc = ctypes.wstring_at(p, ln.value - 1).strip()
                        if desc:
                            break
    except Exception:
        desc = None
    _desc_cache[path] = desc
    return desc


def _icon(exe):
    if exe not in _icon_cache:
        try:
            from .removal.icons import icon_for_file
            _icon_cache[exe] = icon_for_file(exe) if exe and os.path.isfile(exe) else None
        except Exception:
            _icon_cache[exe] = None
    return _icon_cache[exe]


# Parts of Windows with no program file: they get the Windows logo
PSEUDO = {"system", "registry", "memcompression", "memory compression", "idle", "system idle process", "secure system",
          "interrupts", "vmmem", "vmmemwsl", "vmmemws"}
SERVICE_HOSTS = {"svchost.exe", "services.exe", "wudfhost.exe", "dllhost.exe"}
_svc = {"at": 0, "paths": set(), "byname": {}}


def _services():
    """Program files of the installed services (refreshed every 10 min): which processes are services, and the path
    of protected ones Windows will not tell a normal user (an antivirus, for example)."""
    if time.monotonic() - _svc["at"] > 600 or not _svc["at"]:
        paths, byname = set(), {}
        try:
            from .removal.programs import exe_from_command
            for sv in psutil.win_service_iter():
                try:
                    exe = exe_from_command(sv.binpath())
                except (psutil.Error, OSError):
                    continue
                if exe and os.path.isabs(exe):
                    paths.add(exe.lower())
                    byname.setdefault(os.path.basename(exe).lower(), exe)
        except Exception:
            pass
        _svc.update(at=time.monotonic(), paths=paths, byname=byname)
    return _svc


def _warm_rows():
    """What the first processes() needs once its counters are read: the services' program files and the two icons most
    rows without their own get (the Windows logo, the generic program); the icons no longer need .NET (removal/icons.py)."""
    try:
        from .removal import icons
        icons.windows_icon()
        icons.type_icon(".exe")
    except Exception:  # noqa: BLE001
        pass
    try:
        _services()
    except Exception:  # noqa: BLE001
        pass


def _find_exe(name):
    """Where a process lives when Windows refuses to say (protected and system processes, normal mode)."""
    name = (name or "").lower()
    if not name.endswith(".exe"):
        return ""
    root = os.environ.get("SystemRoot", r"C:\Windows")
    for d in (os.path.join(root, "System32"), root, os.path.join(root, "SysWOW64")):
        p = os.path.join(d, name)
        if os.path.isfile(p):
            return p
    p = _services()["byname"].get(name)
    return p if p and os.path.isfile(p) else ""


def _proc_icon(name, exe, system):
    """Icon for a process row: its own icon; the Windows logo for parts of Windows; a gear for services
    without an icon; the generic program icon otherwise (like Explorer). Never None if Windows can draw one."""
    try:
        from .removal import icons
    except Exception:
        return None
    low = (name or "").lower()
    if os.path.splitext(low)[0] in PSEUDO or low in PSEUDO:
        return icons.windows_icon()
    if low in SERVICE_HOSTS:
        return icons.stock_icon("settings")
    path = exe if exe and os.path.isfile(exe) else _find_exe(name)
    own = _icon(path) if path else None
    if own:
        return own
    if path and path.lower() in _services()["paths"]:
        return icons.stock_icon("settings")
    in_windows = path and path.lower().startswith(SYS_DIRS) and "\\driverstore\\" not in path.lower()  # not drivers' helpers
    if in_windows or (not path and system):
        return icons.windows_icon()
    return icons.type_icon(".exe")


class _PdhArray:
    r"""Reads multi-instance counters (\Process(*)\..., \GPU Engine(*)\...) in ONE single query.
    The query stays open between calls: rate counters are computed against the previous reading."""

    class _VAL(ctypes.Structure):
        _fields_ = [("CStatus", wintypes.DWORD), ("dbl", ctypes.c_double)]

    def __init__(self, paths):
        self.ok = False
        self.c = {}
        try:
            self.pdh = ctypes.windll.pdh
            self.q = wintypes.HANDLE()
            if self.pdh.PdhOpenQueryW(None, 0, ctypes.byref(self.q)) != 0:
                return
            for k, path in paths.items():
                h = wintypes.HANDLE()
                if self.pdh.PdhAddEnglishCounterW(self.q, path, 0, ctypes.byref(h)) == 0:
                    self.c[k] = h
            self.pdh.PdhCollectQueryData(self.q)
            self.ok = bool(self.c)
        except Exception:
            pass

    def collect(self):
        return self.ok and self.pdh.PdhCollectQueryData(self.q) == 0

    def healthy(self):
        """Usable for the processes list: the query opened and the counter that names every process is there."""
        return self.ok and "pid" in self.c

    def close(self):
        try:
            if self.ok:
                self.pdh.PdhCloseQuery(self.q)
        except Exception:
            pass
        self.ok = False

    def array(self, key):
        """List of (instance, value) for the counter."""
        h = self.c.get(key)
        if h is None:
            return []

        class ITEM(ctypes.Structure):
            _fields_ = [("szName", wintypes.LPWSTR), ("FmtValue", _PdhArray._VAL)]
        size, count = wintypes.DWORD(0), wintypes.DWORD(0)
        flags = 0x200 | 0x8000  # PDH_FMT_DOUBLE | PDH_FMT_NOCAP100
        self.pdh.PdhGetFormattedCounterArrayW(h, flags, ctypes.byref(size), ctypes.byref(count), None)
        if not size.value:
            return []
        buf = (ctypes.c_byte * size.value)()
        if self.pdh.PdhGetFormattedCounterArrayW(h, flags, ctypes.byref(size), ctypes.byref(count), buf) != 0:
            return []
        items = ctypes.cast(buf, ctypes.POINTER(ITEM))
        return [(items[i].szName or "", items[i].FmtValue.dbl) for i in range(count.value)]


_pdh = None
_pdh_next = 0.0      # monotonic time before which a failed PDH setup is not tried again
_pdh_at = 0.0        # monotonic time of the counters' last reading
_pdh_read = False    # processes() has read the open query (one opened by prepare() hasn't yet)
_prep = {"thread": None, "warm": None}
PREP_KEEP = 90       # seconds a query opened by prepare() waits for Live Monitor before it is closed (it holds 6-8 MB)
PDH_RETRY = 60       # seconds between attempts to set the counters up again after they failed
_ps_io = {}          # fallback: pid -> (bytes read+written, time)
PDH_PATHS = {"pid": r"\Process(*)\ID Process", "cpu": r"\Process(*)\% Processor Time",
             "ram": r"\Process(*)\Working Set - Private", "io": r"\Process(*)\IO Data Bytes/sec",
             "gpu": r"\GPU Engine(*)\Utilization Percentage"}


def _read_pdh(pdh):
    """(inst, vals, gpu) from the performance counters, or None when they gave nothing usable (corrupted
    counters, the "ID Process" counter missing...)."""
    if not pdh.collect():
        return None
    # NOTE: processes with the same name (svchost, chrome...) come with the SAME instance name, without "#n".
    # The lists of all counters come in the same order: they are paired by position, not by name.
    pid_arr = pdh.array("pid")
    if not pid_arr:
        return None
    inst = [(name, int(v)) for name, v in pid_arr]
    vals = {}
    for k in ("cpu", "ram", "io"):
        arr = pdh.array(k)
        if len(arr) == len(pid_arr) and all(a[0] == b[0] for a, b in zip(arr, pid_arr)):
            vals[k] = {pid: arr[i][1] for i, (_, pid) in enumerate(inst)}
        else:  # different order (rare): only the ones with a unique name
            uniq = {}
            for n, pid in inst:
                uniq[n] = None if n in uniq else pid
            vals[k] = {uniq[n]: v for n, v in arr if uniq.get(n)}
    inst = [(n, pid) for n, pid in inst if pid > 0]
    gpu = {}
    for name, v in pdh.array("gpu"):
        m = re.match(r"pid_(\d+)_", name)
        if m:
            pid = int(m.group(1))
            gpu[pid] = max(gpu.get(pid, 0.0), v)
    return inst, vals, gpu


_PS_ATTRS = ["pid", "name", "cpu_percent", "memory_info"] + (["io_counters"] if hasattr(psutil.Process, "io_counters") else [])


def _read_psutil():
    """Fallback when the performance counters don't work: the same (inst, vals, gpu) from psutil. CPU is % of one
    core (the first reading of a process is 0: psutil keeps the Process objects between calls), RAM the process'
    private bytes, disk the read+write rate since the previous call. No GPU per process. The attributes are read
    together (one system query per process instead of three). macOS has no per-process disk counters (psutil's
    Process has no io_counters there, and asking process_iter for it raises): its disk column stays 0."""
    now = time.monotonic()
    inst, cpu, ram, io, alive = [], {}, {}, {}, set()
    for p in psutil.process_iter(_PS_ATTRS):
        i = p.info
        pid = i["pid"]
        if not pid:
            continue
        alive.add(pid)
        inst.append(((i["name"] or "") if _POSIX else os.path.splitext(i["name"] or "")[0], pid))
        cpu[pid] = float(i["cpu_percent"] or 0.0)
        mem = i["memory_info"]
        ram[pid] = float(getattr(mem, "private", None) or getattr(mem, "rss", 0) or 0) if mem else 0.0
        c = i.get("io_counters")
        io[pid] = 0.0
        if c is not None:
            total = c.read_bytes + c.write_bytes
            prev = _ps_io.get(pid)
            if prev:
                io[pid] = max(0.0, (total - prev[0]) / max(0.001, now - prev[1]))
            _ps_io[pid] = (total, now)
    for pid in list(_ps_io):
        if pid not in alive:
            _ps_io.pop(pid, None)
    return inst, {"cpu": cpu, "ram": ram, "io": io}, {}


def prepare():
    """The pointer is on Live Monitor's button (or the keyboard's focus): its process counters open now, on another
    thread (~0.5 s, with the services' program files), so the visit's first processes() only reads them. Not before:
    an open query holds 6-8 MB, so it is not opened at start for everyone, and one Live Monitor doesn't read within
    PREP_KEEP seconds is closed again. Answers whether it started anything."""
    t = _prep["thread"]
    if (t is not None and t.is_alive()) or _pdh is not None or time.monotonic() < _pdh_next:
        return False
    t = _prep["thread"] = threading.Thread(target=_prepare, daemon=True, name="monitor-prepare")
    t.start()
    return True


def _prepare():
    global _pdh, _pdh_next, _pdh_at, _pdh_read
    try:
        with _lock:
            if _pdh is not None or time.monotonic() < _pdh_next:
                return
            warm = _prep["warm"] = threading.Thread(target=_warm_rows, daemon=True, name="monitor-warm")
            warm.start()
            p = _PdhArray(PDH_PATHS)
            if not p.healthy():
                p.close()
                _pdh_next = time.monotonic() + PDH_RETRY
                return
            _pdh, _pdh_at, _pdh_read = p, time.monotonic(), False
        t = threading.Timer(PREP_KEEP, _drop_unread, args=(p,))
        t.daemon = True
        t.start()
    except Exception:  # noqa: BLE001
        pass


def _drop_unread(p):
    """The query prepare() opened, never read: closed (Live Monitor wasn't opened after all)."""
    global _pdh
    with _lock:
        if _pdh is p and not _pdh_read:
            p.close()
            _pdh = None


def processes(known=None):
    """Processes grouped by program (like Task Manager), read in one go with Windows performance counters:
    CPU in % of the total, private RAM in MB, disk in MB/s, GPU in %, network = open connections.
    If the counters don't work (corrupted performance counters) it falls back to psutil (no GPU per process)
    and tries to set the counters up again every PDH_RETRY seconds.
    The icon is only sent for programs the interface does not know yet (`known`)."""
    global _pdh, _pdh_next, _pdh_at, _pdh_read
    known = set(known or [])
    with _lock:
        data = None
        warm = None
        if _pdh is not None and not _pdh_read:
            # opened by prepare(): its first reading is the one to compare with. A moment ago, as the first call
            # always had (at least 0.25 s); long ago (the pointer passed by earlier), a new one 0.25 s before
            warm = _prep["warm"]
            age = time.monotonic() - _pdh_at
            if age > 2.0:
                _pdh.collect()
                time.sleep(0.25)
            elif age < 0.25:
                time.sleep(0.25 - age)
        elif _pdh is None and time.monotonic() >= _pdh_next and not _POSIX:
            # the first call: while the counters open (~0.5 s) and take their first reading (0.25 s), what the rows need
            # next is loaded on another thread (the services' program files, ~0.1 s, and the two common icons)
            warm = threading.Thread(target=_warm_rows, daemon=True, name="monitor-warm")
            warm.start()
            _pdh = _PdhArray(PDH_PATHS)
            if _pdh.healthy():
                time.sleep(0.25)
            else:
                _pdh.close()
                _pdh, _pdh_next = None, time.monotonic() + PDH_RETRY
        if _pdh is not None:
            data = _read_pdh(_pdh)
            _pdh_at, _pdh_read = time.monotonic(), True
            if data is None:  # it stopped working: drop it and retry later (never cache a failed query forever)
                _pdh.close()
                _pdh, _pdh_next = None, time.monotonic() + PDH_RETRY
        gpu_pp = data is not None and _pdh is not None and "gpu" in _pdh.c
        if data is None:
            try:
                data = _read_psutil()
            except Exception:
                return {"list": [], "total": 0, "gpuPerProcess": False, "admin": _admin(), "error": "counters not available"}
        ncpu = psutil.cpu_count() or 1
        inst, vals, gpu = data
        conns = {}
        try:
            for c in psutil.net_connections("inet"):
                if c.pid and c.status == psutil.CONN_ESTABLISHED:
                    conns[c.pid] = conns.get(c.pid, 0) + 1
        except (psutil.AccessDenied, OSError):
            pass
        if warm is not None:
            warm.join(10)
        t0 = time.monotonic()
        groups = {}
        alive = {pid for _, pid in inst}
        for iname, pid in inst:
            st = _static.get(pid)
            if st is None:
                exe = ""
                try:
                    exe = psutil.Process(pid).exe()
                except (psutil.Error, OSError):
                    pass
                base = iname.split("#")[0]
                st = _static[pid] = (os.path.basename(exe) if exe else base + ("" if _POSIX else ".exe"), exe)
                if _POSIX:
                    ppid, uids = _posix_facts(pid)
                    _pstat[pid] = (ppid, _posix_keep(pid, (base,), exe, uids, ppid))
            name, exe = st
            key = name.lower()
            g = groups.get(key)
            if g is None:
                system = (not exe) or exe.lower().startswith(SYS_DIRS)
                where = exe or _find_exe(name)  # protected processes: only for the description and the icon
                desc = _file_desc(where) if where and (where in _desc_cache or time.monotonic() - t0 < 1.0) else None
                g = groups[key] = {"key": key, "n": desc or (name if _POSIX else os.path.splitext(name)[0]), "exe": name, "path": exe, "sys": bool(system),
                                   "k": 0, "pids": [], "cpu": 0.0, "ram": 0.0, "gpu": 0.0, "disk": 0.0, "net": 0}
            g["k"] += 1
            g["pids"].append(pid)
            g["cpu"] += vals["cpu"].get(pid, 0.0) / ncpu
            g["ram"] += vals["ram"].get(pid, 0.0) / MB
            g["disk"] += vals["io"].get(pid, 0.0) / MB
            g["gpu"] = max(g["gpu"], min(100.0, gpu.get(pid, 0.0)))
            g["net"] += conns.get(pid, 0)
        for pid in list(_static):
            if pid not in alive:
                _static.pop(pid, None)
                _pstat.pop(pid, None)
        if _POSIX:
            # a program can be ended when at least one of its processes may be (end_process ends those, and only
            # those); a program all of whose processes are kept shows no End task button
            tree = _own_tree({pid: v[0] for pid, v in _pstat.items()})
            for g in groups.values():
                g["sys"] = all(pid in tree or _pstat.get(pid, (None, True))[1] for pid in g["pids"])
        out = []
        t_icons = time.monotonic()
        for g in sorted(groups.values(), key=lambda g: -g["ram"]):
            g["cpu"], g["ram"], g["gpu"], g["disk"] = round(min(100, g["cpu"]), 2), round(g["ram"], 1), round(g["gpu"], 1), round(g["disk"], 2)
            if g["key"] not in known:
                if not g["path"] or g["path"] in _icon_cache or time.monotonic() - t_icons < ICON_BUDGET:
                    g["icon"] = _proc_icon(g["exe"], g["path"], g["sys"])  # no time left: not sent, the interface asks again
            if OWN in g["pids"]:
                g["own"] = True
            out.append(g)
        return {"list": out, "total": len(alive), "gpuPerProcess": gpu_pp, "admin": _admin()}


def icons(specs, budget=1.5):
    """Shared icon lookup for lists in any module (Storage's files, for example). Each spec is 'ext:.mp4' (file type),
    'file:<path>' (the file's own icon, or its type's), 'dir:' (folder), 'stock:<name>' or 'windows'.
    Returns {spec: data URI}; what does not fit in the time budget is left out and arrives on the next call.
    macOS / Linux: {} (the icons come from Windows' shell; the page keeps its coloured badges). It used to raise
    there on every batch, at the import of removal/icons.py."""
    if _POSIX:
        return {}
    from .removal import icons as ic
    out, t0 = {}, time.monotonic()
    for spec in list(specs or [])[:400]:
        if time.monotonic() - t0 > budget:
            break
        kind, _, val = str(spec).partition(":")
        try:
            uri = (ic.type_icon(val) if kind == "ext" else ic.file_icon(val) if kind == "file" else
                   ic.type_icon("", folder=True) if kind == "dir" else ic.stock_icon(val) if kind == "stock" else
                   ic.windows_icon() if kind == "windows" else None)
        except Exception:
            uri = None
        if uri:
            out[spec] = uri
    return out


def end_process(key):
    """Ends every process of a program. Refuses with Windows processes and with StellarHub itself (macOS / Linux: with
    everything _posix_keep keeps, read again here: the page's button is never trusted)."""
    if _POSIX:
        return _end_process_posix(key)
    key = str(key).lower()
    killed, denied = 0, 0
    for p in psutil.process_iter(["pid", "name", "exe"]):
        if (p.info["name"] or "").lower() != key or p.info["pid"] == OWN:
            continue
        exe = (p.info["exe"] or "").lower()
        if not exe or exe.startswith(SYS_DIRS):
            denied += 1
            continue
        try:
            p.terminate()
            killed += 1
        except psutil.Error:
            denied += 1
    return {"killed": killed, "denied": denied}


def _posix_facts(pid):
    """(ppid, uids) of a process; None for what the system does not say."""
    try:
        p = psutil.Process(pid)
        with p.oneshot():
            ppid = p.ppid()
            try:
                uids = tuple(p.uids())
            except (psutil.Error, OSError):
                uids = None
        return ppid, uids
    except (psutil.Error, OSError):
        return None, None


def _end_process_posix(key):
    """end_process on macOS / Linux: the processes named `key` (processes()' key: the program file's name, else the
    system's name for it) that _posix_keep lets go and that are not StellarHub's own; every other one is "denied"."""
    key = str(key or "").lower()
    if not key:
        return {"killed": 0, "denied": 0}
    procs, parent_of = [], {}
    for p in psutil.process_iter(["pid", "name", "exe", "ppid", "uids"]):
        i = p.info
        parent_of[i["pid"]] = i.get("ppid")
        exe = i.get("exe") or ""
        if (i.get("name") or "").lower() == key or (exe and os.path.basename(exe).lower() == key):
            procs.append((p, i, exe))
    tree = _own_tree(parent_of)
    killed, denied = 0, 0
    for p, i, exe in procs:
        uids = i.get("uids")
        if i["pid"] in tree or _posix_keep(i["pid"], (i.get("name"),), exe, tuple(uids) if uids else None, i.get("ppid")):
            denied += 1
            continue
        try:
            p.terminate()
            killed += 1
        except psutil.Error:
            denied += 1
    return {"killed": killed, "denied": denied}


def open_location(path):
    if _POSIX:
        try:
            return bool(path and os.path.exists(path) and _platform.get("shell").reveal(path) is not False)
        except (NotImplementedError, OSError):
            return False
    if path and os.path.exists(path):
        subprocess.Popen(["explorer.exe", "/select,", os.path.normpath(path)], creationflags=NO_WINDOW)
        return True
    return False


# ======================================================================================= memory and GPU
def memory_info():
    if _POSIX:
        return _memory_info_posix()

    class PI(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("CommitTotal", ctypes.c_size_t), ("CommitLimit", ctypes.c_size_t),
                    ("CommitPeak", ctypes.c_size_t), ("PhysicalTotal", ctypes.c_size_t), ("PhysicalAvailable", ctypes.c_size_t),
                    ("SystemCache", ctypes.c_size_t), ("KernelTotal", ctypes.c_size_t), ("KernelPaged", ctypes.c_size_t),
                    ("KernelNonpaged", ctypes.c_size_t), ("PageSize", ctypes.c_size_t), ("HandleCount", wintypes.DWORD),
                    ("ProcessCount", wintypes.DWORD), ("ThreadCount", wintypes.DWORD)]
    pi = PI()
    pi.cb = ctypes.sizeof(pi)
    ctypes.windll.psapi.GetPerformanceInfo(ctypes.byref(pi), pi.cb)
    pg = pi.PageSize
    comp = None
    for p in psutil.process_iter(["name"]):
        if p.info["name"] == "MemCompression":
            try:
                comp = round(p.memory_info().rss / MB)
            except psutil.Error:
                pass
            break
    return {"paged": round(pi.KernelPaged * pg / MB), "nonpaged": round(pi.KernelNonpaged * pg / MB),
            "commitLimit": round(pi.CommitLimit * pg / GB, 1), "commitPeak": round(pi.CommitPeak * pg / GB, 1),
            "handles": pi.HandleCount, "threads": pi.ThreadCount, "processes": pi.ProcessCount, "compressed": comp}


def _memory_info_posix():
    """memory_info()'s keys from psutil: macOS / Linux have no paged / non-paged pools or handle counts (None)."""
    sw = psutil.swap_memory()
    vm = psutil.virtual_memory()
    threads = procs = 0
    for p in psutil.process_iter(["num_threads"]):
        procs += 1
        threads += p.info["num_threads"] or 0
    return {"paged": None, "nonpaged": None, "commitLimit": round((vm.total + sw.total) / GB, 1), "commitPeak": None,
            "handles": None, "threads": threads or None, "processes": procs or None, "compressed": None}


_gpu_info_cache = {}


def _main_card_loc():
    """PCI location of the main dedicated card (telemetry.card_order, the one Home and the sampler show), or None."""
    try:
        from .telemetry import ADDR, VRAM, _adapters, card_order, gpu_kind
        cards = sorted((card_order(n, VRAM.get(k), ADDR.get(k)), i, k) for i, (k, n) in enumerate(_adapters()) if gpu_kind(n) == "discrete")
        return ADDR.get(cards[0][2]) if cards else None
    except Exception:
        return None


def gpu_info():
    """Spec sheet of the NVIDIA GPU (if there is one) through NVML (in-process, ~40 ms; nvidia-smi was ~120 ms + a process).
    If the dedicated GPU is powered down (D3) it is NOT woken up just for this: the last sheet read is returned with
    asleep=True, or {"asleep": True} if there is none yet."""
    if _POSIX:
        return None     # phase 1: the GPU's live readings come with the telemetry; no spec sheet there yet
    from .telemetry import _Nvml, _display_power_states
    states = _display_power_states()
    nv_state = next((s for n, s in states.items() if "nvidia" in n.lower()), None)
    if nv_state is None and states:
        return None  # no NVIDIA adapter
    if nv_state is not None and nv_state > 1:
        return dict(_gpu_info_cache, asleep=True) if _gpu_info_cache else {"asleep": True}
    nv = _Nvml()
    if not nv.init():
        return None
    L, d = nv.lib, nv.dev
    loc = _main_card_loc()
    if loc and nv.by_loc:  # the card Home and the GPU tab show (with two NVIDIA cards NVML's first may be the other one)
        d = nv.by_loc.get((loc[0], loc[1]))
        if d is None:
            nv.shutdown()
            return None
    try:
        ok = lambda rc: rc == 0
        name, drv = ctypes.create_string_buffer(96), ctypes.create_string_buffer(80)
        L.nvmlDeviceGetName(d, name, 96)
        L.nvmlSystemGetDriverVersion(drv, 80)
        mem = (ctypes.c_ulonglong * 3)()
        plim, mclk, gen, width, slow, temp = (ctypes.c_uint() for _ in range(6))
        out = {"name": name.value.decode(errors="replace"), "driver": drv.value.decode(errors="replace"),
               "vram": round(mem[0] / GB) if ok(L.nvmlDeviceGetMemoryInfo(d, mem)) else None,
               "powerLimit": round(plim.value / 1000) if ok(L.nvmlDeviceGetPowerManagementLimit(d, ctypes.byref(plim))) else None,
               "maxClock": round(mclk.value / 1000, 2) if ok(L.nvmlDeviceGetMaxClockInfo(d, 0, ctypes.byref(mclk))) else None,
               "pcie": None, "tlimitMargin": None, "asleep": False}
        if ok(L.nvmlDeviceGetMaxPcieLinkGeneration(d, ctypes.byref(gen))) and ok(L.nvmlDeviceGetMaxPcieLinkWidth(d, ctypes.byref(width))):
            out["pcie"] = f"PCIe {gen.value}.0 ×{width.value}"
        # nvidia-smi temperature.gpu.tlimit: degrees left before the GPU slows itself down. Newer drivers expose it as
        # nvmlDeviceGetMarginTemperature; older ones only have the "GPU max" threshold (3), which gives the same margin.
        class _Margin(ctypes.Structure):
            _fields_ = [("version", ctypes.c_uint), ("margin", ctypes.c_int)]
        mg = _Margin(ctypes.sizeof(_Margin) | (1 << 24), 0)
        try:
            if ok(L.nvmlDeviceGetMarginTemperature(d, ctypes.byref(mg))):
                out["tlimitMargin"] = mg.margin
        except AttributeError:
            pass
        if out["tlimitMargin"] is None and ok(L.nvmlDeviceGetTemperatureThreshold(d, 3, ctypes.byref(slow))) \
                and ok(L.nvmlDeviceGetTemperature(d, 0, ctypes.byref(temp))):
            out["tlimitMargin"] = int(slow.value) - int(temp.value)
        _gpu_info_cache.clear()
        _gpu_info_cache.update({k: v for k, v in out.items() if k != "tlimitMargin"})
        return out
    finally:
        nv.shutdown()


# ======================================================================================= disks
def disks():
    """Physical disks (with SMART when running as administrator) and partitions with their space. Read inside this
    process (WMI's Storage namespace and the registry, ~0.2-0.6 s); the PowerShell scripts and fsutil (2.8 / 1.7 s, 2 s
    of CPU in child processes) only when WMI can't answer."""
    if _POSIX:
        return _disks_posix()

    def get_phys():
        try:
            return _phys_wmi()
        except Exception:  # noqa: BLE001
            return ps_json(_PHYS_PS, timeout=40, as_list=True)

    def get_vols():
        try:
            return _vols_wmi()
        except Exception:  # noqa: BLE001
            return ps_json(_VOLS_PS, timeout=30, as_list=True)

    def get_trim():
        try:
            return _trim_reg()
        except Exception:  # noqa: BLE001
            return _trim_fsutil()
    phys, vols, trim = gather(get_phys, get_vols, get_trim)  # three independent reads, at the same time
    phys = [_with_ata(_with_nvme(_tidy_smart(dict(x)))) for x in (phys or []) if isinstance(x, dict)]
    return {"physical": phys, "volumes": vols, "admin": _admin(), "trim": trim}


def _disks_posix():
    """disks()'s format on macOS / Linux: the physical disks from the platform layer (no SMART without root) and the
    mounted drives as volumes (the mount point where Windows has a letter)."""
    hw = _platform.get("hwinfo")
    try:
        phys = hw.disks() if hasattr(hw, "disks") else (hw.query().get("disks") or [])
    except Exception:  # noqa: BLE001
        phys = []
    phys = [dict(x, op="OK", fw=None, spindle=None, smart=False, noSmart=True) for x in phys or [] if isinstance(x, dict)]
    try:  # the drives that tell their temperature without administrator rights (Linux: NVMe, SATA with drivetemp)
        temps = _platform.get("sensors").disk_temps([str(x.get("id")) for x in phys])
    except Exception:  # noqa: BLE001
        temps = {}
    try:  # SMART's verdict where it can be read without root (Linux: smartctl when allowed, else UDisks)
        smart = hw.disk_health([str(x.get("id")) for x in phys]) if hasattr(hw, "disk_health") else {}
    except Exception:  # noqa: BLE001
        smart = {}
    for x in phys:
        x.update(temps.get(str(x.get("id"))) or {})
        s = smart.get(str(x.get("id")))
        if s:       # the interface shows it as Windows' SMART card (life used, hours, errors when known)
            x.update({k: v for k, v in s.items() if k != "src" and v is not None}, smart=True, noSmart=False)
    vols = []
    try:
        for d in _platform.get("fs").drives():
            vols.append({"disk": None, "letter": d.get("root"), "type": "Basic", "size": d.get("total"), "hidden": False,
                         "label": d.get("label") or "", "fs": d.get("fs") or "", "free": d.get("free")})
    except Exception:  # noqa: BLE001
        pass
    return {"physical": phys, "volumes": vols, "admin": _admin(), "trim": None}


_SMART_KEYS = ("temp", "wear", "hours", "starts", "readErr", "writeErr")


def _tidy_smart(x):
    """Windows' reliability counters as they really are. Get-StorageReliabilityCounter answers for drives that keep no
    SMART data at all (USB flash drives, memory cards) with every counter at 0, which read as "0 °C, 0 % used, 100 %
    of its lifespan left" (issue #28); and some NVMe drives get a Wear of 0 and no power-on hours even after years.
    A temperature of 0 °C is never a reading, a wear of 0 without any power-on hours is not one either, and a drive
    whose counters are all empty or zero does not report SMART: noSmart=True (the interface says so)."""
    if not x.get("smart"):
        return x
    for k in ("temp", "tempMax"):
        if not x.get(k) or x[k] < 0:
            x[k] = None
    if x.get("wear") == 0 and not x.get("hours"):
        x["wear"] = None
    if all(not x.get(k) for k in _SMART_KEYS):
        for k in _SMART_KEYS + ("tempMax",):
            x[k] = None
        x["smart"], x["noSmart"] = False, True
    return x


# NVMe drives answer their own SMART / health log (and identify data) through IOCTL_STORAGE_QUERY_PROPERTY on the
# inbox driver (stornvme), with a handle opened without any access rights: no administrator mode, no third-party
# driver. It is what Windows' own counters are made from, but complete: Windows' Wear and PowerOnHours stay empty on
# some drives (a WD SN5000S showed 0 % used where CrystalDiskInfo read 18 %).
_IOCTL_STORAGE_QUERY_PROPERTY = 0x2D1400
_PROTOCOL_PROPERTY, _PROTOCOL_NVME = 50, 3          # StorageDeviceProtocolSpecificProperty, ProtocolTypeNvme
_NVME_IDENTIFY, _NVME_LOG_PAGE = 1, 2               # NVMeDataTypeIdentify, NVMeDataTypeLogPage
_NVME_LOG_HEALTH, _NVME_CNS_CONTROLLER = 2, 1


def _disk_io(disk_no, code, inp, out_size, access=0):
    """One DeviceIoControl on \\\\.\\PhysicalDrive<n>: (output bytes, bytes returned), or None (no such disk, no access,
    a request the driver refuses). access 0 opens it for queries only."""
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                wintypes.DWORD, wintypes.HANDLE]
    k32.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
                                    wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    h = k32.CreateFileW(f"\\\\.\\PhysicalDrive{int(disk_no)}", access, 3, None, 3, 0, None)
    if not h or h == wintypes.HANDLE(-1).value:
        return None
    try:
        ib = ctypes.create_string_buffer(bytes(inp), len(inp))
        ob = ctypes.create_string_buffer(out_size)
        got = wintypes.DWORD()
        if not k32.DeviceIoControl(h, code, ib, len(inp), ob, out_size, ctypes.byref(got), None):
            return None
        return ob.raw, got.value
    finally:
        k32.CloseHandle(h)


def _nvme_query(disk_no, data_type, value, length):
    """Raw bytes of one NVMe protocol-specific query on \\\\.\\PhysicalDrive<n>, or None (not NVMe, no access...)."""
    return _protocol_query(disk_no, _PROTOCOL_NVME, data_type, value, 0, length)


def _protocol_query(disk_no, protocol, data_type, value, sub, length):
    """One protocol-specific query (StorageDeviceProtocolSpecificProperty), on a handle opened without any access
    rights: NVMe's log pages and identify data, an ATA drive's log pages. Read-only."""
    import struct
    head = 8 + 40  # STORAGE_PROPERTY_QUERY up to AdditionalParameters, then STORAGE_PROTOCOL_SPECIFIC_DATA
    size = head + length
    buf = bytearray(size)
    struct.pack_into("<II", buf, 0, _PROTOCOL_PROPERTY, 0)
    struct.pack_into("<IIIIII", buf, 8, protocol, data_type, value, sub, 40, length)
    r = _disk_io(disk_no, _IOCTL_STORAGE_QUERY_PROPERTY, buf, size)
    if r is None:
        return None
    raw, got = r
    return _nvme_payload(raw[:min(got, size)], length)


def _nvme_payload(raw, length):
    """The data of a STORAGE_PROTOCOL_DATA_DESCRIPTOR answer (Version and Size 48, then STORAGE_PROTOCOL_SPECIFIC_DATA
    whose ProtocolDataOffset / ProtocolDataLength say where the data is), or None for an answer that is not one: a
    driver that returns less than it was asked for (or a different layout) is not read as zeros."""
    import struct
    if len(raw) < 48:
        return None
    version, dsize = struct.unpack_from("<II", raw, 0)
    off, dlen = struct.unpack_from("<II", raw, 8 + 16)
    if version != 48 or dsize != 48 or off < 40 or not dlen:
        return None
    data = raw[8 + off:8 + off + min(dlen, length)]
    return data if len(data) == min(dlen, length) else None


def _parse_nvme_health(d):
    """The NVMe SMART / Health Information log page (NVMe base spec, log identifier 02h) -> the disk card's fields."""
    if not d or len(d) < 192:
        return None
    u128 = lambda o: int.from_bytes(d[o:o + 16], "little")  # noqa: E731
    kelvin = int.from_bytes(d[1:3], "little")
    return {"crit": d[0], "temp": kelvin - 273 if kelvin > 273 else None, "spare": d[3], "spareMin": d[4], "wear": d[5],
            "written": u128(48) * 512000, "starts": u128(112), "hours": u128(128), "unsafe": u128(144),
            "mediaErr": u128(160)}


def _parse_nvme_identify(d):
    """Warning and critical composite temperature thresholds (WCTEMP, CCTEMP) from Identify Controller, in °C."""
    if not d or len(d) < 270:
        return {}
    w, c = int.from_bytes(d[266:268], "little"), int.from_bytes(d[268:270], "little")
    return {"tempLimit": w - 273 if w > 273 else None, "tempCrit": c - 273 if c > 273 else None}


def _with_nvme(x, query=None):
    """An NVMe disk's card from its own health log (when it answers): every counter, without administrator mode."""
    query = query or _nvme_query
    if str(x.get("bus") or "").lower() != "nvme" or not str(x.get("id") or "").isdigit():
        return x
    try:
        h = _parse_nvme_health(query(int(x["id"]), _NVME_LOG_PAGE, _NVME_LOG_HEALTH, 512))
    except Exception:
        h = None
    if not h:
        return x
    try:
        h.update(_parse_nvme_identify(query(int(x["id"]), _NVME_IDENTIFY, _NVME_CNS_CONTROLLER, 4096)))
    except Exception:
        pass
    x.update(h, smart=True, noSmart=False, src="nvme", tempMax=None, readErr=None, writeErr=None)
    # the drive's own warning bits: spare below its threshold, too hot, reliability degraded, read-only, backup failed
    if h["crit"] or h["wear"] >= 100 or (h["spareMin"] and h["spare"] < h["spareMin"]):
        if str(x.get("health") or "").lower() == "healthy":
            x["health"] = "Warning"
    return x


# SATA drives: the drive's own Device Statistics log (ATA/ACS General Purpose Log 04h), through the same query as
# NVMe's health log, without administrator mode (issue #45). Windows' reliability counter "Wear" stays 0 on SATA SSDs
# that do report their wear there: one with 1 % used showed "100 % of its lifespan left". Each statistic is a 64-bit
# word: bit 63 supported, bit 62 valid, the value in the low bits; a page starts with its revision (1) and its number.
# Page 1: power-on resets (8), power-on hours (16), logical sectors written (24). Page 5: current temperature (8,
# signed °C). Page 7 (solid-state drives): Percentage Used Endurance Indicator (8).
_PROTOCOL_ATA, _ATA_LOG_PAGE = 2, 2                 # ProtocolTypeAta, AtaDataTypeLogPage
_ATA_DEVSTATS = 0x04


def _ata_query(disk_no, page):
    """One page (512 bytes) of a SATA drive's Device Statistics log, or None."""
    return _protocol_query(disk_no, _PROTOCOL_ATA, _ATA_LOG_PAGE, _ATA_DEVSTATS, page, 512)


def _devstat(d, offset, bits=48):
    """A Device Statistics value at `offset`, or None when the drive marks it unsupported or not valid."""
    if not d or len(d) < offset + 8:
        return None
    q = int.from_bytes(d[offset:offset + 8], "little")
    if not (q >> 63) & 1 or not (q >> 62) & 1:
        return None
    return q & ((1 << bits) - 1)


def _devstat_page(d, n):
    """The page when it is what it says it is (revision 1, page number n), else None."""
    return d if d and len(d) >= 16 and d[0] == 1 and d[2] == n else None


def _parse_ata_stats(pages, sector=512):
    """{page number: bytes} of the Device Statistics log -> the disk card's fields the drive reports."""
    out = {}
    p1 = _devstat_page(pages.get(1), 1)
    if p1:
        for k, off, bits in (("starts", 8, 32), ("hours", 16, 32), ("written", 24, 48)):
            v = _devstat(p1, off, bits)
            if v is not None:
                out[k] = v * sector if k == "written" else v
    p5 = _devstat_page(pages.get(5), 5)
    t = _devstat(p5, 8, 8) if p5 else None
    if t is not None:
        t = t - 256 if t > 127 else t
        if 0 < t < 120:
            out["temp"] = t
    p7 = _devstat_page(pages.get(7), 7)
    used = _devstat(p7, 8, 8) if p7 else None
    if used is not None:
        out["wear"] = used        # may pass 100: the drive has written more than it is rated for
    return out


def _sector_size(disk_no):
    """Bytes per logical sector (StorageAccessAlignmentProperty): what Device Statistics count sectors in."""
    import struct
    try:
        q = bytearray(12)
        struct.pack_into("<II", q, 0, 6, 0)      # StorageAccessAlignmentProperty, PropertyStandardQuery
        r = _disk_io(disk_no, _IOCTL_STORAGE_QUERY_PROPERTY, q, 28)
        if r and r[1] >= 20:
            n = struct.unpack_from("<I", r[0], 16)[0]  # BytesPerLogicalSector
            if n in (512, 4096):
                return n
    except Exception:
        pass
    return 512


# Without page 7, as administrator: the wear some makers keep only in a SMART attribute, as its normalized value (the
# life left, 100 = new): Samsung 177 (Wear Leveling Count), Crucial / Micron 202 (Percent Lifetime Remaining), Intel 233
# (Media Wearout Indicator) and 231 (SSD Life Left: Kingston, ADATA, SandForce and Phison drives...). The first three
# are read only on their own maker's drives (the same number means something else on others). SMART READ DATA through
# SMART_RCV_DRIVE_DATA needs a handle with read and write access (administrator); it only reads.
_SMART_RCV_DRIVE_DATA = 0x7C088


def _smart_attrs(disk_no):
    """{attribute id: (normalized, worst, raw)} from SMART READ DATA, or None."""
    import struct
    inp = bytearray(33)                                            # SENDCMDINPARAMS (packed)
    struct.pack_into("<I8B", inp, 0, 512, 0xD0, 1, 1, 0x4F, 0xC2, 0xA0, 0xB0, 0)
    r = _disk_io(disk_no, _SMART_RCV_DRIVE_DATA, inp, 16 + 512, access=0xC0000000)
    if not r or r[1] < 16 + 362:
        return None
    return _parse_smart(r[0][16:16 + 512])                         # SENDCMDOUTPARAMS: the sector after 16 bytes


def _parse_smart(d):
    """The 30 attribute slots of a SMART READ DATA sector -> {id: (normalized, worst, raw)}."""
    out = {}
    for i in range(30):
        e = d[2 + i * 12:14 + i * 12]
        if len(e) == 12 and e[0]:
            out[e[0]] = (e[3], e[4], int.from_bytes(e[5:11], "little"))
    return out


def _smart_life(name, attrs):
    """The life left (%) the drive's maker reports in a SMART attribute, or None (see above)."""
    n = str(name or "").strip().upper()
    if "SAMSUNG" in n:
        ids = (177,)
    elif re.search(r"CRUCIAL|MICRON|MTFD|^CT\d", n):
        ids = (202,)
    elif "INTEL" in n or n.startswith("SSDSC"):
        ids = (233,)
    else:
        ids = ()
    for a in ids + (231,):
        if a in attrs and 1 <= attrs[a][0] <= 100:
            return attrs[a][0]
    return None


def _with_ata(x, query=None, smart=None, sector=None, admin=None):
    """A SATA SSD's card from its own Device Statistics log (no administrator mode needed), and, where that log has no
    wear, its maker's SMART wear attribute (administrator mode). Hard disks and other buses are left as they are."""
    if str(x.get("bus") or "").lower() not in ("sata", "ata") or not str(x.get("id") or "").isdigit():
        return x
    if str(x.get("media") or "").upper() == "HDD":
        return x
    query = query or _ata_query
    no = int(x["id"])
    pages = {}
    try:
        p0 = _devstat_page(query(no, 0), 0)
        listed = set(p0[9:9 + p0[8]]) if p0 else set()
        for n in (1, 5, 7):
            if n in listed:
                pages[n] = query(no, n)
    except Exception:
        pages = {}
    try:
        got = _parse_ata_stats(pages, (sector or _sector_size)(no) if 1 in pages else 512)
    except Exception:
        got = {}
    if "wear" not in got and (_admin() if admin is None else admin):
        try:
            life = _smart_life(x.get("name"), (smart or _smart_attrs)(no) or {})
        except Exception:
            life = None
        if life is not None:
            got.update(wear=100 - life, wearSrc="smart")
    if not got:
        return x
    x.update(got, smart=True, noSmart=False, src=x.get("src") or "ata")
    if got.get("wear") is not None and got["wear"] >= 100 and str(x.get("health") or "").lower() == "healthy":
        x["health"] = "Warning"
    return x


_PHYS_PS = r"""
Get-PhysicalDisk | ForEach-Object {
  $r = $null; try { $r = $_ | Get-StorageReliabilityCounter -ErrorAction Stop } catch {}
  [pscustomobject]@{ id=$_.DeviceId; name=$_.FriendlyName; media="$($_.MediaType)"; bus="$($_.BusType)"; size=$_.Size; health="$($_.HealthStatus)"
    op="$($_.OperationalStatus)"; fw=$_.FirmwareVersion; spindle=$_.SpindleSpeed
    temp= if ($r) { $r.Temperature } else { $null }; tempMax= if ($r) { $r.TemperatureMax } else { $null }
    wear= if ($r) { $r.Wear } else { $null }; hours= if ($r) { $r.PowerOnHours } else { $null }; starts= if ($r) { $r.StartStopCycleCount } else { $null }
    readErr= if ($r) { $r.ReadErrorsTotal } else { $null }; writeErr= if ($r) { $r.WriteErrorsTotal } else { $null }; smart=[bool]$r }
}"""
_VOLS_PS = r"""
Get-Partition | Where-Object { $_.Type -ne 'Reserved' } | ForEach-Object { $v = $null; try { $v = $_ | Get-Volume -ErrorAction Stop } catch {}
  [pscustomobject]@{ disk=$_.DiskNumber; letter="$($_.DriveLetter)".Trim(); type="$($_.Type)"; size=$_.Size; hidden=[bool]$_.IsHidden -or -not $_.DriveLetter
    label= if ($v) { $v.FileSystemLabel } else { '' }; fs= if ($v) { $v.FileSystem } else { '' }; free= if ($v) { $v.SizeRemaining } else { $null } } }"""


_STORAGE_NS = r"root\Microsoft\Windows\Storage"
# what the Storage module's type data (Storage.types.ps1xml) shows for these numbers: "$($_.BusType)" in _PHYS_PS
_BUS = {0: "Unknown", 1: "SCSI", 2: "ATAPI", 3: "ATA", 4: "1394", 5: "SSA", 6: "Fibre Channel", 7: "USB", 8: "RAID",
        9: "iSCSI", 10: "SAS", 11: "SATA", 12: "SD", 13: "MMC", 14: "Virtual", 15: "File Backed Virtual", 16: "Spaces",
        17: "NVMe", 18: "SCM", 19: "UFS"}
_MEDIA = {0: "Unspecified", 3: "HDD", 4: "SSD", 5: "SCM"}
_HEALTH = {0: "Healthy", 1: "Warning", 2: "Unhealthy", 5: "Unknown"}
_OPSTATUS = {1: "Other", 2: "OK", 3: "Degraded", 4: "Stressed", 5: "Predictive Failure", 6: "Error",
             7: "Non-Recoverable Error", 8: "Starting", 9: "Stopping", 10: "Stopped", 11: "In Service", 12: "No Contact",
             13: "Lost Communication", 14: "Aborted", 15: "Dormant", 16: "Supporting Entity in Error", 17: "Completed",
             18: "Power Mode", 19: "Relocating", 53252: "Failed Media", 53253: "Split", 53254: "Stale Metadata",
             53255: "IO Error", 53256: "Unrecognized Metadata", 53269: "Removing From Pool",
             53270: "In Maintenance Mode", 53271: "Updating Firmware", 53272: "Device Hardware Error",
             53273: "Not Usable", 53274: "Transient Error", 53276: "Starting Maintenance Mode",
             53277: "Stopping Maintenance Mode", 53285: "Threshold Exceeded", 53286: "Abnormal Latency"}
_MBR_TYPE = {1: "FAT12", 2: "Xenix", 3: "Xenix", 4: "FAT16", 5: "Extended", 6: "Logical", 7: "IFS", 10: "OS/2 BootMgr",
             11: "FAT32", 12: "FAT32 XINT13", 14: "XINT13", 15: "XINT13 Extended", 65: "PReP", 66: "LDM", 99: "Unix",
             231: "Space Protective"}
_GPT_TYPE = {"{c12a7328-f81f-11d2-ba4b-00a0c93ec93b}": "System", "{e3c9e316-0b5c-4db8-817d-f92df00215ae}": "Reserved",
             "{ebd0a0a2-b9e5-4433-87c0-68b6b72699c7}": "Basic", "{5808c8aa-7e8f-42e0-85d2-e1e90434cfb3}": "LDM Metadata",
             "{af9b60a0-1431-4f62-bc68-3311714a69ad}": "LDM Data", "{de94bba4-06d1-4d40-a16a-bfd50179d6ac}": "Recovery",
             "{e75caf8f-f680-4cee-afa3-b001e56efc2d}": "Space Protective", "{eeff8352-dd2a-44db-ae83-bee1cf7481dc}": "S2D Cache",
             "{03aaa829-ebfc-4e7e-aac9-c4d76c63b24b}": "S2D Cache Metadata"}
_RELIABILITY = ("Temperature", "TemperatureMax", "Wear", "PowerOnHours", "StartStopCycleCount", "ReadErrorsTotal",
                "WriteErrorsTotal")


def _op_status(values):
    """MSFT_PhysicalDisk.OperationalStatus as "$($_.OperationalStatus)" reads it (the type data's script: an unknown
    number says "Unknown" ahead of the known ones)."""
    vals = values if isinstance(values, list) else [] if values is None else [values]
    unknown = ["Unknown" for v in vals if v not in _OPSTATUS]
    return " ".join(unknown + [_OPSTATUS[v] for v in vals if v in _OPSTATUS])


def _partition_type(mbr, gpt):
    if mbr is not None and mbr > 0:
        return _MBR_TYPE.get(mbr, "Unknown")
    return _GPT_TYPE.get(str(gpt or "").lower(), "Unknown")


def _phys_wmi():
    """_PHYS_PS's rows from WMI (MSFT_PhysicalDisk and, as administrator, its MSFT_StorageReliabilityCounter)."""
    from . import wmi
    rows = wmi.query(_STORAGE_NS, "MSFT_PhysicalDisk", ["ObjectId", "DeviceId", "FriendlyName", "MediaType", "BusType",
                                                        "Size", "HealthStatus", "OperationalStatus", "FirmwareVersion",
                                                        "SpindleSpeed"],
                     related=("MSFT_StorageReliabilityCounter", list(_RELIABILITY)))
    out = []
    for d in rows:
        r = (d.get("_related") or [None])[0]
        g = (lambda k: r.get(k)) if r else (lambda k: None)
        bus = d.get("BusType")
        out.append({"id": d.get("DeviceId"), "name": d.get("FriendlyName"), "media": _MEDIA.get(d.get("MediaType"), "Unspecified"),
                    "bus": "" if bus is None else _BUS.get(bus, "Unknown"), "size": d.get("Size"),
                    "health": _HEALTH.get(d.get("HealthStatus"), "Unknown"), "op": _op_status(d.get("OperationalStatus")),
                    "fw": d.get("FirmwareVersion"), "spindle": d.get("SpindleSpeed"),
                    "temp": g("Temperature"), "tempMax": g("TemperatureMax"), "wear": g("Wear"), "hours": g("PowerOnHours"),
                    "starts": g("StartStopCycleCount"), "readErr": g("ReadErrorsTotal"), "writeErr": g("WriteErrorsTotal"),
                    "smart": bool(r)})
    return out


def _vols_wmi():
    """_VOLS_PS's rows from WMI (MSFT_Partition, without the reserved ones, and each one's MSFT_Volume)."""
    from . import wmi
    rows = wmi.query(_STORAGE_NS, "MSFT_Partition", ["ObjectId", "DiskNumber", "DriveLetter", "MbrType", "GptType", "Size",
                                                     "IsHidden"],
                     related=("MSFT_Volume", ["FileSystemLabel", "FileSystem", "SizeRemaining"]))
    out = []
    for p in rows:
        kind = _partition_type(p.get("MbrType"), p.get("GptType"))
        if kind == "Reserved":
            continue
        v = (p.get("_related") or [None])[0]
        dl = p.get("DriveLetter")
        letter = "" if dl is None else str(dl).strip()
        out.append({"disk": p.get("DiskNumber"), "letter": letter, "type": kind, "size": p.get("Size"),
                    "hidden": bool(p.get("IsHidden")) or dl in (None, "", "\x00"),
                    "label": v.get("FileSystemLabel") if v else "", "fs": v.get("FileSystem") if v else "",
                    "free": v.get("SizeRemaining") if v else None})
    return out


def _trim_reg():
    """TRIM as `fsutil behavior query DisableDeleteNotify` says it for NTFS: the registry value it reads (0: on; not
    set: fsutil says so and there is no answer)."""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\FileSystem") as k:
            v, _ = winreg.QueryValueEx(k, "DisableDeleteNotification")
    except FileNotFoundError:
        return None
    return int(v) == 0


def _trim_fsutil():
    try:
        out = subprocess.run(["fsutil", "behavior", "query", "DisableDeleteNotify"], capture_output=True, timeout=5,
                             creationflags=NO_WINDOW).stdout.decode("cp850", "replace")
        m = re.search(r"NTFS\s+DisableDeleteNotify\s*=\s*(\d)", out)
        return (m.group(1) == "0") if m else None
    except Exception:
        return None


# ======================================================================================= network
def _wifi():
    """The Wi-Fi connection from Windows' Wi-Fi API in this process (engine/wlan.py; it was `netsh wlan show
    interfaces`, parsed per language), or None when Windows can't say."""
    try:
        from . import wlan
        return wlan.current()
    except Exception:
        return None


_NET_PS = r"""
Get-NetIPConfiguration | Where-Object { $_.NetAdapter.Status -eq 'Up' } | ForEach-Object {
  [pscustomobject]@{ alias=$_.InterfaceAlias; index=$_.InterfaceIndex; desc=$_.InterfaceDescription
    ipv4=@($_.IPv4Address | ForEach-Object { $_.IPAddress }); gw=@($_.IPv4DefaultGateway | ForEach-Object { $_.NextHop })
    dns=@($_.DNSServer | Where-Object { $_.AddressFamily -eq 2 } | ForEach-Object { $_.ServerAddresses })
    dhcpDns=[bool]((Get-ItemProperty "HKLM:\SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces\$($_.NetAdapter.InterfaceGuid)" -ErrorAction SilentlyContinue).NameServer -eq '')
    mac=$_.NetAdapter.MacAddress; speed=$_.NetAdapter.LinkSpeed; media="$($_.NetAdapter.PhysicalMediaType)" } }"""


def _dns_from_dhcp(guid):
    """Whether the adapter's IPv4 DNS comes from DHCP: its NameServer value exists and is empty (as _NET_PS reads it;
    a missing key or value is False there too)."""
    if not guid:
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces" + "\\" + str(guid)) as k:
            return winreg.QueryValueEx(k, "NameServer")[0] == ""
    except OSError:
        return False


def _mac(raw):
    """"EC3A567C5378" as Get-NetAdapter's MacAddress shows it: "EC-3A-56-7C-53-78"."""
    s = re.sub(r"[^0-9A-Fa-f]", "", str(raw or "")).upper()
    return "-".join(s[i:i + 2] for i in range(0, len(s), 2)) if len(s) == 12 else (str(raw) if raw else "")


def _net_wmi():
    """The rows _NET_PS returns, from WMI inside this process: Get-NetIPConfiguration alone took ~3 s (it loads the
    NetTCPIP module); these four queries take ~0.1 s. The adapters are the visible ones that are up (Get-NetAdapter
    leaves the hidden ones out, and so does this class)."""
    from . import wmi
    from .system import _PHYS, _link_speed
    ns = r"root\StandardCimv2"
    ads = wmi.query(ns, "MSFT_NetAdapter", ["Name", "InterfaceDescription", "InterfaceIndex", "InterfaceOperationalStatus",
                                            "Hidden", "DeviceID", "NetworkAddresses", "PermanentAddress", "Speed",
                                            "ReceiveLinkSpeed", "TransmitLinkSpeed", "NdisPhysicalMedium"])
    ads = [a for a in ads if a.get("InterfaceOperationalStatus") == 1 and not a.get("Hidden")]
    if not ads:
        return []

    def active(r):  # the ActiveStore (what Get-NetIPConfiguration shows), not the persistent one
        return r.get("Store") in (None, 1)

    def add(d, k, v):
        lst = d.setdefault(k, [])
        if v and v not in lst:
            lst.append(v)
    ips, gws, dns = {}, {}, {}
    for r in wmi.query(ns, "MSFT_NetIPAddress", ["InterfaceIndex", "IPAddress", "Store"], "AddressFamily=2"):
        if active(r):
            add(ips, r.get("InterfaceIndex"), r.get("IPAddress"))
    for r in wmi.query(ns, "MSFT_NetRoute", ["InterfaceIndex", "NextHop", "Store"], "DestinationPrefix='0.0.0.0/0'"):
        if active(r):
            add(gws, r.get("InterfaceIndex"), r.get("NextHop"))
    for r in wmi.query(ns, "MSFT_DNSClientServerAddress", ["InterfaceIndex", "ServerAddresses"], "AddressFamily=2"):
        for x in (r.get("ServerAddresses") or []):
            add(dns, r.get("InterfaceIndex"), str(x) if x else None)
    out = []
    for a in ads:
        i = a.get("InterfaceIndex")
        net = a.get("NetworkAddresses")
        speed = a.get("Speed") or max(a.get("ReceiveLinkSpeed") or 0, a.get("TransmitLinkSpeed") or 0)
        out.append({"alias": a.get("Name"), "index": i, "desc": a.get("InterfaceDescription"), "ipv4": ips.get(i, []),
                    "gw": gws.get(i, []), "dns": dns.get(i, []), "dhcpDns": _dns_from_dhcp(a.get("DeviceID")),
                    "mac": _mac((net[0] if isinstance(net, list) and net else net) or a.get("PermanentAddress")),
                    "speed": _link_speed(speed),
                    "media": _PHYS.get(a.get("NdisPhysicalMedium"), str(a.get("NdisPhysicalMedium") or ""))})
    return out


def _net_adapters():
    try:
        return _net_wmi()
    except Exception as e:  # no pythonnet, a broken WMI repository...: the PowerShell script gives the same rows
        print("[monitor] WMI failed, using PowerShell:", e, flush=True)
    return ps_json(_NET_PS, timeout=30, as_list=True)


def _net_posix():
    """_NET_PS's rows from psutil (macOS / Linux): the adapters that are up, their IPv4 addresses and MAC. No gateway
    or DNS per adapter (DNS changes are Windows-only: caps monitor.dns)."""
    from .system import _link_speed
    out = []
    stats, addrs = psutil.net_if_stats(), psutil.net_if_addrs()
    for i, (name, st) in enumerate(sorted(stats.items())):
        if not st.isup or name == "lo" or name.startswith("lo0"):
            continue
        ips = [a.address for a in addrs.get(name, []) if a.family == socket.AF_INET]
        mac = next((a.address for a in addrs.get(name, []) if a.family == getattr(psutil, "AF_LINK", None)), "")
        wifi = name.startswith(("wl", "wlan")) or os.path.isdir(f"/sys/class/net/{name}/wireless")
        out.append({"alias": name, "index": i, "desc": name, "ipv4": ips, "gw": [], "dns": [], "dhcpDns": False,
                    "mac": _mac(mac), "speed": _link_speed(st.speed * 1e6) if st.speed and st.speed > 0 else "–",
                    "media": "Native 802.11" if wifi else "802.3"})
    return out


def _established_by_pid():
    apps = {}
    try:
        for c in psutil.net_connections("inet"):
            if c.pid and c.status == psutil.CONN_ESTABLISHED:
                apps[c.pid] = apps.get(c.pid, 0) + 1
    except (psutil.AccessDenied, OSError):
        pass
    return apps


def network():
    # the adapters, the Wi-Fi API and the connection table do not depend on each other: all at once
    if _POSIX:
        cfg, wifi, apps = gather(_net_posix, lambda: None, _established_by_pid)
    else:
        cfg, wifi, apps = gather(_net_adapters, _wifi, _established_by_pid)
    byname = {}
    for pid, n in apps.items():
        try:
            p = psutil.Process(pid)
            name = p.name()
        except psutil.Error:
            continue
        try:
            exe = p.exe()
        except psutil.Error:  # protected (an antivirus, for example): still listed
            exe = ""
        where = exe or _find_exe(name)
        g = byname.setdefault(name.lower(), {"n": (_file_desc(where) if where else None) or os.path.splitext(name)[0], "exe": name, "conns": 0, "icon": None})
        g["conns"] += n
        if g["icon"] is None:
            g["icon"] = _proc_icon(name, exe, not exe or exe.lower().startswith(SYS_DIRS))
    top = sorted(byname.values(), key=lambda g: -g["conns"])[:8]
    for a in cfg:
        a["virtual"] = bool(re.search(r"hyper-v|virtualbox|vmware|wsl|tap-|wintun|loopback|virtual|vpn|zerotier|tailscale", (a.get("desc") or "") + " " + (a.get("alias") or ""), re.I))
        a["gw"] = [g for g in (a.get("gw") or []) if g]
    cfg.sort(key=lambda a: (a["virtual"], not a["gw"]))
    return {"adapters": cfg, "wifi": wifi, "apps": top, "admin": _admin()}


def public_ip():
    """Only called when the user clicks "show"."""
    import urllib.request
    try:
        with urllib.request.urlopen("https://api.ipify.org", timeout=5) as r:
            return r.read().decode().strip()
    except Exception:
        return None


def _dns_query_ms(server, name="www.microsoft.com"):
    q = os.urandom(2) + b"\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00"
    q += b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\x00\x00\x01\x00\x01"
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(2)
    try:
        t0 = time.perf_counter()
        s.sendto(q, (server, 53))
        s.recvfrom(512)
        return round((time.perf_counter() - t0) * 1000, 1)
    except OSError:
        return None
    finally:
        s.close()


def dns_test(router=None):
    out = {}
    for k, ip in (("router", router), ("cloudflare", "1.1.1.1"), ("google", "8.8.8.8")):
        if ip:
            vals = [x for x in (_dns_query_ms(ip) for _ in range(3)) if x is not None]
            out[k] = min(vals) if vals else None
    return out


DNS = {"cloudflare": ("1.1.1.1", "1.0.0.1"), "google": ("8.8.8.8", "8.8.4.4")}
DNS_BACKUPS = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "StellarHub", "monitor", "dns")


def _current_dns(alias):
    """(dhcp, [servers]) of the adapter's IPv4 DNS, or None when it can't be read."""
    row = ps_json("Get-DnsClientServerAddress -InterfaceAlias '%s' -AddressFamily IPv4 | Select-Object -ExpandProperty ServerAddresses"
                  % alias.replace("'", "''"), timeout=20, as_list=True)
    servers = [str(x) for x in (row or []) if x]
    # Whether the DNS (not the address) comes from DHCP: the adapter's NameServer value is empty then, and holds the
    # servers typed in by hand otherwise (network() reads it the same way). Get-NetIPInterface's Dhcp is about the IP
    # address: an adapter with an automatic address and DNS set by hand was saved as "automatic", so undoing a DNS
    # change, or choosing "automatic", left the user's own DNS servers lost.
    ns = ps_json("$a = Get-NetAdapter -InterfaceAlias '%s' -ErrorAction Stop; [string](Get-ItemProperty -ErrorAction Stop "
                 "('HKLM:\\SYSTEM\\CurrentControlSet\\Services\\Tcpip\\Parameters\\Interfaces\\' + $a.InterfaceGuid)).NameServer"
                 % alias.replace("'", "''"), timeout=20)
    if ns is None:
        return None
    return not str(ns).strip(), servers


def _dns_cmds(alias, dhcp, servers):
    if dhcp or not servers:
        return [["netsh", "interface", "ipv4", "set", "dnsservers", f"name={alias}", "source=dhcp"]]
    cmds = [["netsh", "interface", "ipv4", "set", "dnsservers", f"name={alias}", "source=static", f"address={servers[0]}", "validate=no"]]
    cmds += [["netsh", "interface", "ipv4", "add", "dnsservers", f"name={alias}", f"address={s}", f"index={i}", "validate=no"]
             for i, s in enumerate(servers[1:], 2)]
    return cmds


def _save_dns(alias, dhcp, servers):
    """Saves the previous DNS of the adapter before it changes. Raises OSError if it can't be written."""
    from .optimizer import new_bid, write_json_atomic
    bid = new_bid()
    write_json_atomic(os.path.join(DNS_BACKUPS, bid + ".json"),
                      {"t": time.time(), "alias": alias, "dhcp": dhcp, "servers": servers})
    return bid


def _run_netsh(cmds):
    """Runs the netsh commands in order and flushes the DNS cache. Returns None, or the error of the first one that
    failed (netsh's own text, in this Windows' console code page) and does not run the rest."""
    from .ps import _decode
    for c in cmds:
        try:
            r = subprocess.run(c, capture_output=True, timeout=15, creationflags=NO_WINDOW)
        except subprocess.TimeoutExpired:
            return tr("Windows took too long to answer. Try again.")
        except (OSError, subprocess.SubprocessError):
            return tr("netsh failed.")
        if r.returncode != 0:
            return _decode(r.stdout or b"", "utf-8").strip() or tr("netsh failed.")
    try:
        subprocess.run(["ipconfig", "/flushdns"], capture_output=True, timeout=10, creationflags=NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        pass   # the change is made; the old answers expire from the cache on their own
    return None


def dns_undo(bid):
    """Puts back the DNS an earlier set_dns replaced. Needs administrator."""
    if not _admin():
        return {"needAdmin": True}
    import json
    with open(os.path.join(DNS_BACKUPS, os.path.basename(str(bid)) + ".json"), encoding="utf-8") as fh:
        d = json.load(fh)
    err = _run_netsh(_dns_cmds(d["alias"], d["dhcp"], d["servers"]))
    return {"ok": False, "error": err} if err else {"ok": True}


def set_dns(alias, mode):
    """Changes the adapter's IPv4 DNS: 'auto' (the router's, DHCP), 'cloudflare' or 'google'. Needs administrator.
    The previous DNS is saved first (and nothing changes if that fails); the result carries `backup`, the id
    `dns_undo` takes to put it back."""
    if not _admin():
        return {"needAdmin": True}
    alias = str(alias)
    if mode not in ("auto",) + tuple(DNS):
        return {"ok": False, "error": tr("Unknown DNS mode.")}
    cur = _current_dns(alias)
    if cur is None:
        return {"ok": False, "error": tr("Not changed: the current DNS couldn't be read to save it first.")}
    if mode == "auto" and cur[0]:
        return {"ok": True, "backup": None}  # already automatic
    try:
        backup = _save_dns(alias, cur[0], cur[1])
    except OSError as e:
        return {"ok": False, "error": tr("Not changed: the previous DNS couldn't be saved ({error}).", error=e)}
    if mode == "auto":
        cmds = [["netsh", "interface", "ipv4", "set", "dnsservers", f"name={alias}", "source=dhcp"]]
    elif mode in DNS:
        a, b = DNS[mode]
        cmds = [["netsh", "interface", "ipv4", "set", "dnsservers", f"name={alias}", "source=static", f"address={a}", "validate=no"],
                ["netsh", "interface", "ipv4", "add", "dnsservers", f"name={alias}", f"address={b}", "index=2", "validate=no"]]
    else:
        return {"ok": False, "error": tr("Unknown DNS mode.")}
    err = _run_netsh(cmds)
    # the backup also goes with an error: a first command that went through (the first server set) already changed
    # the adapter, and undo is how the user gets their own DNS back
    return {"ok": False, "error": err, "backup": backup} if err else {"ok": True, "backup": backup}


# ======================================================================================= battery
_bat = {"t": 0, "data": None}


def battery_report():
    """powercfg report: capacities, cycles and usage over the last 24 h (charge level and whether it was plugged in)."""
    if _bat["data"] and time.time() - _bat["t"] < 120:
        return _bat["data"]
    if psutil.sensors_battery() is None:
        return None
    if _POSIX:
        return _battery_report_posix()
    path = os.path.join(tempfile.gettempdir(), f"sh_battery_{os.getpid()}.xml")
    try:
        subprocess.run(["powercfg", "/batteryreport", "/xml", "/output", path], capture_output=True, timeout=30, creationflags=NO_WINDOW)
        root = ET.parse(path).getroot()
    except Exception:
        return None
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    ns = {"b": root.tag.split("}")[0].strip("{")} if root.tag.startswith("{") else {}
    f = (lambda e, tag: e.find(f"b:{tag}", ns)) if ns else (lambda e, tag: e.find(tag))
    txt = lambda e: e.text.strip() if e is not None and e.text else None
    bat = root.find(".//b:Battery", ns) if ns else root.find(".//Battery")
    info = {}
    if bat is not None:
        for tag in ("Id", "Manufacturer", "Chemistry", "DesignCapacity", "FullChargeCapacity", "CycleCount"):
            info[tag] = txt(f(bat, tag))
    usage = []
    cut = time.time() - 24 * 3600
    for e in (root.findall(".//b:RecentUsage/b:UsageEntry", ns) if ns else root.findall(".//RecentUsage/UsageEntry")):
        ts = e.get("LocalTimestamp") or e.get("Timestamp")
        try:
            t = time.mktime(time.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S"))
        except (TypeError, ValueError):
            continue
        cap, full = e.get("ChargeCapacity"), e.get("FullChargeCapacity")
        if t < cut or not cap or not full or int(full) == 0:
            continue
        usage.append({"t": t, "pct": round(int(cap) / int(full) * 100, 1), "ac": e.get("Ac") == "1", "state": e.get("EntryType")})
    num = lambda s: int(s) if s and s.isdigit() else None
    data = {"name": info.get("Id"), "maker": info.get("Manufacturer"), "chemistry": info.get("Chemistry"),
            "design": num(info.get("DesignCapacity")), "full": num(info.get("FullChargeCapacity")),
            "cycles": num(info.get("CycleCount")), "usage": usage}
    _bat.update(t=time.time(), data=data)
    return data


def _battery_report_posix():
    """battery_report()'s keys from the platform layer's sensors (macOS / Linux): capacities (mWh) and cycles; no 24 h
    usage history there (empty list)."""
    try:
        s = _platform.get("sensors").read() or {}
    except Exception:  # noqa: BLE001
        s = {}
    mwh = lambda wh: round(wh * 1000) if wh else None
    data = {"name": None, "maker": None, "chemistry": None, "design": mwh(s.get("batteryDesignWh")),
            "full": mwh(s.get("batteryFullWh")), "cycles": s.get("batteryCycles"), "usage": []}
    _bat.update(t=time.time(), data=data)
    return data


# ======================================================================================= health
# device problem codes and System log events explained in plain words (English keys; translated with tr() when sent)
CM_CODES = {1: "Not configured correctly", 3: "The driver is damaged or the system is low on memory", 10: "Could not start",
            12: "Not enough free resources", 14: "Needs a restart", 18: "The driver needs to be reinstalled",
            19: "Registry configuration is damaged", 22: "Disabled", 24: "Not present or not working properly",
            28: "No driver installed", 31: "Windows could not load the driver",
            43: "Windows stopped it because it reported a problem", 45: "Disconnected", 52: "The driver signature is not valid"}
EVENT_HELP = {
    ("Microsoft-Windows-Kernel-Power", 41): "The PC turned off without shutting down properly: a power cut, a drained battery or a held power button.",
    ("EventLog", 6008): "Unexpected shutdown recorded at the next startup.",
    ("Microsoft-Windows-WER-SystemErrorReporting", 1001): "There was a blue screen. The code tells what caused it.",
    ("Display", 4101): "The display driver stopped responding and recovered. If it keeps happening, update it.",
    ("Microsoft-Windows-WHEA-Logger", 17): "Corrected hardware error (PCI Express). Only a concern if it shows up often.",
    ("Microsoft-Windows-WHEA-Logger", 19): "Corrected hardware error in the processor.",
    ("Microsoft-Windows-WHEA-Logger", 47): "Corrected memory error.",
    ("disk", 7): "The disk has a bad block. It is worth checking its health.",
    ("disk", 153): "A disk operation had to be retried.",
    ("Ntfs", 55): "The file system structure is damaged: running chkdsk is recommended.",
    ("Service Control Manager", 7000): "A service could not start.",
    ("Service Control Manager", 7001): "A service did not start because it depends on another one that failed.",
    ("Service Control Manager", 7023): "A service stopped with an error.",
    ("Service Control Manager", 7031): "A service closed unexpectedly and Windows restarted it.",
    ("Service Control Manager", 7034): "A service closed unexpectedly.",
    ("Microsoft-Windows-DistributedCOM", 10016): "Internal Windows permissions notice. It is common and does not affect use.",
    ("Microsoft-Windows-DistributedCOM", 10010): "A Windows component was slow to respond. Usually harmless.",
    ("volmgr", 161): "The memory dump could not be created when the system failed.",
    ("Microsoft-Windows-Kernel-Boot", 29): "Windows could not start on the first attempt.",
    ("Microsoft-Windows-WindowsUpdateClient", 20): "A Windows update could not be installed.",
    ("Microsoft-Windows-Time-Service", 129): "The clock could not be synced with the internet.",
    ("Netwtw10", 5002): "Wi-Fi dropped for a moment.",
    ("rtwlane", 5002): "Wi-Fi dropped for a moment.",
}


_HEALTH_PS = r"""
$err = @(Get-CimInstance Win32_PnPEntity -Filter 'ConfigManagerErrorCode<>0' -ErrorAction SilentlyContinue | ForEach-Object { [pscustomobject]@{ name=$_.Name; code=$_.ConfigManagerErrorCode; cls=$_.PNPClass; id=$_.PNPDeviceID } })
$cls = @(Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue | Group-Object Class | ForEach-Object { [pscustomobject]@{ cls=$_.Name; n=$_.Count; bad=@($_.Group | Where-Object { $_.Status -ne 'OK' }).Count } })
$ev = @(Get-WinEvent -FilterHashtable @{LogName='System'; Level=1,2; StartTime=(Get-Date).AddDays(-7)} -MaxEvents 60 -ErrorAction SilentlyContinue | ForEach-Object {
  [pscustomobject]@{ src=$_.ProviderName; id=$_.Id; level=$_.Level; t=$_.TimeCreated.ToString('o'); msg=(($_.Message -split "`n")[0]).Trim() } })
$os = Get-CimInstance Win32_OperatingSystem
$fast = (Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Power' -ErrorAction SilentlyContinue).HiberbootEnabled
[pscustomobject]@{ errors=$err; classes=$cls; events=$ev; boot=$os.LastBootUpTime.ToString('o'); fastStartup=($fast -eq 1) }"""
_EVENTS_PS = r"""
@(Get-WinEvent -FilterHashtable @{LogName='System'; Level=1,2; StartTime=(Get-Date).AddDays(-7)} -MaxEvents 60 -ErrorAction SilentlyContinue | ForEach-Object {
  [pscustomobject]@{ src=$_.ProviderName; id=$_.Id; level=$_.Level; t=$_.TimeCreated.ToString('o'); msg=(($_.Message -split "`n")[0]).Trim() } })"""


def _events_xpath():
    """Errors and critical events of the last 7 days (local now minus 7 days, in UTC to the second). Windows
    PowerShell 5.1 wrote this hour on a 12-hour clock ("hh"), so its window could reach 12 hours further back; the
    native read keeps the real 7 days."""
    import datetime
    start = (datetime.datetime.now() - datetime.timedelta(days=7)).astimezone(datetime.timezone.utc)
    return ("*[(System/TimeCreated[@SystemTime>='" + start.strftime("%Y-%m-%dT%H:%M:%S") + ".000Z']) and "
            "((System/Level=1) or (System/Level=2))]")


def _filetime_iso(ft):
    """A FILETIME as .NET's TimeCreated.ToString('o') writes it: local time, 7 decimals, the offset
    ("2026-12-02T00:06:30.0747788+01:00")."""
    import datetime
    dt = datetime.datetime.fromtimestamp((ft - 116444736000000000) // 10_000_000, datetime.timezone.utc).astimezone()
    return dt.strftime("%Y-%m-%dT%H:%M:%S") + ".%07d" % (ft % 10_000_000) + dt.isoformat()[-6:]


def _events():
    """_EVENTS_PS's rows from the event log inside this process (wevt.py, ~0.15 s; PowerShell took ~0.5 s and a
    process), PowerShell when that can't be read."""
    try:
        from . import wevt
        rows = wevt.events("System", _events_xpath(), 60)
    except Exception:  # noqa: BLE001
        return ps_json(_EVENTS_PS, timeout=60, as_list=True)
    return [{"src": r["src"], "id": r["id"], "level": r["level"], "t": _filetime_iso(r["filetime"]) if r["filetime"] else None,
             "msg": (r["msg"] or "").split("\n")[0].strip()} for r in rows]


def _health_devices():
    """(errors, classes) as _HEALTH_PS gives them, from SetupAPI in this process (~20 ms; Win32_PnPEntity and
    Get-PnpDevice took ~2.2 s of the PowerShell script): the connected devices with a problem, and the connected
    devices per class with how many are not working ("bad": Get-PnpDevice's Status other than OK)."""
    from .drivers import present_devices
    errs, classes = [], {}
    for d in present_devices():
        c = d.prop("cls")
        g = classes.setdefault(c or "", {"cls": c or "", "n": 0, "bad": 0})
        g["n"] += 1
        if d.problem != 0:
            g["bad"] += 1
        if d.problem:
            errs.append({"name": d.prop("friendly") or d.prop("desc"), "code": d.problem, "cls": c, "id": d.iid})
    return errs, list(classes.values())


def _fast_startup():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Power") as k:
            return winreg.QueryValueEx(k, "HiberbootEnabled")[0] == 1
    except OSError:
        return False


def _health_data():
    """The health data: devices from SetupAPI and the System log's errors from the event log, at the same time; the
    whole PowerShell script when SetupAPI cannot list the devices."""
    def devices():
        try:
            return _health_devices()
        except Exception:  # noqa: BLE001
            return None
    dev, events = gather(devices, _events)
    if dev is None:
        return ps_json(_HEALTH_PS, timeout=60) or {}
    import datetime
    boot = datetime.datetime.fromtimestamp(psutil.boot_time()).astimezone().isoformat()
    return {"errors": dev[0], "classes": dev[1], "events": events or [], "boot": boot, "fastStartup": _fast_startup()}


def health():
    if _POSIX:      # no Device Manager or System log there: nothing to list (Health has its own POSIX checks)
        import datetime
        boot = datetime.datetime.fromtimestamp(psutil.boot_time()).astimezone().isoformat()
        return {"errors": [], "classes": [], "events": [], "boot": boot, "fastStartup": None, "admin": _admin()}
    r = _health_data()
    errs = r.get("errors") or []
    if isinstance(errs, dict):
        errs = [errs]
    for e in errs:
        c = e.get("code")
        e["why"] = tr(CM_CODES[c]) if c in CM_CODES else tr("Error code {code}", code=c)
    evs = r.get("events") or []
    if isinstance(evs, dict):
        evs = [evs]
    grouped = {}
    for e in evs:
        k = (e.get("src"), e.get("id"))
        g = grouped.get(k)
        if g:
            g["count"] += 1
            continue
        e["count"] = 1
        e["help"] = tr(EVENT_HELP[k]) if k in EVENT_HELP else None
        grouped[k] = e
    cls = r.get("classes") or []
    if isinstance(cls, dict):
        cls = [cls]
    return {"errors": errs, "classes": cls, "events": list(grouped.values())[:12], "boot": r.get("boot"),
            "fastStartup": r.get("fastStartup"), "admin": _admin()}
