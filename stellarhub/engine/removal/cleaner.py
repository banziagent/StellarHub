"""Junk file cleaner. A closed list of locations: it never deletes outside them.

It only empties the CONTENTS of the category folders, never the category folder itself.

Temp folders (%TEMP%, Windows\\Temp) are where other programs keep their WORKING files, so they get extra care
(an incident deleted ~47 GB including the working folders of tools that were still running):
- decisions are made per FIRST-LEVEL entry of the temp folder, never file by file inside a folder;
- a first-level folder is left alone completely if anything inside it changed within the grace period
  (default 7 days, the user picks 1 / 7 / 30), if a running process uses it (its working folder, its exe, a
  path in its command line or an open file), if the user excluded it, or if it is a link/junction;
- loose files directly in the temp folder follow the same age rule one by one;
- reparse points (junctions, symlinks) are never followed, anywhere;
- files that are locked are skipped once and counted, never retried in a loop.
Sources for the rules: CCleaner keeps temp files younger than 24 h by default; BleachBit's maintainers agreed an
age limit is needed so files in use are not deleted (bleachbit.org forum, "Only clean temp files older than a set
amount of time"); Windows Disk Cleanup is conservative with Temp. We go further with the per-folder rule.
"""
import ctypes
import glob
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from ...i18n import tr
from . import paths, safety, system

RECENT_GRACE = 3600        # legacy file-level grace (seconds) when grace=True is passed to _walk
TEMP_GRACE_DAYS = 7        # default for temp folders; the user can choose 1, 7 or 30 days
GRACE_CHOICES = (1, 7, 30)
WALK_WORKERS = 4           # threads per category when walking folders
CAT_WORKERS = 3            # categories measured at the same time
DELETE_WORKERS = 6         # threads when deleting
IN_USE_HELPERS = 8       # helper processes asking psutil for open files (only when the handle table can't be read)
IN_USE_FAST_BUDGET = 3.0   # the same with helper processes: covers more programs (~880 paths vs ~520) in half the time
IN_USE_BUDGET = 6.0        # seconds spent at most asking processes for their open files
LOOSE = "(files directly in this folder)"   # English key; the row shows tr(LOOSE)
LOOSE_TOKEN = "loose:"      # exclude entry "loose:<temp folder>" skips the loose files of that folder only


def _k(name, *rest):
    base = paths.kf(name)
    return os.path.join(base, *rest) if base else None


def _browser(label, user_data, proc, extra=()):
    subs = ["Cache", "Code Cache", "GPUCache", "DawnCache", "DawnGraphiteCache", "DawnWebGPUCache",
            "GrShaderCache", "ShaderCache", os.path.join("Service Worker", "CacheStorage"),
            os.path.join("Service Worker", "ScriptCache")] + list(extra)
    return {"label": label, "group": "Browsers", "process": proc,
            "globs": [os.path.join(user_data, prof, s) for prof in ("Default", "Profile *", "Guest Profile",
                                                                   "System Profile") for s in subs] +
                     [os.path.join(user_data, s) for s in ("ShaderCache", "GrShaderCache", "GraphiteDawnCache")]}


