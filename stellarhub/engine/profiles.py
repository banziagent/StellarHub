"""Profiles (3.0.0): Normal, Gaming and Quiet. One click gets the PC ready for a game (best performance, the apps the
user chose closed, notifications quiet, StellarHub calm) or saves battery; going back to Normal puts each value back
only if it still is what the profile set: a change the user made meanwhile wins (spec section 3).

    state(ask=False, note=False) -> {active, since, calm, lite, src, simulated, closes?, leftover?}
                                    the engine is the truth (<data>/profiles/active.json). ask: which running apps
                                    each profile would close now (the UI confirms first); note: the main window asks
                                    once at start whether a profile was undone when StellarHub closed
    candidates(pick=False) -> [{exe, name, mem, running, chosen}]  apps the user may add to a profile's list
                              (pick=True: the "Add another app…" file dialog instead: {exe, name} or None)
    restore()     -> {ok, active, steps}            back to Normal (also the quit and session-end hook)
    apply(job, name) (a job)                        switch to 'gaming' | 'quiet' | 'normal'
Not exported: active(), calm(), tick() every 10 s on the Scheduled Tasks loop, restore_left_over() at start (before the
window shows), request(name) for the tray, attach(**hooks). On every change every window hears
SH.emit('profile', {active, calm, lite}).

Safety:
- Write-ahead: active.json says what is about to change BEFORE each change, so a crash at any point is undone at the
  next start (restore_left_over) and, for the notifications, at the next sign-in even if StellarHub never opens again
  (a RunOnce entry that runs `--restore-profile`).
- Only the user's own apps are closed (autopilot._closable), never Windows', security, audio, handheld-control software
  or StellarHub (DENY, the antivirus that Windows Security Center reports), nor whatever is in full screen now. They are
  asked to close (WM_CLOSE); one that still shows a window (unsaved work) is left alone, never killed.
- An isolated test copy (STELLARHUB_ISOLATED=1) only pretends: the state changes, Windows is never touched."""
import ctypes
import json
import os
import re
import threading
import time
from ctypes import wintypes

from .. import config, settings

EXPORTS = {"state", "candidates", "restore"}
JOBS = {"apply"}

NAMES = settings.PROFILE_NAMES
POWER_GUID = {"best": "ded574b5-45a0-4f42-8737-46345c09c238", "efficiency": "961cc777-2547-4f9d-8174-7d86181b8a7a"}
GAMEBAR = r"Software\Microsoft\GameBar"
RUNONCE = r"Software\Microsoft\Windows\CurrentVersion\RunOnce"
RUNONCE_VALUE = "StellarHubProfileRestore"
CLOSE_WAIT = 5.0       # s for the apps to close after WM_CLOSE
TERM_WAIT = 3.0        # s for a windowless (tray) app after terminate()

# never closed, whatever the saved list says (settings.json is a file any program of the user's can edit). Lower case,
# without .exe; a trailing * is a prefix. The antivirus Windows Security Center reports is added at run time.
DENY = ("explorer", "sihost", "ctfmon", "dwm", "shellexperiencehost", "startmenuexperiencehost", "searchhost",
        "textinputhost", "securityhealthsystray", "runtimebroker", "applicationframehost", "msedgewebview2", "audiodg",
        "armourycrate*", "roglivservice", "roglive*", "asusoptimization", "legionspace*", "msi.centralserver",
        "nvdisplay.container", "radeonsoftware", "amdrsserv", "rtkauduservice*",
        "stellarhub*", "python", "pythonw", "py", "pyw",
        "csrss", "winlogon", "lsass", "services", "smss", "svchost", "wininit", "fontdrvhost", "conhost",
        "msmpeng", "nissrv", "securityhealthservice", "mpdefendercoreservice", "smartscreen", "taskmgr", "logonui")

_hooks = {}
_lock = threading.RLock()
_cur = None            # active.json as last read or written ({} when Normal); None: not read yet
_note = [False]        # a profile was undone at start: the main window says so once


