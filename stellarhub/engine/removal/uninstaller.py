"""Running uninstallers.

NSIS and Inno copy themselves to TEMP, launch the copy and the original process exits immediately.
That is why the uninstaller runs inside a Windows Job Object and we wait until the WHOLE job
(with all its children) is empty, not just the first process.

Two things can keep that wait going after the work is done or stuck (Watch): an uninstaller that opens something of
its own at the end (a survey page in a browser that was not running, the program's helper) leaves the job busy after
the program is gone from Windows' list, and a "silent" uninstaller can stop on a question in a window nobody sees.
The first is noticed (the entry is gone and only processes that are not an uninstaller are left) and StellarHub
stops waiting; the second is told to the user, who chooses (show the window, run it again with windows, or stop
waiting). Nothing is ever closed or killed here.
"""
import re
import ctypes
import os
import subprocess
import threading
import time
from ctypes import wintypes

from ...i18n import tr
from . import index, registry, system
from . import programs as progmod
from .registry import RegRef

_k32 = ctypes.windll.kernel32
_k32.CreateJobObjectW.restype = wintypes.HANDLE
_ntdll = ctypes.windll.ntdll
CREATE_SUSPENDED = 0x4


class JOBOBJECT_BASIC_ACCOUNTING_INFORMATION(ctypes.Structure):
    _fields_ = [("TotalUserTime", ctypes.c_int64), ("TotalKernelTime", ctypes.c_int64),
                ("ThisPeriodTotalUserTime", ctypes.c_int64), ("ThisPeriodTotalKernelTime", ctypes.c_int64),
                ("TotalPageFaultCount", wintypes.DWORD), ("TotalProcesses", wintypes.DWORD),
                ("ActiveProcesses", wintypes.DWORD), ("TotalTerminatedProcesses", wintypes.DWORD)]


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [(n, ctypes.c_uint64) for n in ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                                                "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]


class JOBOBJECT_BASIC_AND_IO_ACCOUNTING_INFORMATION(ctypes.Structure):
    _fields_ = [("Basic", JOBOBJECT_BASIC_ACCOUNTING_INFORMATION), ("Io", IO_COUNTERS)]


def _job_active(job):
    info = JOBOBJECT_BASIC_ACCOUNTING_INFORMATION()
    ok = _k32.QueryInformationJobObject(job, 1, ctypes.byref(info), ctypes.sizeof(info), None)
    return info.ActiveProcesses if ok else -1, info.TotalProcesses


def _job_work(job):
    """A number that grows while the job's processes do anything: CPU time (100 ns units) plus write and other I/O
    operations (deleting files and keys counts as "other"). None if Windows does not say."""
    info = JOBOBJECT_BASIC_AND_IO_ACCOUNTING_INFORMATION()
    if not _k32.QueryInformationJobObject(job, 8, ctypes.byref(info), ctypes.sizeof(info), None):
        return None
    b, io = info.Basic, info.Io
    return b.TotalUserTime + b.TotalKernelTime + 20000 * (io.WriteOperationCount + io.OtherOperationCount)


def _job_pids(job):
    """The processes still in the job (JobObjectBasicProcessIdList)."""
    n = 256

    class LIST(ctypes.Structure):
        _fields_ = [("Assigned", wintypes.DWORD), ("InList", wintypes.DWORD), ("Ids", ctypes.c_size_t * n)]
    info = LIST()
    if not _k32.QueryInformationJobObject(job, 3, ctypes.byref(info), ctypes.sizeof(info), None):
        return []
    return [int(info.Ids[i]) for i in range(min(info.InList, n))]


def _proc_image(pid):
    """(name, full path) of a process, ('', '') if it is gone or closed to us."""
    h = _k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return "", ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(buf))
        if not _k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return "", ""
        return os.path.basename(buf.value), buf.value
    finally:
        _k32.CloseHandle(h)


# what an uninstaller runs (its own copy, a setup engine, Windows Installer, the shell that started it): while one of
# these is left, the uninstall may still be working, so StellarHub keeps waiting for it
_UNINSTALLERISH = re.compile(r"unins|uninst|setup|install|msiexec|^au_|^un_a|_iu14d2n|^_is|isbew|^cmd\.exe$|"
                             r"rundll32|dllhost|bootstrap|remov|deinst|cleanup|^powershell|^pwsh|wscript|cscript|mshta",
                             re.I)
_IGNORED = {"conhost.exe"}  # the console window of the shell; it ends with it


def _norm(p):
    try:
        return os.path.normcase(os.path.realpath(p))
    except (OSError, ValueError):
        return os.path.normcase(os.path.abspath(p))


def lingering(images, temp=None):
    """The names of the processes that are clearly not an uninstaller at work (a browser opened on a survey page, the
    program's helper or tray icon started again), or None while any process left could still be the uninstaller."""
    temp = temp or os.environ.get("TEMP") or os.environ.get("TMP") or ""
    temp = _norm(temp) if temp else ""  # an 8.3 TEMP (C:\Users\LONGNA~1\...) and the long image path must match
    names = []
    for name, path in images:
        if not name or name.lower() in _IGNORED:
            continue
        if _UNINSTALLERISH.search(name):
            return None
        if temp and path and _norm(path).startswith(temp + os.sep):
            return None  # an uninstaller's copy of itself in the temp folder (NSIS, Inno)
        names.append(name)
    return names or None