def categories():
    # the folders are glob patterns: a "[" in a user name ("C:\Users\Ana [PC]") made a character class, so the
    # category found nothing (or, by chance, a folder of someone else): the known folders are escaped first
    esc = glob.escape
    local, roam = esc(paths.kf("LocalAppData") or ""), esc(paths.kf("RoamingAppData") or "")
    win, pd = esc(paths.kf("Windows") or ""), esc(paths.kf("ProgramData") or "")
    c = {
        "user_temp": {"label": "User temporary files", "group": "Windows", "globs": [],
                      "grace": True, "temp": True, "default": True,
                      "desc": "Files programs leave in %TEMP%. Folders used recently or by a running program are kept."},
        "win_temp": {"label": "Windows temporary files", "group": "Windows", "globs": [],
                     "grace": True, "temp": True, "default": True, "admin": True},
        "thumbs": {"label": "Thumbnail cache", "group": "Windows", "default": True,
                   "files": [os.path.join(local, "Microsoft", "Windows", "Explorer", "thumbcache_*.db"),
                             os.path.join(local, "Microsoft", "Windows", "Explorer", "iconcache_*.db")],
                   "desc": "Windows rebuilds them when you open folders."},
        "dumps": {"label": "Crash dumps and error reports", "group": "Windows", "default": True,
                  "globs": [os.path.join(local, "CrashDumps"), os.path.join(win, "Minidump"),
                            os.path.join(pd, "Microsoft", "Windows", "WER", "ReportArchive"),
                            os.path.join(pd, "Microsoft", "Windows", "WER", "ReportQueue"),
                            os.path.join(local, "Microsoft", "Windows", "WER", "ReportArchive"),
                            os.path.join(local, "Microsoft", "Windows", "WER", "ReportQueue")],
                  "files": [os.path.join(win, "MEMORY.DMP")]},
        "wu_cache": {"label": "Windows Update downloads", "group": "Windows", "default": False, "admin": True,
                     "globs": [os.path.join(win, "SoftwareDistribution", "Download")],
                     "desc": "Updates that are already installed. Unchecked by default."},
        "do_cache": {"label": "Delivery Optimization", "group": "Windows", "default": False, "admin": True,
                     "globs": [os.path.join(win, "ServiceProfiles", "NetworkService", "AppData", "Local",
                                            "Microsoft", "Windows", "DeliveryOptimization", "Cache")]},
        "chrome": _browser("Google Chrome", os.path.join(local, "Google", "Chrome", "User Data"), "chrome.exe"),
        "edge": _browser("Microsoft Edge", os.path.join(local, "Microsoft", "Edge", "User Data"), "msedge.exe"),
        "brave": _browser("Brave", os.path.join(local, "BraveSoftware", "Brave-Browser", "User Data"), "brave.exe"),
        "opera": {"label": "Opera", "group": "Browsers", "process": "opera.exe",
                  "globs": [os.path.join(local, "Opera Software", "Opera Stable", "Cache"),
                            os.path.join(local, "Opera Software", "Opera GX Stable", "Cache")]},
        "firefox": {"label": "Firefox", "group": "Browsers", "process": "firefox.exe",
                    "globs": [os.path.join(local, "Mozilla", "Firefox", "Profiles", "*", "cache2"),
                              os.path.join(local, "Mozilla", "Firefox", "Profiles", "*", "startupCache")]},
        "discord": {"label": "Discord", "group": "Apps", "process": "discord.exe",
                    "globs": [os.path.join(roam, "discord", s) for s in ("Cache", "Code Cache", "GPUCache")]},
        "spotify": {"label": "Spotify", "group": "Apps", "process": "spotify.exe",
                    "globs": [os.path.join(local, "Spotify", "Data"), os.path.join(local, "Spotify", "Browser", "Cache")]},
        "steam_web": {"label": "Steam (built-in browser)", "group": "Apps", "process": "steamwebhelper.exe",
                      "globs": [os.path.join(local, "Steam", "htmlcache")]},
        "nvidia": {"label": "NVIDIA/DirectX shader cache", "group": "Apps", "default": False,
                   "globs": [os.path.join(local, "NVIDIA", "DXCache"), os.path.join(local, "NVIDIA", "GLCache"),
                             os.path.join(local, "D3DSCache")],
                   "desc": "Games rebuild it; after cleaning, the first session may take longer to load."},
        "recycle": {"label": "Recycle Bin", "group": "Windows", "default": True, "recycle": True},
    }
    # the temp roots are emptied (first-level entries, permanently): validate them before they become a glob
    rwin = paths.kf("Windows") or ""
    for k, root, sysd in (("user_temp", paths.user_temp_dir(), False),
                          ("win_temp", os.path.join(rwin, "Temp") if rwin else None, True)):
        if root and "~" in root:
            root = paths._long_name(root)   # %TEMP% is often an 8.3 name; processes report the long one
        why = safety.temp_root_problem(root, system_temp=sysd)
        if why:
            c[k]["refused"] = why          # no globs: nothing is scanned or deleted in this category
            c[k]["desc"] = why
            c[k]["default"] = False
        else:
            c[k]["globs"] = [glob.escape(root)]
    for k, v in c.items():
        v.setdefault("default", v.get("group") != "Apps" or k in ("discord", "steam_web"))
        v.setdefault("desc", "")
        v["id"] = k
    return c


def _absolute(g):
    """Only absolute drive paths: an empty known folder must never turn a glob into one relative to the cwd."""
    return bool(g) and os.path.isabs(g) and g[1:2] == ":"


def _expand(cat):
    dirs, files = [], []
    if cat.get("refused"):
        return dirs, files
    for g in cat.get("globs", []):
        if _absolute(g):
            dirs += [d for d in glob.glob(g) if os.path.isdir(d) and not paths.is_reparse_point(d)]
    for g in cat.get("files", []):
        if _absolute(g):
            files += [f for f in glob.glob(g) if os.path.isfile(f)]
    return dirs, files


def _norm(p):
    if not p:
        return ""
    if "~" in p:   # an 8.3 name (C:\Users\JOHNSM~1\...) and its long name are the same folder
        p = paths._long_name(os.path.normpath(p))
    return os.path.normcase(os.path.normpath(p))


def _grace_seconds(grace):
    """grace=True keeps the legacy 1-hour rule; a number is seconds; None/False/0 means no age filter."""
    if grace is True:
        return RECENT_GRACE
    return float(grace or 0)


def _list_dir(cur, grace, now, collect):
    """One folder: return (subfolders, files, bytes, [(path, size)] if collect, newest mtime seen).

    On Windows DirEntry.stat() comes from the listing (FindNextFile): no extra call per file. Links and junctions
    are never added to the subfolders, so they are never walked.
    """
    subdirs, files, size, found, newest = [], 0, 0, [], 0.0
    gs = _grace_seconds(grace)
    try:
        it = os.scandir(cur)
    except OSError:
        return subdirs, files, size, found, newest
    with it:
        for e in it:
            try:
                if e.is_dir(follow_symlinks=False):
                    if not e.is_junction() and not e.is_symlink():
                        subdirs.append(e.path)
                        newest = max(newest, e.stat(follow_symlinks=False).st_mtime)
                    continue
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            newest = max(newest, st.st_mtime)
            if gs and now - st.st_mtime < gs:
                continue
            files += 1
            size += st.st_size
            if collect:
                found.append((e.path, st.st_size))
    return subdirs, files, size, found, newest