def attach(**hooks):
    """Called once by app.py: emit(event, data) to every window, notify(text, title, on_click), is_shown(),
    open_sheet(kind)."""
    _hooks.update(hooks)


# ---------------------------------------------------------------- where the state lives
def _dir():
    """Next to settings.json, like the Scheduled Tasks' state (a copy of the settings gets its own folder)."""
    from . import autopilot
    sp = autopilot._settings_path()
    stem = os.path.splitext(os.path.basename(sp))[0]
    return os.path.join(os.path.dirname(sp), "profiles" if stem == "settings" else stem + "_profiles")


def _file():
    return os.path.join(_dir(), "active.json")


def _pending_file():
    return os.path.join(_dir(), "pending.json")


def _load_json(path):
    try:
        with open(path, encoding="utf-8") as fh:
            d = json.load(fh)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def _save_json(path, data):
    """Atomic, and on disk before the change it announces is made (write-ahead): settings.write_json (a temp file of
    this writer's own, flushed to the disk, and a replace retried while an antivirus or indexer has the file open for
    a moment; a fixed ".tmp" name could be held by the scan of the last write and fail the switch)."""
    settings.write_json(path, data)


def _remove(path):
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def _read():
    d = _load_json(_file())
    if not d or d.get("name") not in ("gaming", "quiet"):
        return None
    for k in ("set", "prev"):
        if not isinstance(d.get(k), dict):
            d[k] = {}
    if not isinstance(d.get("closed"), list):
        d["closed"] = []
    return d


def _save(rec):
    global _cur
    _save_json(_file(), rec)
    _cur = rec


def _record():
    """The profile that is on (active.json), or None."""
    global _cur
    if _cur is None:
        _cur = _read() or {}
    return _cur or None


# ---------------------------------------------------------------- what the UI and the rest of StellarHub ask
def active():
    """'normal', 'gaming' or 'quiet'."""
    r = _record()
    return r["name"] if r else "normal"


def calm():
    """True while a profile with "Calm StellarHub" is on: background work of StellarHub's own waits. No lock: the
    Scheduled Tasks check asks it while holding its own."""
    r = _record()
    return bool(r and r["set"].get("calm"))


def lite():
    r = _record()
    return bool(r and r["set"].get("lite"))


def _brief():
    r = _record()
    return {"active": r["name"] if r else "normal", "calm": calm(), "lite": lite()}


def state(ask=False, note=False):
    """For the top bar, the tray panel and Settings."""
    r = _record()
    out = {**_brief(), "since": r.get("at") if r else None, "src": _source(), "simulated": _simulated()}
    if ask:
        cfg = _config()
        out["closes"] = {n: [a["name"] for a, _procs in _targets(cfg[n]["apps"])] for n in ("gaming", "quiet")}
    if note and _note[0]:
        _note[0] = False
        out["leftover"] = True
    return out


def _emit():
    fn = _hooks.get("emit")
    if fn:
        try:
            fn("profile", _brief())
        except Exception as e:  # noqa: BLE001
            print("[profiles] emit:", e)


def _config():
    from . import autopilot
    return settings.profiles_config(autopilot._settings())


def _simulated():
    """A test copy never touches Windows."""
    return bool(config.ISOLATED)


# ---------------------------------------------------------------- the pieces of Windows a profile changes
def _source():
    """'ac' or 'dc': the power source the PC runs on (a desktop, or unknown: 'ac')."""
    try:
        from . import autopilot
        ac, _pct = autopilot.power()
        return "dc" if ac is False else "ac"
    except Exception:  # noqa: BLE001
        return "ac"


def _overlay_get():
    from . import optimizer
    return optimizer.overlay_get()


def _overlay_set(guid, src=None):
    if _simulated():
        return True
    from . import optimizer
    return optimizer.overlay_set(guid, src)


def _plan_balanced():
    from . import optimizer
    return optimizer.plan_is_balanced()


def _gm_get():
    """Game Mode (HKCU GameBar AutoGameModeEnabled): 0, 1 or None (no value: Windows' default, on)."""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, GAMEBAR) as k:
            return int(winreg.QueryValueEx(k, "AutoGameModeEnabled")[0])
    except FileNotFoundError:
        return None
    except (ValueError, TypeError):
        return None


