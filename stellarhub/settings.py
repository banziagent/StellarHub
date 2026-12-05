"""settings.json: reading, writing, the changes made through the API, reset, the installer's --setup keys and the
one-time file migration that has to happen before the first read. Nothing here touches a window."""
import glob
import json
import os
import re
import shutil
import threading
import time
from pathlib import Path

from . import config

_lock = threading.Lock()  # one read-modify-write of the file at a time

# what "Reset settings" keeps: the user's own data (routines and their log, history, kits, ignored updates,
# exclusions, test results), not preferences
KEEP_ON_RESET = ("autopilotRoutines", "autopilotLog", "autopilotSchema", "autopilotNotify", "activity", "pending",
                 "hangarKits", "updIgnored", "updSchedule", "cleanExclusions", "testerKbMissing", "cpsBest", "uiPort",
                 "language", "trustedAutostart", "profiles")

# the choices the installer may write with --setup key=value, and their type
SETUP_KEYS = {"language": str, "startWithWindows": bool, "alwaysAdmin": bool, "widgetWasOpen": bool, "autoUpdate": bool}


# ---------------------------------------------------------------- migrations (run once, before the first read)
def migrate_store_python_data():
    """Python from the Microsoft Store keeps %APPDATA% in a private copy (LocalCache, Roaming). When the
    installed StellarHub.exe starts for the first time and the real folder has no settings, it brings over
    the settings and the Autopilot log a source run left there, so nothing is lost when switching."""
    if os.path.exists(config.SETTINGS) or config.PORTABLE:
        return
    pkgs = Path(os.environ.get("LOCALAPPDATA") or "") / "Packages"
    try:
        cands = [pkgs / d.name / "LocalCache" / "Roaming" / "StellarHub" for d in os.scandir(pkgs)
                 if d.name.startswith("PythonSoftwareFoundation.Python.")]
    except OSError:
        return
    cands = [c for c in cands if (c / "settings.json").is_file()]
    if not cands:
        return
    src = max(cands, key=lambda c: (c / "settings.json").stat().st_mtime)
    try:
        data = Path(config.DATA_DIR)
        data.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src / "settings.json", config.SETTINGS)
        if (src / "autopilot").is_dir():
            shutil.copytree(src / "autopilot", data / "autopilot", dirs_exist_ok=True)
    except OSError:
        pass


# the interface sounds (ui/js/core.js SH.sound): how long quitting waits for the exit sound, which fades out with the
# window at that point (the file is longer)
EXIT_SOUND_WAIT = 0.7


def plays_exit_sound(s):
    """Whether quitting plays the exit sound: sounds on (the default), the System group on, the volume above 0."""
    s = s if isinstance(s, dict) else {}
    try:
        vol = float(s.get("soundVolume", 0.4))
    except (TypeError, ValueError):
        vol = 0.6
    return s.get("sounds", True) is not False and s.get("soundSystem", True) is not False and vol > 0


# ---------------------------------------------------------------- read / write
def read():
    """Best effort: {} when the file is missing or unreadable (start path, installer, elevation checks)."""
    try:
        with open(config.SETTINGS, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}  # `[]` or `null` made every caller's .get() raise: no start at all


def load_strict():
    """settings.json as a dict. Missing: {}. Unreadable for a moment (antivirus, backup software): a few retries,
    then OSError. Damaged: kept as settings.json.bad and {} (so it is never silently overwritten)."""
    path = config.SETTINGS
    for i in range(6):
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
        except FileNotFoundError:
            return {}
        except ValueError:
            # keep each damaged copy (settings.json.bad-<time>, the last 3), so a second corruption can't erase the first
            try:
                shutil.copy2(path, path + ".bad-" + time.strftime("%Y%m%d-%H%M%S"))
                for old in sorted(glob.glob(glob.escape(path) + ".bad-*"))[:-3]:
                    os.remove(old)
            except OSError:
                pass
            return {}
        except OSError:
            if i == 5:
                raise
            time.sleep(.05)
    return {}


def get():
    """What the UI sees: the settings, or {} when the file can't be read right now."""
    try:
        return load_strict()
    except OSError:
        return {}