class Watch:
    """What happens while an uninstaller runs, between run_tracked and whoever started it.

    gone():        True once the program is no longer in Windows' list (asked every few seconds).
    on_stall(s):   called once when the job has done nothing for STALL_S seconds (s = seconds idle), and again with
                   0 when it does something again.
    abandon:       set by the user's "Stop waiting" or "Retry with windows": run_tracked stops waiting at once
                   (nothing is closed).
    interactive:   True with abandon for "Retry with windows": uninstall() then runs the uninstaller with its windows.
    can_retry:     True while the run is a silent one that has not been retried yet: only then can "Retry with
                   windows" open anything (an uninstaller already showing its windows would run twice, and a second
                   retry opened nothing and ended the wait). uninstall() sets it.
    pids:          the processes in the job at the last look (for "Show window")."""
    LINGER_S = 20
    STALL_S = 150
    LOOK_S = 4

    def __init__(self, gone=None, on_stall=None):
        self.gone, self.on_stall = gone, on_stall
        self.abandon = threading.Event()
        self.interactive = False
        self.can_retry = False
        self.pids = []
        self.stalled = False

    def stop_waiting(self, interactive=False):
        """Stops waiting (and with interactive, retries with windows). False, and nothing changes, for a retry the
        run can't have (see can_retry)."""
        if interactive and not self.can_retry:
            return False
        self.interactive = bool(interactive)
        self.abandon.set()
        return True

    def _stall(self, idle):
        self.stalled = bool(idle)
        if self.on_stall:
            try:
                self.on_stall(idle)
            except Exception:
                pass


def run_tracked(cmd, cancel=None, timeout=3600, on_tick=None, watch=None):
    """Run cmd and wait until it and all its descendants have finished.
    Return dict(exit_code, processes, seconds, cancelled, timeout); with a Watch also abandoned (the user stopped
    waiting) and lingering (the names of the processes left open once the program was gone, not waited for)."""
    cancel = cancel or threading.Event()
    job = _k32.CreateJobObjectW(None, None)
    t0 = time.time()
    proc = subprocess.Popen(cmd, shell=True, creationflags=CREATE_SUSPENDED)
    out = lambda **k: {"exit_code": None, "processes": total, "seconds": round(time.time() - t0, 1),  # noqa: E731
                       "cancelled": False, "timeout": False, "abandoned": False, "lingering": [], **k}
    total = 1
    try:
        assigned = bool(job) and bool(_k32.AssignProcessToJobObject(job, wintypes.HANDLE(int(proc._handle))))
        _ntdll.NtResumeProcess(wintypes.HANDLE(int(proc._handle)))
        work, busy_at, look_at, linger_at = None, time.monotonic(), 0.0, None
        while True:
            if cancel.is_set():
                return out(cancelled=True)
            if time.time() - t0 > timeout:
                return out(timeout=True)
            if watch is not None and watch.abandon.is_set():
                return out(abandoned=True)
            if assigned:
                active, total = _job_active(job)
                if active == 0:
                    break
                if watch is not None:
                    now = time.monotonic()
                    w = _job_work(job)
                    if w is not None and (work is None or w - work > 2_000_000):  # 0.2 s of CPU or ~100 operations
                        work, busy_at = w, now
                        if watch.stalled:
                            watch._stall(0)
                    elif not watch.stalled and now - busy_at >= watch.STALL_S:
                        watch._stall(int(now - busy_at))
                    if now - look_at >= watch.LOOK_S:
                        look_at = now
                        watch.pids = _job_pids(job)
                        left = None
                        if watch.gone is not None:
                            try:
                                left = lingering([_proc_image(p) for p in watch.pids]) if watch.gone() else None
                            except Exception:
                                left = None
                        if left is None:
                            linger_at = None
                        elif linger_at is None:
                            linger_at = now
                        elif now - linger_at >= watch.LINGER_S:
                            return out(exit_code=proc.poll(), lingering=left)
            elif proc.poll() is not None:
                break
            if on_tick:
                on_tick(time.time() - t0, total)
            time.sleep(0.4)
        return out(exit_code=proc.poll())
    finally:
        if watch is not None and watch.stalled:
            watch._stall(0)
        if job:
            _k32.CloseHandle(job)


def show_windows(pids):
    """Bring the windows of these processes to the front: shown if hidden, restored if minimized. Only windows with
    a title bar and a title (an uninstaller's dialog), never its invisible helper windows. Returns how many."""
    if not pids:
        return 0
    want = set(int(p) for p in pids)
    u32 = ctypes.windll.user32
    found = []
    PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def each(hwnd, _):
        pid = wintypes.DWORD()
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in want and u32.GetWindowTextLengthW(hwnd) > 0 and not u32.GetWindow(hwnd, 4):  # GW_OWNER
            style = u32.GetWindowLongW(hwnd, -16)  # GWL_STYLE
            if style & 0x00C00000:  # WS_CAPTION
                found.append(hwnd)
        return True
    u32.EnumWindows(PROC(each), 0)
    for hwnd in found:
        u32.ShowWindow(hwnd, 9 if u32.IsIconic(hwnd) else 5)  # SW_RESTORE / SW_SHOW
    if found:
        u32.SetForegroundWindow(found[0])
    return len(found)