def _gm_set(v):
    if _simulated():
        return
    import winreg
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, GAMEBAR, 0, winreg.KEY_SET_VALUE) as k:
        if v is None:
            try:
                winreg.DeleteValue(k, "AutoGameModeEnabled")
            except FileNotFoundError:
                pass
        else:
            winreg.SetValueEx(k, "AutoGameModeEnabled", 0, winreg.REG_DWORD, int(v))


def _toast_get():
    from . import autopilot
    return autopilot._toast_get()


def _hold():
    """Windows notifications off through the hold the Scheduled Tasks' mute shares (autopilot.notify_hold)."""
    if _simulated():
        return
    from . import autopilot
    autopilot.notify_hold("profile")


def _release():
    if _simulated():
        return
    from . import autopilot
    autopilot.notify_release("profile")


def _runonce(on):
    """The safety net for the notifications: at the next sign-in Windows runs `StellarHub --restore-profile` once, so
    they come back even if StellarHub never opens again. Removed by a normal restore."""
    if _simulated():
        return
    import winreg
    try:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUNONCE, 0, winreg.KEY_SET_VALUE) as k:
            if on:
                exe, args = config.launch_cmd("--restore-profile")
                winreg.SetValueEx(k, RUNONCE_VALUE, 0, winreg.REG_SZ, f'"{exe}" {args}')
            else:
                try:
                    winreg.DeleteValue(k, RUNONCE_VALUE)
                except FileNotFoundError:
                    pass
    except OSError as e:
        print("[profiles] RunOnce:", e)


def _elevated():
    from . import autopilot
    return autopilot._admin()


# ---------------------------------------------------------------- apps
def _base(exe):
    n = os.path.basename(str(exe or "")).lower()
    return n[:-4] if n.endswith(".exe") else n


def denied(exe):
    """True for what a profile never closes, even if the list has it."""
    n = _base(exe)
    if not n:
        return True
    for d in DENY:
        if (d.endswith("*") and n.startswith(d[:-1])) or n == d:
            return True
    return False


_av_cache = [0.0, frozenset()]


def _av_exes():
    """The antivirus programs Windows Security Center knows (pathToSignedProductExe), as lower-case names without
    .exe. In-process WMI, cached 10 minutes; nothing when WMI can't say (the fixed list still applies)."""
    if _av_cache[0] and time.time() - _av_cache[0] < 600:
        return _av_cache[1]
    names = set()
    try:
        from . import wmi
        for r in wmi.query(r"root\SecurityCenter2", "AntiVirusProduct", ["pathToSignedProductExe", "pathToSignedReportingExe"], timeout=5):
            for k in ("pathToSignedProductExe", "pathToSignedReportingExe"):
                p = os.path.expandvars(str(r.get(k) or ""))
                if p:
                    names.add(_base(p))
    except Exception:  # noqa: BLE001
        pass
    _av_cache[:] = [time.time(), frozenset(names)]
    return _av_cache[1]


_user32 = None


def _u32():
    global _user32
    if _user32 is None:
        u = ctypes.WinDLL("user32", use_last_error=True)
        u.EnumWindows.argtypes = [ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM), wintypes.LPARAM]
        u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        u.GetWindowThreadProcessId.restype = wintypes.DWORD
        u.IsWindowVisible.argtypes = [wintypes.HWND]
        u.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
        u.GetWindow.restype = wintypes.HWND
        u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.GetForegroundWindow.restype = wintypes.HWND
        _user32 = u
    return _user32


def _windows():
    """{pid: [hwnd, ...]} of the visible top-level windows (not owned by another one)."""
    u = _u32()
    out = {}

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(h, _l):
        if u.IsWindowVisible(h) and not u.GetWindow(h, 4):   # GW_OWNER
            pid = wintypes.DWORD()
            u.GetWindowThreadProcessId(h, ctypes.byref(pid))
            out.setdefault(pid.value, []).append(h)
        return True
    u.EnumWindows(cb, 0)
    return out


