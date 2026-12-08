"""Shutting down, restarting and sleeping the PC (3.4.0): the one place StellarHub does it, and the guard that stops an
installer from restarting the PC by itself (issue #35, Discussion #39).

Rules:
  * StellarHub never restarts or shuts the PC down without an explicit yes. The only exception is an action the user
    set up (a time in "Shut down or restart at a time", a routine's power step or its "When it finishes: shut down",
    the driver page's "Restart in 1 minute"), and even then a countdown shows first, with Postpone and Cancel.
  * While StellarHub installs, updates or uninstalls something (guard()), a restart or shutdown that an installer
    starts with a countdown (msiexec without /norestart, a vendor's setup.exe, `shutdown /r /t 30`...) is stopped
    with AbortSystemShutdown as soon as it appears, polled twice a second until GRACE seconds after the last one ends.
    Windows has no way to ASK whether a countdown is pending: aborting it is the only way to see it, and a countdown can
    be a few seconds long, so it is stopped first and the user is then offered to restart ([Restart now] [Later]).
    An installer that restarts with no countdown at all (ExitWindowsEx, or a 0 s countdown) can't be stopped by
    anyone: that is why the updaters also pass the installer's own "don't restart" switch where it is known to be safe.
  * The action itself never forces programs closed: `shutdown /s /t 0` (a countdown above 0 makes shutdown.exe imply
    /f, which closes programs without letting them save). A program with unsaved work can still stop it.

Scheduled action ("plan", Discussion #39): {id, what: off|restart|sleep, at (epoch s), repeat: once|daily, time "HH:MM"}.
WARN seconds before, a countdown starts (a Windows notification, the window shows its sheet: Postpone 10 min, Cancel,
Do it now). It runs on this process's own timer thread, which exists only while something is pending. A plan that comes
due while the PC slept or StellarHub was closed is never run late (more than LATE seconds): a one-time one is dropped and
said so, a daily one moves to the next day. When StellarHub quits with a shutdown or restart pending, Windows is handed
the same moment (`shutdown /s /t <seconds left>`, its own countdown, which StellarHub stops again at its next start and
takes back): a plan is not lost because StellarHub was closed. Sleep can't be handed over (only StellarHub does it).

Exports: status(), schedule(what, mode, value, repeat), cancel(which), postpone(minutes), act_now(), restart_now(),
dismiss(). For the engine: guard(label), request(what, seconds, source, name), restart_needed(source), attach(**hooks),
start(), quit_hand_over(). State: <data>/power/state.json."""
import ctypes
import json
import os
import subprocess
import threading
import time
import uuid
from contextlib import contextmanager
from ctypes import wintypes
from datetime import datetime, timedelta

from .. import config
from ..i18n import tr

EXPORTS = {"status", "schedule", "cancel", "postpone", "act_now", "restart_now", "dismiss"}
JOBS = set()

NO_WINDOW = 0x08000000
WHATS = ("off", "restart", "sleep")
WARN = 300            # s: a scheduled action's countdown starts this long before it
POSTPONE = 600        # s: Postpone 10 min
MIN_COUNT = 60        # s: a routine's restart or shutdown never comes with less warning than this
LATE = 120            # s: a time that passed more than this long ago (the PC slept, StellarHub was closed) is not run
GRACE = 45            # s: the guard keeps watching this long after the last installation ends
POLL = .5             # s: the guard's check (one call into Windows; nothing is started)
BUSY_WAIT = 120       # s: a restart or shutdown due while StellarHub still installs waits this long, then looks again
BUSY_TRIES = 15       # ...this many times (30 min) before it goes ahead anyway
NOTICE_GAP = 60       # s: one "an installer tried to restart" notice per minute at most
MAX_AHEAD = 7 * 86400  # a scheduled time is at most a week ahead

_lock = threading.RLock()
_hooks = {}
_plan = None          # the scheduled action (Discussion #39), saved
_count = None         # the countdown running now: {what, at, source, name, postpone, plan, tries}
_needed = None        # a restart would finish something: {source, at}
_notice = None        # the last restart or shutdown the guard stopped: {at, label}
_installs = []        # labels of the installations running now (guard)
_guard_until = 0.0
_watcher = None
_timer = None
_wake = threading.Event()
_own = False          # StellarHub armed Windows' own countdown (quitting): the guard must not stop it
_loaded = False