def still_registered(p):
    if p.get("source") == "store":
        code, out = system.powershell(f"if (Get-AppxPackage -Name '{p.get('package_name', '')}') {{ 'yes' }}")
        return "yes" in out
    if p.get("msi_code") and progmod.msi_installed(p["msi_code"]):
        return True
    return bool(p.get("key")) and registry.key_exists(RegRef.from_str(p["key"]))


def prepare(p):
    """What we need to know before uninstalling."""
    locs = [p.get("location")] if p.get("location") and os.path.isdir(p.get("location")) else []
    procs = system.processes_in(locs) if locs else []
    cmd, quiet = progmod.uninstall_command(p, quiet=False)
    qcmd, can_q = progmod.uninstall_command(p, quiet=True)
    return {"pending_reboot": system.pending_reboot(), "admin": system.is_admin(),
            "processes": [{"pid": x["pid"], "name": x["name"], "path": x["path"]} for x in procs],
            "command": cmd, "quiet_command": qcmd if can_q else None, "kind": p.get("kind"),
            "kind_label": p.get("kind_label"), "has_uninstaller": bool(cmd) or p.get("source") == "store",
            "protected": p.get("protected"), "broken": p.get("broken")}


def close_processes(p):
    """Close the processes running from the program folder."""
    loc = p.get("location")
    if not loc or not os.path.isdir(loc):
        return []
    closed = []
    for pr in system.processes_in([loc]):
        if system.kill(pr["pid"]):
            closed.append(pr["name"])
    time.sleep(0.6 if closed else 0)
    return closed


def uninstall(p, quiet=False, cancel=None, on_tick=None, watch=None):
    """Run the official uninstaller. Return a dict with the result."""
    if p.get("source") == "store":
        t0 = time.time()
        # by family (name + publisher), not by full name: the list may come from the cache and the app
        # may have been updated since (the full name includes the version)
        name, fam = p.get("package_name", "").replace("'", ""), p.get("family", "").replace("'", "")
        if name and fam:
            cmd = (f"$p = @(Get-AppxPackage -Name '{name}' | Where-Object {{ $_.PackageFamilyName -eq '{fam}' }}); "
                   f"if (-not $p) {{ throw 'The app is no longer installed' }}; $p | Remove-AppxPackage -ErrorAction Stop")
        else:
            cmd = f"Remove-AppxPackage -Package '{p['package']}' -ErrorAction Stop"
        code, out = system.powershell(cmd, timeout=600)
        index.invalidate()
        return {"ok": code == 0, "exit_code": code, "seconds": round(time.time() - t0, 1), "output": out[-400:],
                "still_registered": still_registered(p), "command": "Remove-AppxPackage"}
    cmd, is_quiet = progmod.uninstall_command(p, quiet)
    if not cmd:
        return {"ok": False, "error": tr("The program has no uninstaller"), "still_registered": True}
    if watch is not None:
        watch.can_retry = bool(is_quiet)
    r = run_tracked(cmd, cancel=cancel, on_tick=on_tick, watch=watch)
    if r.get("abandoned") and watch is not None and watch.interactive and is_quiet:
        # "Retry with windows": the silent run is left as it is (never closed) and the uninstaller opens with its windows
        icmd, _ = progmod.uninstall_command(p, False)
        if icmd:
            watch.abandon.clear()
            watch.interactive = False
            watch.can_retry = False
            cmd, is_quiet = icmd, False
            r = {**run_tracked(icmd, cancel=cancel, on_tick=on_tick, watch=watch), "retried": True}
    if watch is not None:
        watch.can_retry = False
    # Steam and other launchers hand off to a process that was already running: wait for the entry to disappear
    # (not after "Stop waiting": the user chose not to wait any more)
    if not r["cancelled"] and not r.get("abandoned") and p.get("kind") in ("steam",):
        t0 = time.time()
        while still_registered(p) and time.time() - t0 < 300 and not (cancel and cancel.is_set()) \
                and not (watch is not None and watch.abandon.is_set()):
            if on_tick:
                on_tick(time.time() - t0, r["processes"])
            time.sleep(1)
    time.sleep(0.5)
    index.invalidate()
    reg = still_registered(p)
    return {"ok": not reg and not r["cancelled"], "exit_code": r["exit_code"], "seconds": r["seconds"],
            "processes": r["processes"], "cancelled": r["cancelled"], "timeout": r["timeout"],
            "abandoned": bool(r.get("abandoned")), "lingering": r.get("lingering") or [], "retried": bool(r.get("retried")),
            "still_registered": reg, "command": cmd, "quiet": is_quiet}