def _post_close(hwnd):
    _u32().PostMessageW(hwnd, 0x0010, 0, 0)   # WM_CLOSE: as if the user closed it


def _foreground_full_pid():
    """The process in full screen in the foreground right now (it could be the game), or None."""
    try:
        from . import autopilot
        if not autopilot.fullscreen_state():
            return None
        u = _u32()
        h = u.GetForegroundWindow()
        if not h:
            return None
        pid = wintypes.DWORD()
        u.GetWindowThreadProcessId(h, ctypes.byref(pid))
        return pid.value or None
    except Exception:  # noqa: BLE001
        return None


def _procs():
    import psutil
    return list(psutil.process_iter(["name", "pid"]))


def _closable(pr):
    from . import autopilot
    return autopilot._closable(pr)


def _targets(apps):
    """[(app {exe, name}, [processes])] of the listed apps that are running and may be closed: the saved list checked
    again here (shape, at most 30, the denylist, the antivirus), only the user's own processes (autopilot._closable),
    never the one in full screen."""
    wanted = {}
    for a in settings.profile_apps(apps):
        if not denied(a["exe"]):
            wanted[a["exe"].lower()] = a
    if not wanted:
        return []
    found = {}
    for pr in _procs():
        try:
            n = (pr.info.get("name") or "").lower()
        except Exception:  # noqa: BLE001
            continue
        if n in wanted and pr.pid != os.getpid():
            found.setdefault(n, []).append(pr)
    if not found:
        return []
    av, full = _av_exes(), _foreground_full_pid()
    out = []
    for n in wanted:
        if n not in found or _base(n) in av:
            continue
        procs = [pr for pr in found[n] if pr.pid != full and _closable(pr)]
        if procs and not any(pr.pid == full for pr in found[n]):
            out.append((wanted[n], procs))
    return out


def _alive(pr):
    try:
        return pr.is_running() and pr.status() != "zombie"
    except Exception:  # noqa: BLE001
        return False


def _exe_path(procs):
    for pr in procs:
        try:
            p = pr.exe()
            if p:
                return p
        except Exception:  # noqa: BLE001
            continue
    return ""


def _close_apps(targets, progress=None, wait=None, term_wait=None):
    """Graceful close. 1) WM_CLOSE to every visible top-level window of each app; wait up to `wait` s. 2) An app that
    still shows a window (a "Save?" prompt, unsaved work) is left alone. 3) One still running with no window (a tray
    app) is asked to end (terminate), `term_wait` s. Never a forced kill of a windowed app.
    Returns (closed [{exe, name, path}], refused [names])."""
    if _simulated():
        return [{"exe": a["exe"], "name": a["name"], "path": _exe_path(procs)} for a, procs in targets], []
    wait = CLOSE_WAIT if wait is None else wait
    term_wait = TERM_WAIT if term_wait is None else term_wait
    wins = _windows()
    posted = False
    for _a, procs in targets:
        for pr in procs:
            for h in wins.get(pr.pid, []):
                _post_close(h)
                posted = True
    if progress:
        progress(.55, "apps")
    deadline = time.monotonic() + (wait if posted else 0)
    while time.monotonic() < deadline and any(_alive(pr) for _a, procs in targets for pr in procs):
        time.sleep(.2)
    wins = _windows() if posted else wins
    closed, refused, term = [], [], []
    for a, procs in targets:
        left = [pr for pr in procs if _alive(pr)]
        entry = {"exe": a["exe"], "name": a["name"], "path": _exe_path(procs)}
        if not left:
            closed.append(entry)
        elif any(wins.get(pr.pid) for pr in left):
            refused.append(a["name"])          # a window is still up: never killed
        else:
            term.append((a, entry, left))
    if term:
        for _a, _e, left in term:
            for pr in left:
                try:
                    pr.terminate()
                except Exception:  # noqa: BLE001
                    pass
        deadline = time.monotonic() + term_wait
        while time.monotonic() < deadline and any(_alive(pr) for _a, _e, left in term for pr in left):
            time.sleep(.2)
        for a, entry, left in term:
            if any(_alive(pr) for pr in left):
                refused.append(a["name"])
            else:
                closed.append(entry)
    if progress:
        progress(.85, "apps")
    return closed, refused