def _walk(dirs, grace, collect=False, workers=WALK_WORKERS, stats=None, cancel=None):
    """Walk several folders with several threads (scandir releases the GIL while waiting for the disk).

    Measured on a real PC, 508,000 temp files: 1 thread 10-22 s, 4 threads 4.9 s, 8 or more threads, worse.
    Return (files, bytes, [(path, size)] if collect). If `stats` is a dict it gets "newest" (latest mtime of any
    file or folder seen, including the roots' contents).
    """
    now = time.time()
    work = list(dirs)
    if not work:
        return 0, 0, []
    lock = threading.Lock()
    cond = threading.Condition(lock)
    state = {"pending": len(work), "files": 0, "size": 0, "newest": 0.0}
    found = []

    def worker():
        files = size = 0
        newest = 0.0
        mine = []
        while True:
            with cond:
                while not work and state["pending"]:
                    cond.wait()
                if not work:
                    break
                cur = work.pop()
            if cancel and cancel():
                subs, f, s, fl, nw = [], 0, 0, [], 0.0
            else:
                subs, f, s, fl, nw = _list_dir(cur, grace, now, collect)
            files += f
            size += s
            newest = max(newest, nw)
            mine += fl
            with cond:
                work.extend(subs)
                state["pending"] += len(subs) - 1
                cond.notify_all()
        with lock:
            state["files"] += files
            state["size"] += size
            state["newest"] = max(state["newest"], newest)
            found.extend(mine)

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(max(1, workers))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    if stats is not None:
        stats["newest"] = state["newest"]
    return state["files"], state["size"], found


def _walk_each(roots, workers=WALK_WORKERS, cancel=None, on_done=None):
    """Measure several folders at once, each on its own: [(files, bytes, newest mtime)] in the order of `roots`
    (no age filter, as _walk(..., None, stats=...) gives for one).

    One pool of threads for all of them: a temp folder holds thousands of small first-level folders, and walking
    them one by one with a pool each left the threads waiting for one another (each small folder is read by one
    thread while the others wait for subfolders that never come). on_done(n) is called as each folder is finished."""
    roots = list(roots)
    res = [[0, 0, 0.0] for _ in roots]
    if not roots:
        return []
    now = time.time()
    cond = threading.Condition()
    work = [(i, r) for i, r in enumerate(roots)][::-1]          # popped from the end: the first folder first
    left = [1] * len(roots)                                     # folders of each root still to read
    state = {"pending": len(roots), "done": 0}
    finished = []

    def worker():
        mine = {}
        while True:
            with cond:
                while not work and state["pending"]:
                    cond.wait()
                if not work:
                    break
                i, cur = work.pop()
            if cancel and cancel():
                subs, f, sz, nw = [], 0, 0, 0.0
            else:
                subs, f, sz, _, nw = _list_dir(cur, None, now, False)
            acc = mine.get(i)
            if acc is None:
                acc = mine[i] = [0, 0, 0.0]
            acc[0] += f
            acc[1] += sz
            if nw > acc[2]:
                acc[2] = nw
            with cond:
                work.extend((i, d) for d in subs)
                state["pending"] += len(subs) - 1
                left[i] += len(subs) - 1
                if not left[i]:
                    finished.append(i)
                cond.notify_all()
        with cond:
            for i, (f, sz, nw) in mine.items():
                r = res[i]
                r[0] += f
                r[1] += sz
                r[2] = max(r[2], nw)

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(max(1, workers))]
    for t in threads:
        t.start()
    if on_done:
        seen = 0
        while any(t.is_alive() for t in threads):
            threads[0].join(0.1)
            with cond:
                n = len(finished)
            if n != seen:
                seen = n
                on_done(n)
    for t in threads:
        t.join()
    if on_done:
        on_done(len(roots))
    return [tuple(r) for r in res]


def _remove_empty_dirs(root, remove_root=False):
    """Delete empty subfolders (deepest first); the root only if remove_root.

    It does not use os.walk: on Windows os.walk DOES enter junctions and would delete empty folders outside
    the category. Here a link or junction is neither walked nor deleted.
    """
    def visit(d):
        try:
            entries = list(os.scandir(d))
        except OSError:
            return
        for e in entries:
            try:
                attrs = e.stat(follow_symlinks=False).st_file_attributes
            except OSError:
                continue
            if attrs & 0x10 and not attrs & 0x400:   # a real folder, not a link
                visit(e.path)
                try:
                    os.rmdir(e.path)   # only works if it ended up empty
                except OSError:
                    pass
    visit(root)
    if remove_root:
        try:
            os.rmdir(root)
        except OSError:
            pass


# ---------------------------------------------------------------- what running programs are using
_PATH_RE = re.compile(r"[A-Za-z]:\\[^\"'<>|*?\r\n]*")
_PATH_START = re.compile(r"(?<![^\s=,])[A-Za-z]:\\")