def attach(**hooks):
    """Called once by app.py: emit(event, data) to every window, notify(text, title, on_click), is_shown(),
    open_sheet(kind)."""
    _hooks.update(hooks)


def _emit(kind, **data):
    fn = _hooks.get("emit")
    if fn:
        try:
            fn("powerctl", {"kind": kind, **data})
        except Exception as e:  # noqa: BLE001
            print("[powerctl emit]", e)


def _notify(text, sheet=None):
    fn = _hooks.get("notify")
    if not fn:
        return
    op = _hooks.get("open_sheet")
    try:
        fn(text, "StellarHub", on_click=(lambda: op(sheet)) if (op and sheet) else None)
    except Exception as e:  # noqa: BLE001
        print("[powerctl notify]", e)


def _show(sheet):
    """Brings the window up with this sheet (a countdown must be seen to be cancelled)."""
    op = _hooks.get("open_sheet")
    if op:
        try:
            op(sheet)
        except Exception as e:  # noqa: BLE001
            print("[powerctl show]", e)


# ---------------------------------------------------------------- the calls into Windows (tests replace these)
def _real():
    """A test copy (STELLARHUB_ISOLATED=1) or a test run (STELLARHUB_NO_POWER=1) never really shuts anything down."""
    return not (config.ISOLATED or os.environ.get("STELLARHUB_NO_POWER") == "1")


def _shutdown_exe(args):
    """shutdown.exe with these arguments. True when it ran (in a test copy it is only written to the log)."""
    if not _real():
        print("[powerctl] would run: shutdown", " ".join(args))
        return True
    try:
        subprocess.run(["shutdown", *args], creationflags=NO_WINDOW, timeout=30)
        return True
    except Exception as e:  # noqa: BLE001
        print("[powerctl] shutdown:", e)
        return False


def _suspend():
    if not _real():
        print("[powerctl] would sleep")
        return True
    try:
        f = ctypes.WinDLL("powrprof").SetSuspendState
        f.argtypes = [wintypes.BOOLEAN, wintypes.BOOLEAN, wintypes.BOOLEAN]
        f.restype = wintypes.BOOLEAN
        return bool(f(False, False, False))
    except Exception as e:  # noqa: BLE001
        print("[powerctl] sleep:", e)
        return False


class _LUID(ctypes.Structure):
    _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]


class _LUID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Luid", _LUID), ("Attributes", wintypes.DWORD)]


class _TOKEN_PRIVILEGES(ctypes.Structure):
    _fields_ = [("PrivilegeCount", wintypes.DWORD), ("Privileges", _LUID_AND_ATTRIBUTES * 1)]


_priv_done = False


def _shutdown_privilege():
    """SeShutdownPrivilege enabled in this process's token (AbortSystemShutdown needs it; every user has it, disabled)."""
    global _priv_done
    if _priv_done:
        return True
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    adv.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    adv.OpenProcessToken.restype = wintypes.BOOL
    adv.LookupPrivilegeValueW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.POINTER(_LUID)]
    adv.LookupPrivilegeValueW.restype = wintypes.BOOL
    adv.AdjustTokenPrivileges.argtypes = [wintypes.HANDLE, wintypes.BOOL, ctypes.POINTER(_TOKEN_PRIVILEGES), wintypes.DWORD,
                                          ctypes.c_void_p, ctypes.c_void_p]
    adv.AdjustTokenPrivileges.restype = wintypes.BOOL
    tok = wintypes.HANDLE()
    if not adv.OpenProcessToken(k32.GetCurrentProcess(), 0x0020 | 0x0008, ctypes.byref(tok)):  # ADJUST_PRIVILEGES | QUERY
        return False
    try:
        tp = _TOKEN_PRIVILEGES()
        tp.PrivilegeCount = 1
        if not adv.LookupPrivilegeValueW(None, "SeShutdownPrivilege", ctypes.byref(tp.Privileges[0].Luid)):
            return False
        tp.Privileges[0].Attributes = 0x2  # SE_PRIVILEGE_ENABLED
        ok = adv.AdjustTokenPrivileges(tok, False, ctypes.byref(tp), 0, None, None)
        _priv_done = bool(ok) and ctypes.get_last_error() == 0
        return _priv_done
    finally:
        k32.CloseHandle(tok)