def _running_exes():
    out = set()
    for pr in _procs():
        try:
            out.add((pr.info.get("name") or "").lower())
        except Exception:  # noqa: BLE001
            continue
    return out


def _reopen(closed, skip=()):
    """"Open them again afterwards": the apps this profile closed whose file is still there and that are not running.
    Never from an elevated StellarHub (they would start as administrator). Returns how many were opened."""
    if not closed or _elevated():
        return 0
    running, n = _running_exes(), 0
    for c in closed:
        exe, path = str(c.get("exe") or "").lower(), str(c.get("path") or "")
        if not exe or exe in skip or exe in running or denied(exe) or not path.lower().endswith(".exe"):
            continue
        if os.path.basename(path).lower() != exe or not os.path.isfile(path):
            continue
        try:
            if not _simulated():
                os.startfile(path)
            n += 1
        except OSError as e:
            print("[profiles] reopen:", e)
    return n


# ---------------------------------------------------------------- apply and restore
def _step(k, st, **kw):
    return {"k": k, "st": st, **kw}


def apply(job, name, ask=False):
    """Switches to a profile (a job: graceful closes take a few seconds). The same profile again changes nothing;
    another one goes through Normal first (never a stacked state). ask: when it would close running apps, nothing
    changes yet and the main window asks first (opensheet 'profile:<name>'; the tray panel and the top bar send it,
    the confirmation then applies without it)."""
    if name not in NAMES:
        raise ValueError(f"unknown profile: {name!r}")
    if ask and _ask_first(name):
        return {"ok": True, "asked": True, "active": active(), "steps": [], **_counts([])}
    prog = (lambda p, step=None: job.progress(p, step=step)) if job is not None else None
    return _switch(name, prog)


def _ask_first(name):
    """True when switching to `name` would close running apps and the main window was asked to confirm."""
    if name == "normal" or active() == name or not _hooks.get("open_sheet"):
        return False
    names = [a["name"] for a, _p in _targets(_config()[name]["apps"])]
    if not names:
        return False
    _hooks["open_sheet"]("profile:" + name)
    return True


def _counts(steps):
    a = next((s for s in steps if s.get("k") == "apps"), None)
    return {"closed": a["n"] if a else 0, "refused": a["refused"] if a else []}


def _switch(name, prog=None):
    global _cur
    if not _lock.acquire(timeout=30):
        return {"ok": False, "active": active(), "steps": [_step("busy", "bad")], **_counts([])}
    try:
        _cur = _read() or {}
        cur = _record()
        if cur and cur["name"] == name:
            return {"ok": True, "active": name, "steps": [], "again": True, **_counts([])}
        if not cur and name == "normal":
            _settle_stale()
            return {"ok": True, "active": "normal", "steps": [], "again": True, **_counts([])}
        steps = []
        cfg = _config()
        if cur:   # Gaming -> Quiet: back to Normal first (the apps the next one closes are not reopened)
            if prog:
                prog(.05, "restore")
            skip = {a["exe"].lower() for a in cfg[name]["apps"]} if name in cfg else set()
            steps += _restore_locked(reopen=True, skip=skip)["steps"]
        if name == "normal":
            _emit()
            return {"ok": True, "active": "normal", "steps": steps, **_counts([])}
        p = cfg[name]
        rec = {"v": 1, "name": name, "at": time.time(), "set": {"calm": bool(p.get("calm")), "lite": bool(p.get("lite")),
               "reopen": bool(p.get("reopen"))}, "prev": {}, "closed": [], "seen": []}
        _save(rec)          # write-ahead: from here a crash is undone at the next start
        _emit()             # StellarHub calms down at once
        if prog:
            prog(.1, "power")
        steps.append(_power_step(rec, p))
        if p.get("gameMode"):
            steps.append(_gamemode_step(rec))
        if p.get("mute"):
            steps.append(_mute_step(rec))
        if prog:
            prog(.3, "apps")
        targets = _targets(p.get("apps"))
        if targets:
            rec["closed"] = [{"exe": a["exe"], "name": a["name"], "path": _exe_path(procs)} for a, procs in targets]
            _save(rec)      # what may be closed, before closing (a crash mid-close still reopens them)
            closed, refused = _close_apps(targets, prog)
            rec["closed"] = closed
            _save(rec)
            steps.append(_step("apps", "warn" if refused else "ok", n=len(closed), refused=refused))
        if prog:
            prog(1, "done")
        _emit()
        return {"ok": True, "active": name, "steps": steps, **_counts(steps)}
    finally:
        _lock.release()