def _cmd_paths(cmd):
    r"""Absolute paths in a command line. psutil gives it as a list of arguments: each one is searched on its own
    (joined, "C:\Tools\app.exe C:\Temp\work" was ONE match and the second path was never seen). A path may contain
    spaces, so inside one argument it is cut wherever another path may start: "C:\a.exe C:\Temp\b" gives "C:\a.exe",
    "C:\Temp\b" and the whole text. More keys only ever keep more folders."""
    out = []
    for a in (cmd if isinstance(cmd, (list, tuple)) else [cmd]):
        for m in _PATH_RE.findall(str(a or "")):
            for piece in m.split(";"):
                starts = [x.start() for x in _PATH_START.finditer(piece)]
                for i, st in enumerate(starts):
                    out.append(piece[st:])
                    if i + 1 < len(starts):
                        out.append(piece[st:starts[i + 1]])
    return [x.strip() for x in out if x.strip()]


# Never asked for their working folder or their open files: Windows' core processes and security software. psutil
# reads another process's memory for the first and duplicates its handles for the second, and opening lsass.exe or an
# antivirus that way is what credential stealers do, so behaviour engines (Kaspersky's System Watcher, Defender) take
# it for an attack. None of them keeps working files in a temp folder a person cleans; their exe and command line are
# still read (that needs no such access).
NOT_INSPECTED = frozenset({
    "system", "system idle process", "registry", "secure system", "memory compression", "smss.exe", "csrss.exe",
    "wininit.exe", "winlogon.exe", "services.exe", "lsass.exe", "lsaiso.exe", "lsm.exe", "fontdrvhost.exe",
    "sgrmbroker.exe", "msmpeng.exe", "msmpengcp.exe", "nissrv.exe", "mpdefendercoreservice.exe", "mssense.exe",
    "sensecncproxy.exe", "smartscreen.exe", "securityhealthservice.exe", "securityhealthsystray.exe",
    "avp.exe", "avpui.exe", "avpsus.exe", "kavtray.exe", "ksde.exe", "ksdeui.exe", "klnagent.exe", "kavfs.exe",
    "kavfswp.exe", "pccntmon.exe", "ntrtscan.exe", "tmlisten.exe", "avira.servicehost.exe", "sophosfs.exe",
    "sedservice.exe", "vsserv.exe", "bdservicehost.exe", "bdagent.exe",
    "bdredline.exe", "ekrn.exe", "egui.exe", "avastsvc.exe", "avastui.exe", "aswengsrv.exe", "avgsvc.exe", "avgui.exe",
    "mbamservice.exe", "mbamtray.exe", "mcshield.exe", "mfemms.exe", "mfevtps.exe", "modulecoreservice.exe",
    "nortonsecurity.exe", "ns.exe", "nllauncher.exe", "wrsa.exe", "csfalconservice.exe", "sentinelagent.exe",
    "sophoshealth.exe", "savservice.exe", "coreserviceshell.exe", "psanhost.exe", "fsorsp64.exe", "f-secure.exe",
})


def _inspectable(name):
    """Whether a process may be asked for its working folder and open files (NOT_INSPECTED)."""
    return (name or "").lower() not in NOT_INSPECTED


def _cwd(p, info):
    """The process's working folder: from `info` when it is there (a test's stand-in), else asked, only of a process
    that may be inspected."""
    if "cwd" in info:
        return info.get("cwd")
    if not _inspectable(info.get("name")):
        return None
    try:
        c = p.cwd()
    except Exception:  # noqa: BLE001
        return None
    return c if isinstance(c, str) else None


def _running(win=None):
    """The running programs as in_use_paths() looks at them: {normalized path: process name} for their exe, working
    folder and the paths in their command lines, and the processes whose open files may be asked, as
    [(0 for a program outside the Windows folder / 1 inside it, pid, name, psutil.Process)] (this process and
    NOT_INSPECTED ones left out)."""
    import psutil
    out, todo = {}, []
    me = os.getpid()
    for p in psutil.process_iter(["name", "exe", "cmdline"]):
        try:
            info = p.info
        except Exception:  # noqa: BLE001
            continue
        name = info.get("name") or tr("a program")
        cands = [info.get("exe"), _cwd(p, info)]
        cmd = info.get("cmdline") or []
        cands += _cmd_paths(cmd)
        for x in cands:
            if x:
                out.setdefault(_norm(x.strip().rstrip("\\")), name)
        if p.pid != me and _inspectable(info.get("name")):
            low = (info.get("exe") or "").lower()
            todo.append((1 if win and low.startswith(win) else 0, p.pid, name, p))
    return out, todo


def _snapshot_files(todo, budget, on_step):
    """{pid: [open file]} for the processes of `todo` from one snapshot of the handle table (handles.py), or None
    when it can't be read (then psutil is asked, the old way)."""
    try:
        from . import handles
        return handles.open_files([pid for _, pid, _, _ in todo], deadline=time.monotonic() + budget, on_step=on_step)
    except Exception:  # noqa: BLE001
        return None


def in_use_paths(budget=IN_USE_BUDGET, on_step=None):
    """{normalized path: process name} for everything running processes are using: their working folder, their
    executable, every absolute path in their command line and (time-boxed) their open files. The open files come
    from one snapshot of the system's handle table (~0.3 s for every program); if that can't be read, psutil asks
    each program from helper processes (~0.1 s each). on_step(done, total) follows the processes."""
    try:
        import psutil  # noqa: F401
    except ImportError:
        return {}
    t0 = time.monotonic()
    out, todo = _running()
    files = _snapshot_files(todo, budget, on_step)
    if files is not None:
        return _add_files(out, todo, files)
    return _psutil_files(out, todo, t0, budget, on_step)