def _abort_api():
    """AbortSystemShutdownW on this PC: True when a restart or shutdown was counting down and is now stopped (when
    none is, Windows answers ERROR_NO_SHUTDOWN_IN_PROGRESS and nothing changes)."""
    if not _real():
        return False
    try:
        _shutdown_privilege()
        f = ctypes.WinDLL("advapi32", use_last_error=True).AbortSystemShutdownW
        f.argtypes = [wintypes.LPCWSTR]
        f.restype = wintypes.BOOL
        return bool(f(None))
    except Exception as e:  # noqa: BLE001
        print("[powerctl] abort:", e)
        return False


# ---------------------------------------------------------------- state
def _data_dir():
    sp = config.SETTINGS
    stem = os.path.splitext(os.path.basename(sp))[0]
    return os.path.join(os.path.dirname(sp), "power" if stem == "settings" else stem + "_power")


def _state_file():
    return os.path.join(_data_dir(), "state.json")


def _load():
    global _loaded, _plan, _count
    if _loaded:
        return
    _loaded = True
    try:
        with open(_state_file(), encoding="utf-8") as fh:
            d = json.load(fh)
    except (OSError, ValueError):
        return
    if not isinstance(d, dict):
        return
    p, c = d.get("plan"), d.get("count")
    if isinstance(p, dict) and p.get("what") in WHATS and isinstance(p.get("at"), (int, float)):
        _plan = p
    if isinstance(c, dict) and c.get("what") in WHATS and isinstance(c.get("at"), (int, float)):
        _count = c


def _save():
    try:
        os.makedirs(_data_dir(), exist_ok=True)
        tmp = _state_file() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"plan": _plan, "count": _count}, fh)
        os.replace(tmp, _state_file())
    except OSError as e:
        print("[powerctl] save:", e)


def _hm_next(hm, after):
    """The next time HH:MM comes after the epoch `after` (local time)."""
    h, m = (int(x) for x in hm.split(":"))
    base = datetime.fromtimestamp(after)
    t = base.replace(hour=h, minute=m, second=0, microsecond=0)
    if t.timestamp() <= after:
        t += timedelta(days=1)
    return t.timestamp()


def _valid_hm(v):
    try:
        h, m = str(v).split(":")
        return 0 <= int(h) < 24 and 0 <= int(m) < 60 and len(m) == 2
    except (ValueError, TypeError):
        return False


def _hm(at):
    return datetime.fromtimestamp(at).strftime("%H:%M")


def _public():
    def c(x):
        return None if not x else {k: x.get(k) for k in ("what", "at", "source", "name", "postpone", "plan", "busy")}
    return {"plan": dict(_plan) if _plan else None, "count": c(_count), "installing": bool(_installs),
            "needed": dict(_needed) if _needed else None, "notice": dict(_notice) if _notice else None,
            "now": time.time(), "warn": WARN}


def status():
    with _lock:
        _load()
        return _public()


def _changed():
    _save()
    _emit("state", **_public())
    tray = _hooks.get("tray_refresh")
    if tray:
        try:
            tray()
        except Exception:
            pass