def _power_step(rec, p):
    want = POWER_GUID.get(p.get("power"))
    if not want:
        return _step("power", "keep")
    try:
        if _plan_balanced() is False:
            return _step("power", "skip", why="plan")   # "Your power plan decides the power mode."
        rec["set"]["power"] = want
        _power_source(rec, _source())
        return _step("power", "ok")
    except Exception as e:  # noqa: BLE001
        print("[profiles] power:", e)
        return _step("power", "bad")


def _power_source(rec, src):
    """Sets the profile's power mode for the source the PC runs on, once per source (tick() calls it again when the
    PC is plugged in or unplugged). What was there is kept to put back."""
    want = rec["set"].get("power")
    if not want or src in rec.setdefault("seen", []):
        return
    rec["seen"].append(src)
    now = _overlay_get()
    prev = ((now.get("now") if now.get("src") == src else None) or now.get(src) or "").lower()
    if prev and prev != want:
        rec["prev"].setdefault("overlay", {})[src] = prev
        rec["set"].setdefault("overlay", {})[src] = want
        _save(rec)          # write-ahead
        _overlay_set(want)
    else:
        _save(rec)


def _gamemode_step(rec):
    try:
        if _gm_get() == 0:      # None (no value) is Windows' default: on
            rec["prev"]["gameMode"] = 0
            rec["set"]["gameMode"] = 1
            _save(rec)
            _gm_set(1)
        return _step("gameMode", "ok")
    except OSError as e:
        print("[profiles] Game Mode:", e)
        return _step("gameMode", "skip", why="unsupported")


def _mute_step(rec):
    try:
        rec["prev"]["toast"] = _toast_get()
        rec["set"]["toast"] = 0
        rec["runonce"] = True
        _save(rec)
        _runonce(True)
        _hold()
        return _step("mute", "ok")
    except OSError as e:
        print("[profiles] notifications:", e)
        return _step("mute", "bad")


def restore(reopen=True):
    """Back to Normal. Safe at any time, from any thread, and more than once (quit, session end). reopen=False: the
    apps it closed stay closed (Windows is ending the session, or this is the restore of a crash)."""
    global _cur
    if not _lock.acquire(timeout=15):
        return {"ok": False, "active": active(), "steps": [_step("busy", "bad")]}
    try:
        _cur = _read() or {}
        if not _record():
            # an active.json that can't be read (cut short by a power loss, or a profile this version doesn't know)
            # has nothing to put back: it goes, or every start said "returned to Normal" again
            try:
                _remove(_file())
            except OSError as e:
                print("[profiles] unreadable record:", e)
            _settle_stale()
            return {"ok": True, "active": "normal", "steps": []}
        out = _restore_locked(reopen=reopen)
        _emit()
        return out
    finally:
        _lock.release()


def _settle_stale():
    """Nothing is on, but a hold of the notifications was left (a crash between two steps): let it go."""
    try:
        from . import autopilot
        if "profile" in autopilot._owners(autopilot._load(autopilot._mute_file(), None)):
            _release()
            _runonce(False)
    except Exception as e:  # noqa: BLE001
        print("[profiles] stale hold:", e)