def write_json(path, data):
    """Writes through a temp file and os.replace, retrying while another program has the file open for a moment."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # a temp file of this writer's own (the installer's --setup, a second process, another thread never share it),
    # flushed to the disk before it replaces the file: a power cut right after a save (a handheld's battery running
    # out) left an empty or half-written settings.json, which the next start set aside as damaged
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        for i in range(20):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if i == 19:
                    raise
                time.sleep(.05)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def update(changes):
    """Merges `changes` into the file. False when the file is there but can't be read right now: never overwrite
    it with less."""
    with _lock:
        try:
            data = load_strict()
        except OSError:
            return False
        data.update(changes)
        write_json(config.SETTINGS, data)
    return True


def reset():
    """Puts the preferences back to their defaults and returns the old settings (so it can be undone). The user's
    data in the file (KEEP_ON_RESET) stays."""
    with _lock:  # read and write as one step: a change saved in between (another thread's update) was lost
        old = get()
        keep = {k: old[k] for k in KEEP_ON_RESET if k in old}
        try:
            write_json(config.SETTINGS, keep)
        except OSError:
            return old, False
    return old, True


def valid_import(data):
    """An imported settings file must be a JSON object."""
    return isinstance(data, dict)


# what an imported settings file never brings in: the auto-starts the user marked as safe (a settings file shared with an
# exe whose hash its author knows would have that exe trusted without a word), and what belongs to this PC or mirrors
# Windows' own state, which only its own switch changes: the interface's port (the page's storage belongs to it), the
# widget's place on this PC's screens, "open with Windows" (the next start wrote the Run entry from it) and "always
# open as administrator" (the next start asked Windows for administrator rights) and whether that was offered yet; and
# this PC's tier as Settings > Performance last saw it (pcFit: the other file's describes the PC it came from).
# Also what this PC's own use left in the file, not a preference: "Adjust automatically" and the settings changed by
# hand on the other PC (autoTune, tuneTouched: the import marks what it changes as the user's own instead, see shell.js),
# Home's pending items and the activity list, Scheduled Tasks' run log, Device Tester's keys this keyboard lacks, its
# pick of this keyboard's layout and the best click speed, whether the widget was open and its size on these screens
# (widgetSize_<mode>), and whether a controller was ever seen here.
# The user's current values for these stay as they are.
IMPORT_SKIP = ("trustedAutostart", "uiPort", "widgetPos", "startWithWindows", "alwaysAdmin", "adminAsked", "pcFit",
               "autoTune", "tuneTouched", "pending", "activity", "autopilotLog", "testerKbMissing", "testerKbPick",
               "cpsBest", "widgetWasOpen", "gamepadSeen")
IMPORT_SKIP_PREFIX = ("widgetSize_",)


def import_filter(data):
    """The part of an imported settings object that is applied: everything but IMPORT_SKIP (and IMPORT_SKIP_PREFIX)."""
    return {k: v for k, v in data.items() if k not in IMPORT_SKIP and not str(k).startswith(IMPORT_SKIP_PREFIX)}


# ---------------------------------------------------------------- "Mark as safe" (Privacy & Security > Auto-starts)
TRUST_KEY = "trustedAutostart"
TRUST_MAX = 200
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_TRUST_TEXT = (("name", 260), ("where", 2048), ("cmd", 8192), ("kind", 16))


def trusted_autostart(value):
    """The auto-starts the user marked as safe, as saved in the file (which any program of the user's can edit): only
    well-formed entries, at most TRUST_MAX, every text bounded, no duplicates. Each entry names the item (`id`), the
    file it runs (`path`) and that file's SHA-256 or, for a signed file, its Authenticode signer; an entry without
    them is dropped (it could never match anything). An item that starts a launcher also has `bind` and `via` (see
    engine/privacy.py, "Mark as safe")."""
    out, seen = [], set()
    if not isinstance(value, list):
        return out
    for x in value[:TRUST_MAX * 4]:
        if not isinstance(x, dict):
            continue
        iid, path = x.get("id"), x.get("path")
        if not (isinstance(iid, str) and 0 < len(iid) <= 2048 and isinstance(path, str) and 0 < len(path) <= 1024):
            continue
        e = {"id": iid, "path": path}
        sha, signer = x.get("sha256"), x.get("signer")
        if isinstance(sha, str) and _HEX64.match(sha.lower()):
            e["sha256"] = sha.lower()
        elif isinstance(signer, str) and 0 < len(signer.strip()) <= 512:
            e["signer"] = signer
        else:
            continue
        # what a launcher runs (powershell.exe -File x.ps1): "script" (path and sha256 are the script's) or "inline"
        # (sha256 is the command's), always with "via", the launchers' fingerprint; anything else is dropped
        bind, via = x.get("bind"), x.get("via")
        if bind is not None or via is not None:
            if bind not in ("script", "inline") or "sha256" not in e or not (isinstance(via, str) and _HEX64.match(via)):
                continue
            e["bind"], e["via"] = bind, via
        bad = False
        for k, n in _TRUST_TEXT:
            v = x.get(k, "")
            if not isinstance(v, str) or len(v) > n:
                bad = True
                break
            e[k] = v
        if bad:
            continue
        at = x.get("at")
        e["at"] = float(at) if isinstance(at, (int, float)) and not isinstance(at, bool) and 0 <= at < 1e11 else 0.0
        key = (iid, path.lower(), e.get("sha256") or "", e.get("signer") or "")
        if key in seen:
            continue
        seen.add(key)
        out.append(e)
        if len(out) >= TRUST_MAX:
            break
    return out


def trusted_get():
    """The trust list as it is in the file right now (validated)."""
    return trusted_autostart(get().get(TRUST_KEY))


def trusted_edit(change):
    """Reads the trust list, passes it to change(list) -> new list, and saves that (validated again), as one step
    under the file's lock. Returns the saved list, or None when the file can't be read or written right now (it is
    never overwritten with less)."""
    with _lock:
        try:
            data = load_strict()
        except OSError:
            return None
        new = trusted_autostart(change(trusted_autostart(data.get(TRUST_KEY))))
        data[TRUST_KEY] = new
        try:
            write_json(config.SETTINGS, data)
        except OSError:
            return None
    return new


# ---------------------------------------------------------------- 3.0.0 settings, as the engine reads them
# The interface has the same defaults and checks (ui/js/core.js DEFAULTS, ENUM, SHAPE). settings.json is a file any program
# of the user's can edit, so every reader goes through these: a wrong type falls back to the default, never raises.
COLOR_MODES = ("system", "light", "dark")   # colorMode (Light mode). NOT lightMode: that one is "Lighter effects"
PROFILE_NAMES = ("normal", "gaming", "quiet")
PROFILE_APPS_MAX = 30
_PROFILE_EXE = re.compile(r"^[\w .()+-]{1,64}\.exe$", re.I)
_POWER = {"gaming": ("best", "keep"), "quiet": ("efficiency", "keep")}
PROFILE_DEFAULTS = {
    "gaming": {"power": "best", "apps": [], "reopen": True, "mute": True, "gameMode": True, "calm": True, "lite": False},
    "quiet": {"power": "efficiency", "apps": [], "reopen": True, "mute": False, "gameMode": False, "calm": False, "lite": True},
}


def _dict(s):
    return s if isinstance(s, dict) else {}


def color_mode(s):
    """'system' (Match Windows, the default), 'light' or 'dark'."""
    v = _dict(s).get("colorMode")
    return v if v in COLOR_MODES else "system"


def health_history_on(s):
    """Health over time records (Settings > Data > Health history): on unless turned off."""
    return _dict(s).get("healthHistory", True) is not False


def weekly_report_on(s):
    """The weekly report (Settings > General): its own switch once the user chose; before that, off only for someone who
    had turned off Scheduled Tasks' weekly notification, which the report replaces (core.js loadSettings does the same)."""
    s = _dict(s)
    v = s.get("weeklyReport")
    if isinstance(v, bool):
        return v
    return _dict(s.get("autopilotNotify")).get("weekly", True) is not False


def weekly_day(s):
    """The report's day, Scheduled Tasks' day picker (autopilotNotify.weeklyDay): 0 Monday … 6 Sunday (the default)."""
    v = _dict(_dict(s).get("autopilotNotify")).get("weeklyDay", 6)
    if isinstance(v, bool):
        return 6
    try:
        v = int(v)
    except (TypeError, ValueError):
        return 6
    return v if 0 <= v <= 6 else 6


def profile_apps(value):
    """A profile's "Close these apps" list as saved: at most PROFILE_APPS_MAX entries {exe, name}, exe a bare file name
    (no folder) ending in .exe, no duplicates. Shape only: what may never be closed is engine/profiles.py's to refuse."""
    out, seen = [], set()
    if not isinstance(value, list):
        return out
    for x in value[:PROFILE_APPS_MAX * 4]:
        if not isinstance(x, dict):
            continue
        exe, name = x.get("exe"), x.get("name", "")
        if not isinstance(exe, str) or not _PROFILE_EXE.match(exe) or exe.lower() in seen:
            continue
        if not isinstance(name, str):
            name = ""
        seen.add(exe.lower())
        out.append({"exe": exe, "name": name.strip()[:80] or exe[:-4]})
        if len(out) >= PROFILE_APPS_MAX:
            break
    return out


def profiles_config(s):
    """What each profile does (Settings > Profiles): the saved "profiles" object over PROFILE_DEFAULTS, field by field;
    a wrong type or an unknown value keeps the default."""
    saved = _dict(_dict(s).get("profiles"))
    out = {}
    for name, d in PROFILE_DEFAULTS.items():
        got = _dict(saved.get(name))
        p = dict(d, apps=[])
        for k, v in d.items():
            if isinstance(v, bool) and isinstance(got.get(k), bool):
                p[k] = got[k]
        if got.get("power") in _POWER[name]:
            p["power"] = got["power"]
        p["apps"] = profile_apps(got.get("apps"))
        out[name] = p
    return out


# ---------------------------------------------------------------- the installer's --setup key=value
def parse_setup(pairs):
    """Only the keys in SETUP_KEYS are accepted; anything else is ignored."""
    changes = {}
    for p in pairs:
        k, sep, v = p.partition("=")
        kind = SETUP_KEYS.get(k)
        if not sep or kind is None:
            continue
        changes[k] = v.strip().lower() in ("1", "true", "yes", "on") if kind is bool else v.strip()[:16]
    return changes


def apply_setup(changes):
    """Writes the installer's choices (it runs as the user who installs, not elevated, so they land in their
    profile). False when the file could not be read or written: a settings.json the antivirus or a backup holds for a
    moment read as empty, and an upgrade then replaced every setting with the installer's few (never overwrite it
    with less; a damaged one is kept aside by load_strict)."""
    with _lock:
        try:
            data = load_strict()
        except OSError:
            return False
        data.update(changes)
        try:
            write_json(config.SETTINGS, data)
        except OSError:
            return False
    return True