# ---------------------------------------------------------------- the scheduled action (Discussion #39)
def schedule(what, mode="at", value=None, repeat="once"):
    """what: off | restart | sleep. mode 'at' with value "HH:MM" (the next time it comes), or 'in' with value minutes
    (1 to 1440). repeat: once | daily (only with 'at'). Replaces the plan there was. Returns status()."""
    global _plan, _count
    if what not in WHATS:
        raise ValueError("what")
    now = time.time()
    if mode == "in":
        try:
            mins = float(value)
        except (TypeError, ValueError):
            raise ValueError("value") from None
        if not 1 <= mins <= 1440:
            raise ValueError("value")
        at, hm, repeat = now + mins * 60, None, "once"
    elif mode == "at":
        if not _valid_hm(value):
            raise ValueError("value")
        hm = str(value)
        at = _hm_next(hm, now + 30)   # a time a few seconds away is tomorrow's, never "right now"
    else:
        raise ValueError("mode")
    with _lock:
        _load()
        if _count and _count.get("plan"):
            _count = None
        _plan = {"id": uuid.uuid4().hex[:8], "what": what, "at": round(at), "repeat": "daily" if repeat == "daily" and hm else "once",
                 "time": hm, "made": round(now)}
        _changed()
    _kick()
    return status()


def _next_of_plan(after):
    """The plan after an occurrence ended (ran, cancelled, missed): a daily one moves to its next day, a one-time one
    is gone."""
    global _plan
    if _plan and _plan.get("repeat") == "daily" and _valid_hm(_plan.get("time")):
        _plan = dict(_plan, at=round(_hm_next(_plan["time"], after + 60)))
        _plan.pop("handed", None)
    else:
        _plan = None


def cancel(which="count"):
    """which 'count': the countdown on screen (of a daily plan only this time is skipped); 'plan': the scheduled action
    altogether (and its countdown)."""
    global _count, _plan
    with _lock:
        _load()
        c = _count
        if which == "plan":
            if c and c.get("plan"):
                _count = None
            _plan = None
        elif c:
            _count = None
            if c.get("plan") and _plan:
                _next_of_plan(c["at"])
        _changed()
    _emit("clear")
    _kick()
    return status()


def postpone(minutes=10):
    """The countdown (and a plan's time) moves `minutes` later, counted from now. The sheet closes and comes back
    WARN seconds before the new time."""
    global _count, _plan
    with _lock:
        _load()
        if not _count or not _count.get("postpone", True):
            return status()
        at = round(time.time() + max(1, min(120, float(minutes or 10))) * 60)
        _count = dict(_count, at=at, shown=False, busy=False)
        if _count.get("plan") and _plan:
            _plan = dict(_plan, at=at)
        _changed()
    _emit("clear")
    _kick()
    return status()


def act_now():
    """"Do it now" in the countdown: the user said so."""
    with _lock:
        _load()
        c = _count
    if not c:
        return False
    _run(c, forced=True)
    return True


def restart_now():
    """[Restart now] after something asked for a restart: the click is the user's yes. Programs are asked to close, not
    forced (one with unsaved work can still say no)."""
    global _needed
    with _lock:
        _needed = None
    return _execute("restart")


def dismiss():
    """[Later]: the restart notice is put away (Windows' own "restart pending" stays as it is)."""
    global _needed, _notice
    with _lock:
        _needed = None
        _notice = None
    _emit("state", **status())
    return True


def request(what, seconds=MIN_COUNT, source="routine", name="", postpone=True):
    """An action the user set up elsewhere (a routine's step, "When it finishes", the driver page's Restart in 1 minute):
    a countdown of at least MIN_COUNT seconds with Postpone and Cancel, then the action. Returns the moment (epoch)."""
    if what not in WHATS:
        raise ValueError("what")
    global _count
    with _lock:
        _load()
        at = round(time.time() + max(MIN_COUNT, int(float(seconds or 0))))
        _count = {"what": what, "at": at, "source": str(source), "name": str(name or "")[:120], "postpone": bool(postpone),
                  "plan": False, "tries": 0, "shown": True}
        _changed()
    _start_count()
    _kick()
    return at