def _add_files(out, todo, files):
    for _, pid, name, _ in todo:
        for f in files.get(pid, ()):
            out.setdefault(_norm(f), name)
    return out


def _psutil_files(out, todo, t0, budget, on_step, helpers=IN_USE_HELPERS):
    """The fallback when the handle table can't be read: psutil asks each program for its open files (~0.1 s each),
    within budget, from helper processes (_in_use_helpers), never in this one. psutil's open_files can hang on a handle
    (#46, as the test of #40 did), and a hang here held the scan, and the interpreter lock, for good; a helper that hangs
    is ended when the budget runs out."""
    return _in_use_helpers(out, todo, t0, budget, on_step, max(1, helpers))


def _in_use_child(pq, rq, deadline):
    """A helper process (see in_use_isolated): takes (pid, name) from pq and answers with its open files."""
    try:
        import psutil
    except ImportError:
        rq.put(("x",))
        return
    while True:
        try:
            item = pq.get(timeout=20)
        except Exception:  # noqa: BLE001
            break
        if item is None:
            break
        pid, name = item
        paths = []
        if time.time() < deadline:
            try:
                paths = [f.path for f in psutil.Process(pid).open_files()]
            except Exception:  # noqa: BLE001
                pass
        rq.put(("f", pid, name, paths))
    rq.put(("x",))


def in_use_isolated(budget=IN_USE_FAST_BUDGET, on_step=None, helpers=IN_USE_HELPERS):
    """The same answer as in_use_paths(), for the cleaner: the programs a person uses (outside the Windows folder) are
    asked first. Their open files come from one snapshot of the system's handle table, in this process (handles.py:
    ~0.3 s for every program). Only when that can't be read are they asked through psutil, which costs ~0.1 s per
    process and keeps the interpreter lock (on one thread it took the whole time budget and froze the folder walks):
    then several helper processes ask it for different programs at once, as 3.0 always did."""
    try:
        import psutil  # noqa: F401
    except ImportError:
        return {}
    t0 = time.monotonic()
    out, todo = _running((paths.kf("Windows") or r"C:\Windows").lower())
    todo.sort(key=lambda t: t[:2])
    files = _snapshot_files(todo, budget, on_step)
    if files is not None:
        return _add_files(out, todo, files)
    return _in_use_helpers(out, todo, t0, budget, on_step, helpers)


def _in_use_helpers(out, todo, t0, budget, on_step, helpers):
    """psutil's open files of `todo`, asked by `helpers` helper processes at once (at least one; each program costs
    ~0.1 s with the interpreter lock held). When no helper can start, no open files: never psutil in this process (it
    can hang, #46). The working folders, executables and command lines in `out` still protect what programs use."""
    helpers = max(1, int(helpers or 0))
    if not todo:
        return out
    try:
        import multiprocessing as mp
        import queue as _q
        ctx = mp.get_context("spawn")
        pq, rq = ctx.Queue(), ctx.Queue()
        deadline = time.time() + max(0.0, budget - (time.monotonic() - t0))
        procs = [ctx.Process(target=_in_use_child, args=(pq, rq, deadline), daemon=True) for _ in range(helpers)]
        for pr in procs:
            pr.start()
    except Exception as e:  # noqa: BLE001
        print("[cleaner] no helper for the open files:", e)
        if on_step:
            on_step(len(todo), len(todo))
        return out
    try:
        for _, pid, name, _ in todo:
            pq.put((pid, name))
        for _ in procs:
            pq.put(None)
        got = ended = 0
        limit = deadline + 0.6      # a helper stuck on one slow program does not hold everything up
        while got < len(todo) and ended < len(procs) and time.time() < limit:
            try:
                msg = rq.get(timeout=0.25)
            except _q.Empty:
                if not any(pr.is_alive() for pr in procs):
                    break
                continue
            if msg[0] == "x":
                ended += 1
                continue
            _, pid, name, files = msg
            got += 1
            for f in files:
                out.setdefault(_norm(f), name)
            if on_step:
                on_step(got, len(todo))
        if on_step:
            on_step(len(todo), len(todo))
        return out
    finally:
        for pr in procs:
            if pr.is_alive():
                pr.terminate()


def _user_for(path, in_use):
    """Name of a process using `path` or anything inside it, or None."""
    n = _norm(path)
    pre = n + os.sep
    for u, name in in_use.items():
        if u == n or u.startswith(pre):
            return name
    return None


def _users_index(in_use):
    """_user_for for many paths: {path: name} for every open path and every folder above it, the first open path (in
    the dict's order) winning, as _user_for picks it. A temp folder has thousands of first-level entries and the
    snapshot thousands of open files: asking each entry against every open file cost seconds."""
    idx = {}
    sep = os.sep
    for u, name in in_use.items():
        idx.setdefault(u, name)
        i = u.find(sep)
        while i >= 0:
            idx.setdefault(u[:i], name)
            i = u.find(sep, i + 1)
    return idx