def _restore_locked(reopen=True, skip=()):
    """Puts back each value only if it still is what the profile set. Every step is tried even if one fails."""
    global _cur
    rec = _record()
    if not rec:
        return {"ok": True, "active": "normal", "steps": []}
    s, prev, steps = rec["set"], rec["prev"], []
    src = _source()
    for k, set_guid in dict(s.get("overlay") or {}).items():
        try:
            back = (prev.get("overlay") or {}).get(k)
            now = _overlay_get()
            cur = ((now.get("now") if now.get("src") == k else None) or now.get(k) or "").lower()
            if not back or cur != set_guid:
                continue                          # the user changed it meanwhile: theirs wins
            try:
                _overlay_set(back, None if k == src else k)
            except PermissionError:
                _pending_add(k, set_guid, back)    # the other source, not administrator: when the PC runs on it (tick)
        except Exception as e:  # noqa: BLE001
            print("[profiles] restore power:", e)
            steps.append(_step("power", "bad"))
    if "gameMode" in s:
        try:
            if _gm_get() == s["gameMode"]:
                _gm_set(prev.get("gameMode"))
        except OSError as e:
            print("[profiles] restore Game Mode:", e)
    if "toast" in s:
        try:
            _release()
        except OSError as e:
            print("[profiles] restore notifications:", e)
            steps.append(_step("mute", "bad"))
    if rec.get("runonce"):
        _runonce(False)
    opened = _reopen(rec.get("closed") or [], skip) if reopen and s.get("reopen") else 0
    _remove(_file())
    _cur = {}
    steps.append(_step("restore", "ok", opened=opened))
    return {"ok": not any(x["st"] == "bad" for x in steps), "active": "normal", "steps": steps}


# ---------------------------------------------------------------- the other power source, later
def _pending_add(src, set_guid, back):
    d = _load_json(_pending_file()) or {}
    if not isinstance(d.get("overlay"), dict):
        d["overlay"] = {}
    d["overlay"][src] = {"set": set_guid, "prev": back}
    _save_json(_pending_file(), d)


def _settle_pending():
    """A power mode the restore couldn't reach (it belonged to the other power source and StellarHub is not
    administrator): put back once the PC runs on that source, if it still is what the profile set."""
    if not os.path.exists(_pending_file()):
        return
    d = _load_json(_pending_file()) or {}
    ov = d.get("overlay") if isinstance(d.get("overlay"), dict) else {}
    src = _source()
    e = ov.get(src)
    if isinstance(e, dict):
        try:
            now = _overlay_get()
            if ((now.get("now") if now.get("src") == src else None) or now.get(src) or "").lower() == e.get("set"):
                _overlay_set(e.get("prev"))
        except Exception as ex:  # noqa: BLE001
            print("[profiles] pending power:", ex)
            return
        ov.pop(src, None)
    if ov:
        _save_json(_pending_file(), {"overlay": ov})
    else:
        _remove(_pending_file())


# ---------------------------------------------------------------- start, tick, tray
def restore_left_over(headless=False):
    """At start: a profile still marked active (a crash, or StellarHub quit while it was on) is undone first; the
    main window says so once (state(note=True)). headless (`--restore-profile` from RunOnce at sign-in): undone
    without a word. The apps it closed stay closed. Returns the restore's result, or None when there was nothing."""
    try:
        _settle_pending()
    except Exception as e:  # noqa: BLE001
        print("[profiles] pending:", e)
    if not os.path.exists(_file()):
        _settle_stale()
        return None
    out = restore(reopen=False)
    if not headless and (out or {}).get("steps"):   # (an unreadable record undid nothing: nothing to say)
        _note[0] = True
    return out


def tick():
    """Every 10 s on the Scheduled Tasks thread: the power source changed while a profile is on (its power mode is
    set for the new source too), or a power mode is waiting to be put back. Never waits for an apply that runs (the
    Scheduled Tasks lock is held here)."""
    if not _lock.acquire(blocking=False):
        return None
    try:
        _settle_pending()
        rec = _record()
        if rec and rec["set"].get("power"):
            _power_source(rec, _source())
    finally:
        _lock.release()
    return None