def _start_count():
    """The countdown is shown: a Windows notification (the window may be hidden) and the sheet in the window."""
    with _lock:
        c = dict(_count) if _count else None
    if not c:
        return
    _emit("count", **{k: c.get(k) for k in ("what", "at", "source", "name", "postpone", "plan")})
    secs = max(0, int(c["at"] - time.time()))
    mins = max(1, round(secs / 60))
    text = {"off": tr("The PC will shut down in {n} min. Open StellarHub to postpone or cancel it.", n=mins),
            "restart": tr("The PC will restart in {n} min. Open StellarHub to postpone or cancel it.", n=mins),
            "sleep": tr("The PC will go to sleep in {n} min. Open StellarHub to postpone or cancel it.", n=mins)}[c["what"]]
    if secs < 90:
        text = {"off": tr("The PC will shut down in {n} s. Open StellarHub to postpone or cancel it.", n=secs),
                "restart": tr("The PC will restart in {n} s. Open StellarHub to postpone or cancel it.", n=secs),
                "sleep": tr("The PC will go to sleep in {n} s. Open StellarHub to postpone or cancel it.", n=secs)}[c["what"]]
    _notify(text, "power")
    _show("power")


def _execute(what):
    """The action itself. Nothing forced: see the module's docstring."""
    print(f"[powerctl] {what}", flush=True)
    if what == "sleep":
        threading.Thread(target=_suspend, daemon=True, name="power-sleep").start()
        return True
    return _shutdown_exe(["/s" if what == "off" else "/r", "/t", "0"])


def _run(c, forced=False):
    """The countdown reached 0 (or Do it now). A shutdown or restart while StellarHub still installs something waits for
    it (BUSY_WAIT at a time, BUSY_TRIES times) unless the user pressed Do it now."""
    global _count
    with _lock:
        if _count is not c and _count != c:
            return
        if not forced and c["what"] != "sleep" and _installs and c.get("tries", 0) < BUSY_TRIES:
            _count = dict(c, at=round(time.time() + BUSY_WAIT), tries=c.get("tries", 0) + 1, busy=True)
            _changed()
            _emit("count", **{k: _count.get(k) for k in ("what", "at", "source", "name", "postpone", "plan", "busy")})
            return
        _count = None
        if c.get("plan"):
            _next_of_plan(time.time())
        _changed()
    _emit("clear")
    _execute(c["what"])


# ---------------------------------------------------------------- the timer
def _due():
    """(seconds until the next thing to do, what it is) under the lock: 'show' the countdown, 'run' the action, or
    'warn' (a plan's countdown starts)."""
    now = time.time()
    if _count:
        if not _count.get("shown"):
            return _count["at"] - WARN - now, "show"
        return _count["at"] - now, "run"
    if _plan:
        return _plan["at"] - WARN - now, "warn"
    return None, None


def _step():
    """One look: does what is due. Returns how long to sleep, or None when nothing is pending."""
    global _count
    with _lock:
        _load()
        wait, kind = _due()
        if kind is None:
            return None
        now = time.time()
        x = _plan if kind == "warn" else _count
        if now - x["at"] > LATE:
            # the PC slept (or StellarHub was closed) through it: never run late
            if kind != "warn":
                _count = None
            if kind == "warn" or x.get("plan"):
                _next_of_plan(now)
            _changed()
            _emit("clear")
            _missed(x)
            return 0
        if wait > 0:
            return min(wait, 30)
        if kind == "run":
            c = _count
        else:
            if kind == "warn":
                _count = {"what": _plan["what"], "at": _plan["at"], "source": "plan", "name": "", "postpone": True,
                          "plan": True, "tries": 0}
            _count["shown"] = True
            _changed()
            c = None
    if c is None:
        _start_count()
    else:
        _run(c)
    return 0


def _missed(x):
    when = _hm(x["at"])
    text = {"off": tr("The shutdown set for {time} didn't happen: the PC was asleep or StellarHub was closed.", time=when),
            "restart": tr("The restart set for {time} didn't happen: the PC was asleep or StellarHub was closed.", time=when),
            "sleep": tr("Sleep set for {time} didn't happen: the PC was asleep or StellarHub was closed.", time=when)}[x["what"]]
    _notify(text)
    _emit("missed", what=x["what"], at=x["at"])


def _loop():
    global _timer
    while True:
        try:
            wait = _step()
        except Exception as e:  # noqa: BLE001
            print("[powerctl timer]", e)
            wait = 30
        if wait is None:
            with _lock:
                if _due()[1] is None:
                    _timer = None
                    return
            continue
        if wait > 0:
            _wake.wait(wait)
            _wake.clear()