def _excluded(path, exclude):
    if not exclude:
        return False
    n, base = _norm(path), os.path.basename(path).lower()
    for x in exclude:
        x = str(x).strip()
        if not x or x.startswith(LOOSE_TOKEN):
            continue
        if os.path.isabs(x):
            # the exclusion as typed AND its real path (a junction, a short name, a redirected folder): the files
            # found by the scan come from real folders, so an exclusion written another way must still match
            from . import paths as _rp
            for xn in {_norm(x), *_rp.forms_cached(x)}:
                if xn and (n == xn or n.startswith(xn.rstrip(os.sep) + os.sep)):
                    return True
        elif base == x.lower():
            return True
    return False


def temp_entries(root, days=TEMP_GRACE_DAYS, exclude=(), in_use=None, cancel=None, tick=None):
    """First-level view of a temp folder. Every row says whether it will be cleaned and why not.

    status: "clean" (will be emptied), "recent" (changed within the grace period), "in_use" (a running program
    uses it), "excluded" (the user said no), "link" (a junction/symlink: never followed or deleted).
    `in_use` is a dict, or a function returning it (waited for only after the disk was read); tick(i, n) reports progress.
    The loose files directly in `root` are summarized in one row named LOOSE.
    """
    get_in_use = in_use if callable(in_use) else (lambda: in_use) if in_use is not None else in_use_paths
    skip_loose = any(_norm(str(x)[len(LOOSE_TOKEN):]) == _norm(root) for x in exclude or ()
                     if str(x).startswith(LOOSE_TOKEN))
    limit = max(0, float(days)) * 86400
    now = time.time()
    rows = []
    loose = {"name": tr(LOOSE), "path": root, "kind": "files", "size": 0, "files": 0, "kept": 0, "keptSize": 0,
             "newest": 0.0, "status": "clean", "reason": "", "items": []}
    try:
        it = list(os.scandir(root))
    except OSError:
        return rows
    # phase 1 (disk only): walk every folder and look at every loose file. Which running program uses what is
    # asked afterwards, so the slow "who has this open" query can run while the disk is being read.
    dirs, files_, dir_st = [], [], []
    for e in it:
        if cancel and cancel():
            break
        try:
            st = e.stat(follow_symlinks=False)
        except OSError:
            continue
        is_link = bool(getattr(st, "st_file_attributes", 0) & 0x400) or e.is_symlink() or e.is_junction()
        if is_link:
            rows.append({"name": e.name, "path": e.path, "kind": "link", "size": 0, "files": 0,
                         "newest": st.st_mtime, "status": "link", "reason": tr("Link to another folder: never followed")})
            continue
        if e.is_dir(follow_symlinks=False):
            dir_st.append((e, st))
        else:
            files_.append((e.path, st))
    # every first-level folder in one pool of threads (each is still measured on its own); the progress counts the
    # loose files and links at once, then each folder as it is finished
    base = len(it) - len(dir_st)
    if tick:
        tick(base, len(it))
    sizes = _walk_each([e.path for e, _ in dir_st], cancel=cancel,
                       on_done=(lambda n: tick(base + n, len(it))) if tick else None)
    if cancel and cancel():
        return []           # a folder cut short reads as old and empty: nothing half-measured may look cleanable
    for (e, st), (files, size, newest) in zip(dir_st, sizes):
        dirs.append({"name": e.name, "path": e.path, "kind": "dir", "size": size, "files": files,
                     "newest": max(newest, st.st_mtime)})
    in_use = get_in_use()
    users = _users_index(in_use or {})
    for row in dirs:
        user = users.get(_norm(row["path"]))
        if _excluded(row["path"], exclude):
            row.update(status="excluded", reason=tr("You chose to always keep it"))
        elif user:
            row.update(status="in_use", reason=tr("In use by {name}", name=user), process=user)
        elif now - row["newest"] < limit:
            row.update(status="recent", reason=tr("Used recently"))
        else:
            row.update(status="clean", reason="")
        rows.append(row)
    for path, st in files_:
        loose["newest"] = max(loose["newest"], st.st_mtime)
        if skip_loose or _excluded(path, exclude) or users.get(_norm(path)) or now - st.st_mtime < limit:
            loose["kept"] += 1
            loose["keptSize"] += st.st_size
            continue
        loose["files"] += 1
        loose["size"] += st.st_size
        loose["items"].append((path, st.st_size))
    if loose["files"] or loose["kept"]:
        if skip_loose:
            loose.update(status="excluded", reason=tr("You chose to keep them"), files=loose["kept"],
                         size=loose["keptSize"], kept=0, keptSize=0)
        elif not loose["files"]:
            loose.update(status="recent", reason=tr("All of them are recent or in use"))
        rows.append(loose)
    rows.sort(key=lambda r: (r["status"] != "clean", -r["size"]))
    return rows


ROWS_SENT = 300


def _public_rows(rows, limit=ROWS_SENT):
    """Rows without the internal file lists, ready to send to the interface."""
    out = []
    for r in rows[:limit]:
        out.append({k: v for k, v in r.items() if k != "items"})
    return out