def request(name):
    """The tray's "Gaming profile" / "Quiet profile" (on its own thread). When it would close running apps the main
    window asks first (opensheet 'profile:<name>'); otherwise it switches, and says so in a notification when the
    window is not on screen."""
    if name not in NAMES:
        return None
    if _ask_first(name):
        return {"asked": True}
    out = _switch(name)
    shown = _hooks.get("is_shown")
    if _hooks.get("notify") and not (shown and shown()):
        try:
            _hooks["notify"](summary(out), "StellarHub", None)
        except Exception as e:  # noqa: BLE001
            print("[profiles] notify:", e)
    return out


def summary(out):
    """One line for a Windows notification, in the interface language."""
    from ..i18n import tr
    out = out or {}
    head = {"gaming": tr("Gaming profile on"), "quiet": tr("Quiet profile on")}.get(out.get("active"), tr("Back to normal. Everything is as it was."))
    parts = [head]
    n = out.get("closed") or 0
    if n:
        parts.append(tr("1 app closed") if n == 1 else tr("{n} apps closed", n=n))
    for app in out.get("refused") or []:
        parts.append(tr("{app} didn’t close: it may have unsaved work.", app=app))
    for s in out.get("steps") or []:
        if s.get("k") == "power" and s.get("st") == "bad":
            parts.append(tr("Couldn’t change the power mode. The rest is on."))
        elif s.get("k") == "power" and s.get("st") == "skip":
            parts.append(tr("Your power plan decides the power mode."))
    return " · ".join(parts)


# ---------------------------------------------------------------- Settings > Profiles: the picker
def candidates(pick=False):
    """The apps the user may add: their own processes with a visible window, outside the Windows folder, not
    StellarHub nor anything never closed, by memory (largest first), plus the apps already chosen. pick=True: the
    "Add another app…" file dialog (.exe only) instead: {exe, name}, {error}, or None (cancelled)."""
    if pick:
        return _pick()
    import psutil
    cfg = _config()
    chosen = {}
    for n in ("gaming", "quiet"):
        for a in cfg[n]["apps"]:
            chosen.setdefault(a["exe"].lower(), a)
    try:
        wins = _windows()
    except Exception:  # noqa: BLE001
        wins = {}
    seen, av = {}, _av_exes()
    for pr in _procs():
        try:
            n = (pr.info.get("name") or "").lower()
            if not n.endswith(".exe") or denied(n) or _base(n) in av or (pr.pid not in wins and n not in seen):
                continue
            if n in seen:
                seen[n]["mem"] += pr.memory_info().rss
                continue
            if pr.pid == os.getpid() or not _closable(pr):
                continue
            path = pr.exe()
            seen[n] = {"exe": pr.info.get("name"), "name": _display(path, n), "mem": pr.memory_info().rss, "running": True}
        except (psutil.Error, OSError):
            continue
    out = sorted(seen.values(), key=lambda x: -x["mem"])
    for k, a in chosen.items():
        if k not in seen:
            out.append({"exe": a["exe"], "name": a["name"], "mem": 0, "running": False})
    for x in out:
        x["chosen"] = x["exe"].lower() in chosen
    return out[:80]


def _display(path, exe):
    try:
        from .monitor import _file_desc
        d = _file_desc(path) if path else None
    except Exception:  # noqa: BLE001
        d = None
    d = (d or "").strip()
    return d[:80] if d else _base(exe)[:80]


_EXE = re.compile(r"^[\w .()+-]{1,64}\.exe$", re.I)


def _pick():
    try:
        import webview
        from ..i18n import tr
        w = webview.windows[0]
        r = w.create_file_dialog(webview.OPEN_DIALOG, file_types=(tr("Programs") + " (*.exe)",))
    except Exception:  # noqa: BLE001
        return None
    if not r:
        return None
    path = r[0] if isinstance(r, (list, tuple)) else r
    exe = os.path.basename(str(path))
    if not _EXE.match(exe):
        return {"error": "name"}
    if denied(exe):
        return {"error": "denied", "exe": exe}
    return {"exe": exe, "name": _display(path, exe)}