def _kick():
    """Wakes the timer, or starts it when something is pending."""
    global _timer
    with _lock:
        _load()
        if _due()[1] is None:
            _wake.set()
            return
        if _timer is None or not _timer.is_alive():
            _timer = threading.Thread(target=_loop, daemon=True, name="powerctl")
            _timer.start()
            return
    _wake.set()


def start():
    """At StellarHub's start (app.py): a shutdown handed to Windows when it last quit is taken back (StellarHub shows the
    countdown again), then the timer runs if anything is pending."""
    global _count, _own
    with _lock:
        _load()
        handed = bool((_plan or {}).get("handed") or (_count or {}).get("handed"))
        if _count:
            _count["shown"] = False   # this run of StellarHub shows it again
        if handed:
            _abort_api()
            if _plan:
                _plan.pop("handed", None)
            if _count:
                _count.pop("handed", None)
            _save()
        _own = False
    _kick()
    return status()


def quit_hand_over():
    """StellarHub is quitting: a shutdown or restart still pending is handed to Windows, whose own countdown ends at the
    same moment (StellarHub takes it back at its next start). Not for sleep. Returns the seconds handed, or None."""
    global _own
    with _lock:
        _load()
        c = _count if _count and _count["what"] != "sleep" else None
        p = _plan if _plan and _plan["what"] != "sleep" else None
        x = c or p
        if not x:
            return None
        secs = int(x["at"] - time.time())
        if secs < -LATE:
            return None
        secs = max(30, secs)
        _own = True
        x["handed"] = True
        _save()
    when = _hm(x["at"])
    msg = (tr("StellarHub: the PC restarts at {time}. To cancel it, open StellarHub.", time=when) if x["what"] == "restart"
           else tr("StellarHub: the PC shuts down at {time}. To cancel it, open StellarHub.", time=when))
    _shutdown_exe(["/r" if x["what"] == "restart" else "/s", "/t", str(min(secs, 315359999)), "/c", msg[:500]])
    return secs


def pending():
    """True while a scheduled action or a countdown waits (the tray menu shows Cancel)."""
    with _lock:
        _load()
        return bool(_plan or _count)


# ---------------------------------------------------------------- the guard (issue #35)
@contextmanager
def guard(label=""):
    """Around every installation, update or uninstall StellarHub runs: a restart or shutdown started meanwhile (and for
    GRACE seconds after) is stopped and the user is told, with [Restart now] [Later]."""
    global _watcher
    with _lock:
        _installs.append(str(label or ""))
        if _watcher is None or not _watcher.is_alive():
            _watcher = threading.Thread(target=_watch, daemon=True, name="power-guard")
            _watcher.start()
    try:
        yield
    finally:
        global _guard_until
        with _lock:
            try:
                _installs.remove(str(label or ""))
            except ValueError:
                pass
            _guard_until = max(_guard_until, time.monotonic() + GRACE)


def installing():
    with _lock:
        return bool(_installs)


def _watch():
    global _watcher
    while True:
        with _lock:
            if not _installs and time.monotonic() >= _guard_until:
                _watcher = None
                return
            label = _installs[-1] if _installs else ""
            own = _own
        if not own and _abort_api():
            _stopped(label)
        time.sleep(POLL)


def _stopped(label):
    """A restart or shutdown was stopped while StellarHub installed `label`."""
    global _notice, _needed
    now = time.time()
    with _lock:
        quiet = bool(_notice and now - _notice.get("at", 0) < NOTICE_GAP)
        _notice = {"at": now, "label": label}
        _needed = {"source": "stopped", "at": now}
    print(f"[powerctl] stopped a restart or shutdown started while installing {label!r}", flush=True)
    _emit("stopped", label=label)
    if not quiet:
        _notify(tr("An installer tried to restart the PC. StellarHub stopped it so you don't lose your work: restart "
                   "when it suits you."), "restart")


def restart_needed(source=""):
    """Something StellarHub installed asks for a restart to finish: the windows show [Restart now] [Later]. Never
    restarts by itself."""
    global _needed
    with _lock:
        _needed = {"source": str(source or ""), "at": time.time()}
    _emit("needed", source=str(source or ""))