def _rows_rest(rows, limit=ROWS_SENT):
    """What the cleanable rows past the first `limit` add up to ({size, files, count}), or None. The interface adds up
    the rows it got (less those the user skips) as the category's size: a temp folder with thousands of first-level
    entries showed only its largest 300 in "Selected", while the cleanup deletes all of them."""
    more = [r for r in rows[limit:] if r["status"] == "clean"]
    if not more:
        return None
    return {"size": sum(r["size"] for r in more), "files": sum(r.get("files") or 0 for r in more), "count": len(more)}


# ---------------------------------------------------------------- measuring
class _SHQUERYRBINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint32), ("i64Size", ctypes.c_int64), ("i64NumItems", ctypes.c_int64)]


def recycle_info():
    info = _SHQUERYRBINFO()
    info.cbSize = ctypes.sizeof(info)
    if ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info)) == 0:
        return info.i64Size, info.i64NumItems
    return 0, 0


def running(proc, names=None):
    if not proc:
        return False
    if names is None:
        names = {p["name"].lower() for p in system.list_processes()}
    return proc.lower() in names


def _measure(c, days=TEMP_GRACE_DAYS, exclude=(), in_use=None, tick=None):
    """(bytes, files, rows). Temp categories only count what would really be deleted; rows explain the rest."""
    if c.get("recycle"):
        size, count = recycle_info()
        return size, count, None
    dirs, files = _expand(c)
    if c.get("temp"):
        size = count = 0
        rows = []
        for d in dirs:
            rs = temp_entries(d, days, exclude, in_use, tick=tick)
            for r in rs:
                r["root"] = d
            rows += rs
        for r in rows:
            if r["status"] == "clean":
                size += r["size"]
                count += r["files"]
        rows.sort(key=lambda r: (r["status"] != "clean", -r["size"]))
        return size, count, rows
    count, size, _ = _walk(dirs, c.get("grace"))
    for f in files:
        try:
            size += os.path.getsize(f)
            count += 1
        except OSError:
            pass
    return size, count, None


def scan(progress=None, on_item=None, days=TEMP_GRACE_DAYS, exclude=(), on_inuse=None, on_tick=None):
    """Measure every category at once; on_item(result) is called as soon as each one finishes.

    The query "which running program uses which file" is the slowest part (several seconds), so it runs on its own
    thread while the folders are read; a temp folder only waits for it after its disk reading is done.
    on_inuse(done, total) follows that query; on_tick(category id, done, total) follows the first-level folders of
    a temp category."""
    cats = categories()
    admin = system.is_admin()
    procs = {p["name"].lower() for p in system.list_processes()}
    order = {k: i for i, k in enumerate(cats)}
    out, done = [], 0
    iu_ex = ThreadPoolExecutor(max_workers=1)
    iu_fut = iu_ex.submit(in_use_isolated, IN_USE_FAST_BUDGET, on_inuse) if any(c.get("temp") for c in cats.values()) else None
    in_use = iu_fut.result if iu_fut else {}
    with ThreadPoolExecutor(max_workers=CAT_WORKERS) as ex:
        futs = {ex.submit(_measure, c, days, exclude, in_use,
                          (lambda i, n, _k=k: on_tick(_k, i, n)) if on_tick else None): k for k, c in cats.items()}
        for fut in as_completed(futs):
            k = futs[fut]
            c = cats[k]
            try:
                size, count, rows = fut.result()
            except Exception:
                size, count, rows = 0, 0, None
            item = {"id": k, "label": tr(c["label"]), "group": tr(c["group"]), "desc": tr(c["desc"]) if c["desc"] else "", "size": size,
                    "count": count, "default": c["default"] and size > 0,
                    "needs_admin": bool(c.get("admin")) and not admin,
                    "busy": running(c.get("process"), procs), "process": c.get("process", "")}
            if c.get("refused"):
                item["skipped"] = True
                item["skipReason"] = c["refused"]
                item["desc"] = c["refused"]    # already translated; the UI shows desc under the row
            if rows is not None:
                item["rows"] = _public_rows(rows)
                rest = _rows_rest(rows)
                if rest:
                    item["rest"] = rest
                kept = [r for r in rows if r["status"] != "clean"]
                item["keptSize"] = sum(r["size"] for r in kept) + sum(r.get("keptSize", 0) for r in rows)
                item["keptCount"] = len(kept)
            out.append(item)
            done += 1
            if on_item:
                on_item(item)
            if progress:
                progress(done / len(cats), tr(c["label"]))
    iu_ex.shutdown(wait=False)
    out.sort(key=lambda i: order[i["id"]])
    if progress:
        progress(1, tr("Done"))
    return out


# ---------------------------------------------------------------- deleting
class _Counter:
    def __init__(self, total_files, total_bytes):
        self.lock = threading.Lock()
        self.total, self.total_bytes = total_files, total_bytes
        self.deleted = self.freed = self.skipped = 0
        self.current = ""


def _delete_list(found, counter, cancel=None, label=""):
    """Delete (path, size) pairs with several threads (os.remove releases the GIL). Locked files are skipped once.
    Stops between files as soon as cancel() is true."""
    if not found:
        return
    n = 1 if len(found) < 200 else DELETE_WORKERS
    chunks = [found[i::n] for i in range(n)]

    def work(chunk):
        for fp, s in chunk:
            if cancel and cancel():
                return
            try:
                os.remove(fp)
                with counter.lock:
                    counter.freed += s
                    counter.deleted += 1
                    counter.current = label or os.path.dirname(fp)
            except OSError:
                with counter.lock:
                    counter.skipped += 1
    with ThreadPoolExecutor(max_workers=n) as ex:
        list(ex.map(work, chunks))


def _report(counter, on_progress, t0, extra=None):
    if not on_progress:
        return
    with counter.lock:
        el = max(0.001, time.monotonic() - t0)
        rate = counter.deleted / el
        left = max(0, counter.total - counter.deleted - counter.skipped)
        d = {"deleted": counter.deleted, "total": counter.total, "freed": counter.freed,
             "totalBytes": counter.total_bytes, "skipped": counter.skipped, "current": counter.current,
             "rate": round(rate), "eta": round(left / rate) if rate > 1 else None}
    if extra:
        d.update(extra)
    on_progress(d)


def clean(ids, progress=None, days=TEMP_GRACE_DAYS, exclude=(), cancel=None, on_progress=None, in_use=None):
    """Clean the chosen categories. Returns {"freed", "deleted", "skipped", "cancelled", "per": {id: bytes}}.
    The Recycle Bin's items and bytes are part of the totals ("6,000 of 1,000 files" otherwise). "partial" lists
    the categories a Cancel stopped halfway (their files were not all gone through).

    on_progress(dict) gets real numbers several times a second: deleted, total, freed, current folder, files per
    second and estimated seconds left. cancel() is checked between files.
    """
    cats = categories()
    t0 = time.monotonic()
    plans = []   # (category id, [(path, size)], [folders to tidy afterwards], [(folder, remove_root)])
    total_files = total_bytes = 0
    bins = {}    # Recycle Bin: (bytes, items) read once, counted in the totals like any other category
    need_in_use = any(cats.get(k, {}).get("temp") for k in ids)
    iu_ex = None
    if need_in_use and in_use is None:
        # asked while the temp folders are read, as the scan does (temp_entries waits for it only after the disk)
        iu_ex = ThreadPoolExecutor(max_workers=1)
        in_use = iu_ex.submit(in_use_isolated).result
    for k in ids:
        c = cats.get(k)
        if not c or c.get("recycle"):
            if c:
                bins[k] = recycle_info()
                total_bytes += bins[k][0]
                total_files += bins[k][1]
            plans.append((k, None, []))
            continue
        dirs, files = _expand(c)
        found, tidy = [], []
        if c.get("temp"):
            for d in dirs:
                clean_dirs = []
                for r in temp_entries(d, days, exclude, in_use, cancel=cancel):
                    if r["status"] != "clean":
                        continue
                    if r["kind"] == "files":
                        found += r["items"]
                    else:
                        clean_dirs.append(r["path"])
                        tidy.append((r["path"], True))
                if clean_dirs:      # one walk for all of them (one pool of threads), not one per folder
                    found += _walk(clean_dirs, None, collect=True, cancel=cancel)[2]
        else:
            for d in dirs:
                found += _walk([d], c.get("grace"), collect=True, cancel=cancel)[2]
                tidy.append((d, False))
            for f in files:
                try:
                    found.append((f, os.path.getsize(f)))
                except OSError:
                    pass
        total_files += len(found)
        total_bytes += sum(s for _, s in found)
        plans.append((k, found, tidy))
        if progress:
            progress(0, tr("Preparing {name}", name=tr(c["label"]).lower()))
    if iu_ex is not None:
        iu_ex.shutdown(wait=False)
    counter = _Counter(total_files, total_bytes)
    per = {}
    stop = threading.Event()

    def ticker():
        while not stop.wait(0.2):
            _report(counter, on_progress, t0)
    tick = threading.Thread(target=ticker, daemon=True)
    tick.start()
    cancelled = False
    partial = []   # a Cancel stopped them halfway: neither cleaned nor untouched
    try:
        for k, found, tidy in plans:
            if cancel and cancel():
                cancelled = True
                break
            c = cats.get(k)
            if not c:
                continue
            before = counter.freed
            if found is None:   # Recycle Bin
                size, count = bins.get(k) or recycle_info()
                if ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 0x7) in (0, -2147418113):
                    with counter.lock:
                        counter.freed += size
                        counter.deleted += count
                per[k] = counter.freed - before
                continue
            if progress:
                progress(0, tr(c["label"]))
            with counter.lock:
                went = counter.deleted + counter.skipped
            # temp folders show the folder being emptied; other categories their name
            _delete_list(found, counter, cancel, label="" if c.get("temp") else tr(c["label"]))
            for folder, remove_root in tidy:
                _remove_empty_dirs(folder, remove_root=remove_root)  # never through links
            per[k] = counter.freed - before
            with counter.lock:
                cut = counter.deleted + counter.skipped - went < len(found)
            extra = {"id": k, "catFreed": per[k]}
            if cut and cancel and cancel():
                partial.append(k)
                extra["partial"] = True
            _report(counter, on_progress, t0, extra)
        if cancel and cancel():
            cancelled = True
    finally:
        stop.set()
    _report(counter, on_progress, t0)
    if progress:
        progress(1, tr("Done"))
    return {"freed": counter.freed, "deleted": counter.deleted, "skipped": counter.skipped,
            "cancelled": cancelled, "per": per, "partial": partial}
