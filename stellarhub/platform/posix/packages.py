"""macOS and Linux (shared): the package managers the Program Updater asks and drives (base.packages). The two
systems' modules (platform/macos/packages.py, platform/linux/packages.py) pick their managers from here: finding each
tool, running it, reading what it prints (pure parsers, tested with real outputs in tests/fixtures/platform/packages/)
and updating what the user chose.

Rules (plan.md, phase 2.1 and 2.8):
- Looking is read-only and never asks for a password: brew outdated, mas outdated, softwareupdate -l, pkcon
  get-updates, flatpak remote-ls --updates, snap refresh --list, checkupdates (which syncs its own copy of pacman's
  databases). Before looking, the lists are refreshed the way the tool itself would (brew update, pkcon refresh), and a
  refresh that fails only means older lists.
- Updating runs only what the page sends after the user chose it: one item, or one batch of one manager (PackageKit
  packages, snaps: one password prompt instead of one per package). Every name is checked against its manager's own
  id format before it reaches a command line, and no shell ever runs one.
- Privileges per action and only where the manager needs them: pkexec snap refresh and pkexec pacman -Syu; PackageKit
  and Flatpak's system installation ask polkit themselves; mas upgrade, when it wants root, through osascript "with
  administrator privileges". Homebrew never runs as root. Arch (pacman) is all or nothing: only "*" with
  confirmed=True, which the page sends after its own explicit question.
- A missing tool is a manager with found=False (and what to install): an empty list, never an exception.
- macOS' own updates (softwareupdate) are listed, never installed here: open_system_updates() opens System Settings.

The rows have the shape of engine/updater.scan_apps' winget rows, so the page shows them the same way, plus:
  kind "pkg", mgr (the manager), ref (its id of the item), scope (brew: formula | cask; flatpak: user | system),
  branch (flatpak), manual (listed only: macOS' own updates), whole (Arch: only all together), batch (the page may
  merge several rows of this key into one update)."""
import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time

from ...i18n import tr

# ---------------------------------------------------------------------------------------------------- the tools
# A program started from the Dock or a desktop launcher gets a short PATH (macOS: /usr/bin:/bin:/usr/sbin:/sbin), so
# Homebrew's own folders and snap's are looked at too.
EXTRA_DIRS = ("/opt/homebrew/bin", "/usr/local/bin", "/home/linuxbrew/.linuxbrew/bin", "/usr/bin", "/bin",
              "/usr/sbin", "/sbin", "/snap/bin", "/var/lib/flatpak/exports/bin")


def which(name):
    """The full path of tool `name`, or None: PATH first, then the usual folders (tests replace it)."""
    try:
        p = shutil.which(name)
    except Exception:  # noqa: BLE001
        p = None
    if p:
        return p
    for d in EXTRA_DIRS:
        c = os.path.join(d, name)
        if os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    return None


def _env(extra=None):
    """The tools' environment: English messages (the parsers read them), no colours or progress bars, nothing that
    waits for a keyboard, and the folders above on PATH."""
    env = dict(os.environ)
    env.update({"LC_ALL": "C", "LANG": "C", "LANGUAGE": "C", "NO_COLOR": "1", "TERM": "dumb",
                "HOMEBREW_NO_AUTO_UPDATE": "1", "HOMEBREW_NO_ENV_HINTS": "1", "HOMEBREW_NO_COLOR": "1",
                "HOMEBREW_NO_EMOJI": "1", "NONINTERACTIVE": "1", "DEBIAN_FRONTEND": "noninteractive"})
    path = env.get("PATH", "").split(os.pathsep)
    env["PATH"] = os.pathsep.join([p for p in path if p] + [d for d in EXTRA_DIRS if d not in path])
    if extra:
        env.update(extra)
    return env


def run(cmd, timeout=120, env=None):
    """(exit code, stdout, stderr) of a command that only reads; (None, "", reason) when it cannot start or takes
    longer than `timeout` seconds (then it and its children are stopped). Never raises."""
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                             env=_env(env), start_new_session=True)
    except FileNotFoundError:
        return None, "", "missing"
    except OSError as e:
        return None, "", str(e)
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill(p)
        try:
            p.communicate(timeout=5)
        except Exception:  # noqa: BLE001
            pass
        return None, "", "timeout"
    return p.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


def _kill(p):
    """Stop a command and what it started (its own session); a child that runs as root (pkexec) is not ours to stop."""
    try:
        os.killpg(p.pid, signal.SIGTERM)
    except (OSError, AttributeError):
        try:
            p.kill()
        except OSError:
            pass


def stream(cmd, job=None, on_line=None, timeout=3600, env=None):
    """Run an update to its end, handing each line to on_line (the queue's log). (exit code, the whole text);
    (None, text) when it could not start, was cancelled (job.cancelled) or ran past `timeout`."""
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             env=_env(env), start_new_session=True)
    except OSError as e:
        return None, str(e)
    lines = []

    def reader():
        try:
            for raw in iter(p.stdout.readline, b""):
                for s in re.split(r"[\r\n]", raw.decode("utf-8", "replace")):
                    if s.strip():
                        lines.append(s)
                        if on_line:
                            try:
                                on_line(s)
                            except Exception:  # noqa: BLE001
                                pass
        except (OSError, ValueError):
            pass
    t = threading.Thread(target=reader, daemon=True)
    t.start()
    t0 = time.monotonic()
    try:
        while p.poll() is None:
            if (job is not None and getattr(job, "cancelled", False)) or time.monotonic() - t0 > timeout:
                _kill(p)
                t.join(5)
                return None, "\n".join(lines)
            time.sleep(.2)
        t.join(5)
        return p.returncode, "\n".join(lines)
    finally:
        if not t.is_alive():   # (a child still writing keeps the pipe: its reader ends with it)
            p.stdout.close()


def last_line(*texts):
    """The last line that says something (a tool's error), for the queue's row."""
    for text in reversed(texts):
        ls = [x.strip() for x in (text or "").splitlines() if x.strip()]
        if ls:
            return ls[-1][:200]
    return ""


# ---------------------------------------------------------------------------------------------------- the rows
def item(mgr, ref, name, frm, to, cat="apps", pub="", **kw):
    """One row in the shape of engine/updater.scan_apps' winget rows."""
    it = {"id": f"{mgr}:{kw.get('scope') + ':' if kw.get('scope') else ''}{ref}", "kind": "pkg", "mgr": mgr,
          "ref": ref, "name": name or ref, "pub": pub, "from": frm or "", "to": to or "", "source": mgr, "cat": cat,
          "mb": None, "admin": False, "reboot": False, "notes": [], "optional": False, "unknownVersion": False,
          "pinned": False, "user": False, "manual": False, "whole": False, "batch": None}
    it.update(kw)
    return it


_SIZE = {"b": 1 / 1048576, "k": 1 / 1024, "kb": 1 / 1000 / 1.048576, "kib": 1 / 1024, "m": 1, "mb": 1 / 1.048576,
         "mib": 1, "g": 1024, "gb": 1000 / 1.048576, "gib": 1024, "t": 1048576, "tb": 1e6 / 1.048576}


def size_mb(text):
    """A size as the tools print it ("77MB", "1.2 GB", "64kB", "735562KiB", "1234567K") in MB (MiB), or None."""
    m = re.match(r"^\s*([\d.,]+)\s*([KMGT]?i?B?|[kmgt]B|B|bytes)?\s*$", str(text or ""), re.I)
    if not m:
        return None
    try:
        n = float(m.group(1).replace(",", "."))
    except ValueError:
        return None
    unit = (m.group(2) or "b").lower()
    unit = "b" if unit in ("", "bytes") else unit
    k = _SIZE.get(unit)
    return None if k is None else round(n * k, 1)


# ---------------------------------------------------------------------------------------------------- Homebrew
_BREW_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9@+._/-]{0,127}$")


def parse_brew_outdated(text, info=None):
    """`brew outdated --json=v2 --greedy-auto-updates` -> (rows, pins). info: {(scope, token): {"name", "desc"}} from
    brew info (the cask's display name, the formula's description). A pinned formula (brew pin) is listed as pinned,
    so it sits with Ignored and pinned on the page, as winget's pins do."""
    try:
        data = json.loads(text or "{}")
    except ValueError:
        return [], {}
    rows, pins = [], {}
    info = info or {}
    for scope, key in (("formula", "formulae"), ("cask", "casks")):
        for f in data.get(key) or []:
            tok = str(f.get("name") or "")
            if not _BREW_REF.match(tok):
                continue
            inst = f.get("installed_versions")
            frm = inst[-1] if isinstance(inst, list) and inst else inst if isinstance(inst, str) else ""
            meta = info.get((scope, tok)) or {}
            it = item("brew", tok, meta.get("name") or tok, str(frm or ""), str(f.get("current_version") or ""),
                      pub="Homebrew Cask" if scope == "cask" else "Homebrew", scope=scope,
                      notes=[meta["desc"]] if meta.get("desc") else [])
            if f.get("pinned"):
                it["pinned"] = True
                pins[it["id"]] = it["from"]
            rows.append(it)
    return rows, pins


def parse_brew_info(text):
    """`brew info --json=v2 --formula|--cask ...` -> {(scope, token): {"name", "desc"}}."""
    try:
        data = json.loads(text or "{}")
    except ValueError:
        return {}
    out = {}
    for f in data.get("formulae") or []:
        if f.get("name"):
            out[("formula", f["name"])] = {"name": f["name"], "desc": f.get("desc") or ""}
    for c in data.get("casks") or []:
        if c.get("token"):
            names = c.get("name") or []
            out[("cask", c["token"])] = {"name": (names[0] if isinstance(names, list) and names else c["token"]),
                                         "desc": c.get("desc") or ""}
    return out


BREW_FRESH = 3600   # s: Homebrew's lists younger than this are not fetched again


def _brew_lists_age(brew=None):
    """Seconds since Homebrew last brought its lists up to date, or None when it cannot be told: the newest of its
    API files (the cache's api/ folder: their names change between versions) and of its own last fetch
    (<repository>/.git/FETCH_HEAD; the repository is where the real brew script is, one folder up from bin/)."""
    cache = os.environ.get("HOMEBREW_CACHE") or os.path.expanduser(
        "~/Library/Caches/Homebrew" if os.path.isdir(os.path.expanduser("~/Library")) else "~/.cache/Homebrew")
    files = []
    for d, _dirs, names in os.walk(os.path.join(cache, "api")):
        files += [os.path.join(d, n) for n in names if n.endswith(".json")]
    brew = brew or which("brew")
    if brew:
        files.append(os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(brew))), ".git", "FETCH_HEAD"))
    newest = None
    for f in files:
        try:
            m = os.path.getmtime(f)
        except OSError:
            continue
        newest = m if newest is None else max(newest, m)
    return None if newest is None else max(0.0, time.time() - newest)


def brew_outdated(job=None):
    """(rows, pins, error or None). Homebrew's lists are brought up to date first when they are older than an hour
    (brew update: a few seconds with the JSON API; a failure only means older lists)."""
    brew = which("brew")
    if not brew:
        return [], {}, None
    age = _brew_lists_age(brew)
    if age is None or age > BREW_FRESH:
        run([brew, "update", "--quiet"], timeout=90)
    if job is not None and getattr(job, "cancelled", False):
        return [], {}, None
    code, out, err = run([brew, "outdated", "--json=v2", "--greedy-auto-updates"], timeout=120)
    if code is None or (code != 0 and not out.strip().startswith("{")):
        return [], {}, last_line(err, out) or "brew"
    rows, _ = parse_brew_outdated(out)
    info = {}
    for scope in ("formula", "cask"):
        toks = [r["ref"] for r in rows if r["scope"] == scope]
        if toks:
            c, o, _e = run([brew, "info", "--json=v2", f"--{scope}", *toks], timeout=60)
            if c == 0:
                info.update(parse_brew_info(o))
    rows, pins = parse_brew_outdated(out, info)
    return rows, pins, None


def brew_upgrade(job, it, on_line=None):
    brew = which("brew")
    if not brew:
        return "fail", tr("Homebrew isn't installed."), False
    scope, ref = it.get("scope"), it.get("ref")
    if scope not in ("formula", "cask") or not _BREW_REF.match(str(ref or "")):
        return "fail", tr("Not a package StellarHub can update."), False
    cmd = [brew, "upgrade", f"--{scope}", *(["--greedy-auto-updates"] if scope == "cask" else []), ref]
    code, out = stream(cmd, job, on_line, timeout=3600)
    if code == 0:
        return "done", None, False
    if code is None and job is not None and getattr(job, "cancelled", False):
        return "cancel", None, False
    if re.search(r"sudo: (a terminal is required|a password is required|no tty present)", out or ""):
        return "fail", tr("This update asks for your password: run {cmd} in Terminal.",
                          cmd=f"brew upgrade --{scope} {ref}"), False
    return "fail", last_line(out) or tr("Failed"), False


# ---------------------------------------------------------------------------------------------------- mas
_MAS_LINE = re.compile(r"^\s*(\d{5,})\s+(.+?)\s+\(\s*(\S+)\s*->\s*(\S+)\s*\)\s*$")
_MAS_LINE_NOVER = re.compile(r"^\s*(\d{5,})\s+(.+?)\s*$")


def parse_mas_outdated(text):
    """`mas outdated`: "497799835 Xcode (15.0 -> 15.1)" (mas 1.x and 2.x; 2.x pads the columns)."""
    rows = []
    for ln in (text or "").splitlines():
        m = _MAS_LINE.match(ln)
        if m:
            rows.append(item("mas", m.group(1), m.group(2).strip(), m.group(3), m.group(4), pub="Mac App Store"))
            continue
        m = _MAS_LINE_NOVER.match(ln)
        if m and not ln.lower().startswith(("warning", "error")):
            rows.append(item("mas", m.group(1), m.group(2).strip(), "", "", pub="Mac App Store"))
    return rows


def mas_outdated(job=None):
    mas = which("mas")
    if not mas:
        return [], None
    code, out, err = run([mas, "outdated"], timeout=120)
    if code is None or (code != 0 and not out.strip()):
        return [], last_line(err, out) or "mas"
    return parse_mas_outdated(out), None


def _osascript_admin(argv):
    """The command line for osascript to run argv as root after macOS' own password prompt (plan 2.8). Every part is
    single-quoted for the shell AppleScript starts."""
    sh = " ".join("'" + a.replace("'", "'\\''") + "'" for a in argv)
    script = 'do shell script "' + sh.replace("\\", "\\\\").replace('"', '\\"') + '" with administrator privileges'
    return ["/usr/bin/osascript", "-e", script]


def mas_upgrade(job, it, on_line=None):
    mas = which("mas")
    if not mas:
        return "fail", tr("mas isn't installed."), False
    ref = str(it.get("ref") or "")
    if not re.match(r"^\d{5,15}$", ref):
        return "fail", tr("Not a package StellarHub can update."), False
    code, out = stream([mas, "upgrade", ref], job, on_line, timeout=3600)
    if code == 0:
        return "done", None, False
    if code is None and job is not None and getattr(job, "cancelled", False):
        return "cancel", None, False
    if re.search(r"\broot\b|\bsudo\b|privileg", out or "", re.I):   # mas 2.x installs as root
        code, out2 = stream(_osascript_admin([mas, "upgrade", ref]), job, on_line, timeout=3600)
        if code == 0:
            return "done", None, False
        if "-128" in (out2 or ""):   # User canceled
            return "fail", tr("You didn't give permission, so nothing was updated."), False
        return "fail", last_line(out2, out) or tr("Failed"), False
    if re.search(r"not signed in|sign in", out or "", re.I):
        return "fail", tr("Sign in to the App Store first."), False
    return "fail", last_line(out) or tr("Failed"), False


# ---------------------------------------------------------------------------------------------------- softwareupdate
def parse_softwareupdate(text):
    """`softwareupdate -l` (macOS 10.15 and later): "* Label: X" then "\\tTitle: T, Version: V, Size: 123K,
    Recommended: YES, Action: restart,". Listed only (manual): installing is System Settings' job."""
    rows, cur = [], None
    for ln in (text or "").splitlines():
        m = re.match(r"^\s*\*\s*Label:\s*(.+?)\s*$", ln)
        if m:
            cur = item("softwareupdate", m.group(1), m.group(1), "", "", cat="system", pub="Apple", manual=True)
            rows.append(cur)
            continue
        if cur is not None and re.match(r"^\s+Title:", ln):
            f = dict((k.strip().lower(), v.strip()) for k, v in
                     (p.split(":", 1) for p in ln.strip().rstrip(",").split(", ") if ":" in p))
            cur["name"] = f.get("title") or cur["name"]
            cur["to"] = f.get("version") or ""
            cur["mb"] = size_mb(f.get("size"))
            cur["reboot"] = "restart" in (f.get("action") or "").lower()
            cur["optional"] = (f.get("recommended") or "").upper() == "NO"
            if re.search(r"security|xprotect|rapid security", cur["name"], re.I):
                cur["cat"] = "security"
            cur = None
    return rows


def softwareupdate_list(job=None):
    su = which("softwareupdate")
    if not su:
        return [], None
    code, out, err = run([su, "-l"], timeout=300)
    if code is None:
        return [], err or "softwareupdate"
    text = out + "\n" + err
    if code != 0 and "No new software available" not in text:
        return [], last_line(err, out) or "softwareupdate"
    rows = parse_softwareupdate(text)
    import platform as _platform
    now = _platform.mac_ver()[0]
    for r in rows:   # macOS itself: the version it updates from is this one (the tool only says the new one)
        if now and r["name"].startswith("macOS") and not r["from"]:
            r["from"] = now
    return rows, None


def open_macos_updates():
    """System Settings > General > Software Update (macOS 13+), else System Preferences' pane."""
    for argv in (["/usr/bin/open", "x-apple.systempreferences:com.apple.Software-Update-Settings.extension"],
                 ["/usr/bin/open", "/System/Library/PreferencePanes/SoftwareUpdate.prefPane"]):
        try:
            if subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=15).returncode == 0:
                return True
        except (OSError, subprocess.SubprocessError):
            continue
    return False


# ---------------------------------------------------------------------------------------------------- PackageKit
_PK_SKIP = re.compile(r"^(Transaction|Status|Percentage|Results|Package|Role|Elapsed|Remaining|Speed|Downloading|"
                      r"Waiting|Loading|Querying|Finished|Getting|Refreshing|There are no|No packages)\b", re.I)
_PK_LINE = re.compile(r"^\s*(?P<info>[A-Za-z][A-Za-z ]*?)\s*\t\s*(?P<pkg>\S+)(?:\s+\((?P<data>[^)]*)\))?"
                      r"(?:\s*\t\s*(?P<summary>.*))?\s*$")
_PK_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9+._~@-]*;[A-Za-z0-9][A-Za-z0-9+._~:^-]*;[A-Za-z0-9_-]*;[A-Za-z0-9+._~:/@,=-]*$")
_PK_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9+._~@-]*$")


def split_printable(s):
    """pkcon's printable package "name-version.arch" -> (name, version, arch), or None. A version starts with a
    digit (an epoch too: "2:8.2"); Debian's and RPM's versions have at most one "-" (upstream-revision), so the split
    is the leftmost "-<digit>" that leaves at most one more "-" ("libgtk-3-0-3.24.41-4ubuntu1" -> libgtk-3-0). A wrong
    split could only name a package id that does not exist: updates go by id, so it would fail, never update another."""
    m = re.match(r"^(.+)\.([A-Za-z][A-Za-z0-9_]*)$", s or "")
    nv, arch = (m.group(1), m.group(2)) if m else (s or "", "")
    cands = [i for i in range(1, len(nv) - 1) if nv[i] == "-" and nv[i + 1].isdigit()]
    if not cands:
        return None
    pick = next((i for i in cands if nv[i + 1:].count("-") <= 1), cands[-1])
    return nv[:pick], nv[pick + 1:], arch


def parse_pkcon_updates(text):
    """`pkcon --plain get-updates` (LC_ALL=C): after "Results:", one line per package, "<Info>\\t<name-version.arch>
    (<repo>)" (a summary may follow after another tab). Security -> the Security group; Blocked -> optional."""
    rows = []
    for ln in (text or "").splitlines():
        if not ln.strip() or _PK_SKIP.match(ln.strip()):
            continue
        m = _PK_LINE.match(ln)
        if not m:
            continue
        sp = split_printable(m.group("pkg"))
        if not sp:
            continue
        name, ver, arch = sp
        data = (m.group("data") or "").strip()
        ref = f"{name};{ver};{arch};{data}" if data else name
        if not (_PK_ID.match(ref) or _PK_NAME.match(ref)):
            continue
        info = m.group("info").strip().lower()
        it = item("packagekit", ref, name, "", ver, cat="security" if info == "security" else "system",
                  pub=data or "PackageKit", batch="packagekit",
                  notes=[m.group("summary").strip()] if m.group("summary") else [])
        it["id"] = f"packagekit:{name}.{arch}" if arch else f"packagekit:{name}"
        if info == "blocked":
            it["optional"] = True
        rows.append(it)
    return rows


def pkcon_updates(job=None):
    """(rows, error or None). The package lists are refreshed first (pkcon refresh: polkit lets the person at the
    computer do it without a password; refused or offline, the lists are only older)."""
    pk = which("pkcon")
    if not pk:
        return [], None
    run([pk, "--plain", "refresh"], timeout=180)
    if job is not None and getattr(job, "cancelled", False):
        return [], None
    code, out, err = run([pk, "--plain", "get-updates"], timeout=180)
    # 0: updates; 5: nothing useful was done (no updates)
    if code is None or code not in (0, 5):
        return [], last_line(err, out) or "pkcon"
    return parse_pkcon_updates(out), None


def reboot_required():
    return any(os.path.exists(p) for p in ("/run/reboot-required", "/var/run/reboot-required"))


def pkcon_upgrade(job, it, on_line=None):
    pk = which("pkcon")
    if not pk:
        return "fail", tr("PackageKit isn't installed."), False
    refs = list(it.get("refs") or [it.get("ref")])
    if not refs or not all(isinstance(r, str) and (_PK_ID.match(r) or _PK_NAME.match(r)) for r in refs):
        return "fail", tr("Not a package StellarHub can update."), False
    code, out = stream([pk, "--plain", "--noninteractive", "update", *refs], job, on_line, timeout=7200)
    if code in (0, 5):
        return "done", None, reboot_required()
    if code is None and job is not None and getattr(job, "cancelled", False):
        return "cancel", None, False
    if re.search(r"not authori[sz]ed|authentication|authoriz", out or "", re.I):
        return "fail", tr("You didn't give permission, so nothing was updated."), False
    return "fail", last_line(out) or tr("Failed"), False


# PackageKit 1.3.4+ (Ubuntu 26.04 and later) ships pkgcli instead of pkcon: the same daemon, a new client.
_PKGCLI_SECURITY = {"security", "important", "critical"}


def parse_pkgcli_updates(text):
    """`pkgcli --json list-updates`: one JSON object per line, {"name", "version", "arch", "repo", "data", "state",
    "severity" (only when there is one)}; other objects ({"info": ...}, {"error": ...}) and lines are skipped.
    Security (by state or a high/critical severity) -> the Security group; blocked -> optional."""
    rows = []
    for ln in (text or "").splitlines():
        ln = ln.strip()
        if not ln.startswith("{"):
            continue
        try:
            o = json.loads(ln)
        except ValueError:
            continue
        if not isinstance(o, dict) or not o.get("name") or not o.get("version"):
            continue
        name, ver, arch = str(o["name"]), str(o["version"]), str(o.get("arch") or "")
        data = str(o.get("data") or o.get("repo") or "")
        if not _PK_NAME.match(name):
            continue
        ref = f"{name};{ver};{arch};{data}"
        if not _PK_ID.match(ref):
            ref = name   # an unusual repo name: the update goes by name anyway
        state = str(o.get("state") or "").lower()
        sev = str(o.get("severity") or "").lower()
        sec = state in _PKGCLI_SECURITY or sev in ("high", "critical")
        it = item("packagekit", ref, name, "", ver, cat="security" if sec else "system",
                  pub=str(o.get("repo") or data or "PackageKit"), batch="packagekit")
        it["id"] = f"packagekit:{name}.{arch}" if arch else f"packagekit:{name}"
        if state == "blocked":
            it["optional"] = True
        rows.append(it)
    return rows


def packagekit_client():
    """("pkgcli" | "pkcon", path) of the PackageKit client there is (pkgcli first: the one that replaces pkcon), or
    (None, None)."""
    for name in ("pkgcli", "pkcon"):
        p = which(name)
        if p:
            return name, p
    return None, None


def packagekit_updates(job=None):
    """(rows, error or None) with whichever PackageKit client there is; the lists are refreshed first (polkit lets
    the person at the computer do it without a password; refused or offline, the lists are only older)."""
    name, cli = packagekit_client()
    if name == "pkcon":
        return pkcon_updates(job)
    if not cli:
        return [], None
    run([cli, "--no-color", "refresh"], timeout=180)
    if job is not None and getattr(job, "cancelled", False):
        return [], None
    code, out, err = run([cli, "--json", "--no-color", "list-updates"], timeout=180)
    if code is None or code != 0:
        msg = ""
        for ln in (out or "").splitlines():   # its own words: {"error": "..."}
            try:
                o = json.loads(ln)
            except ValueError:
                continue
            if isinstance(o, dict) and o.get("error"):
                msg = str(o["error"])
        return [], msg or last_line(err, out) or "pkgcli"
    return parse_pkgcli_updates(out), None


def packagekit_upgrade(job, it, on_line=None):
    """PackageKit's update of the rows chosen (one transaction: polkit asks once). pkgcli gets the names (it updates
    each one to the version just listed, the newest), pkcon the package ids."""
    name, cli = packagekit_client()
    if name == "pkcon":
        return pkcon_upgrade(job, it, on_line)
    if not cli:
        return "fail", tr("PackageKit isn't installed."), False
    refs = list(it.get("refs") or [it.get("ref")])
    if not refs or not all(isinstance(r, str) and (_PK_ID.match(r) or _PK_NAME.match(r)) for r in refs):
        return "fail", tr("Not a package StellarHub can update."), False
    names = list(dict.fromkeys(r.split(";")[0] for r in refs))
    code, out = stream([cli, "--yes", "--no-color", "update", *names], job, on_line, timeout=7200)
    if code == 0:
        return "done", None, reboot_required()
    if code is None and job is not None and getattr(job, "cancelled", False):
        return "cancel", None, False
    if code == 3 or re.search(r"not authori[sz]ed|authentication|authoriz|permission denied", out or "", re.I):
        return "fail", tr("You didn't give permission, so nothing was updated."), False
    return "fail", last_line(out) or tr("Failed"), False


# ---------------------------------------------------------------------------------------------------- Flatpak
_FP_REF = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{2,254}$")


def _tsv(text):
    for ln in (text or "").splitlines():
        if ln.strip():
            yield [c.strip() for c in ln.split("\t")]


def parse_flatpak_updates(remote_text, installed_text, scope):
    """`flatpak remote-ls --updates --<scope> --columns=application,name,version,branch,origin,download-size` and
    `flatpak list --<scope> --columns=application,version,branch` (tab-separated, no header when not on a terminal)."""
    have = {}
    for c in _tsv(installed_text):
        if len(c) >= 3:
            have[(c[0], c[2])] = c[1]
    rows = []
    for c in _tsv(remote_text):
        c += [""] * (6 - len(c))
        app, name, ver, branch, origin, size = c[:6]
        if not _FP_REF.match(app) or (branch and not _FP_REF.match(branch)) or app.lower() == "application id":
            continue
        ref = f"{app}//{branch}" if branch else app
        it = item("flatpak", ref, name or app, have.get((app, branch), ""), ver, pub=f"Flatpak · {origin}" if origin
                  else "Flatpak", scope=scope, branch=branch, user=scope == "user", mb=size_mb(size))
        if not it["to"]:
            it["to"] = branch or ""
        rows.append(it)
    return rows


def flatpak_outdated(job=None):
    fp = which("flatpak")
    if not fp:
        return [], None
    rows, errs = [], []
    for scope in ("user", "system"):
        code, out, err = run([fp, "remote-ls", "--updates", f"--{scope}",
                              "--columns=application,name,version,branch,origin,download-size"], timeout=180)
        if code is None or code != 0:
            if code is not None and re.search(r"no remotes|not installed|No such", err or "", re.I):
                continue
            errs.append(last_line(err, out) or "flatpak")
            continue
        if not out.strip():
            continue
        _c, inst, _e = run([fp, "list", f"--{scope}", "--columns=application,version,branch"], timeout=60)
        rows += parse_flatpak_updates(out, inst, scope)
    return rows, ("; ".join(errs) if errs and not rows else None)


def flatpak_upgrade(job, it, on_line=None):
    fp = which("flatpak")
    if not fp:
        return "fail", tr("Flatpak isn't installed."), False
    scope, ref = it.get("scope"), str(it.get("ref") or "")
    app, _, branch = ref.partition("//")
    if scope not in ("user", "system") or not _FP_REF.match(app) or (branch and not _FP_REF.match(branch)):
        return "fail", tr("Not a package StellarHub can update."), False
    code, out = stream([fp, "update", "-y", "--noninteractive", f"--{scope}", ref], job, on_line, timeout=7200)
    if code == 0:
        return "done", None, False
    if code is None and job is not None and getattr(job, "cancelled", False):
        return "cancel", None, False
    if re.search(r"not allowed|authori[sz]", out or "", re.I):
        return "fail", tr("You didn't give permission, so nothing was updated."), False
    return "fail", last_line(out) or tr("Failed"), False


# ---------------------------------------------------------------------------------------------------- snap
_SNAP_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")


def _cols(text, header):
    """The rows of a table snap prints with a header line ("Name  Version  Rev ..."), split on spaces."""
    rows, seen = [], False
    for ln in (text or "").splitlines():
        if not ln.strip():
            continue
        if not seen:
            if ln.split()[:1] == [header]:
                seen = True
            continue
        rows.append(ln.split())
    return rows


def parse_snap_refresh(list_text, installed_text=""):
    """`snap refresh --list` ("Name Version Rev Size Publisher Notes") and `snap list` ("Name Version Rev Tracking
    Publisher Notes") for the version that is installed. "All snaps up to date." is no rows."""
    have = {c[0]: c[1] for c in _cols(installed_text, "Name") if len(c) >= 2}
    rows = []
    for c in _cols(list_text, "Name"):
        if len(c) < 2 or not _SNAP_NAME.match(c[0]):
            continue
        pub = c[4].rstrip("✓*") if len(c) > 4 else ""
        rows.append(item("snap", c[0], c[0], have.get(c[0], ""), c[1], pub=f"Snap · {pub}" if pub else "Snap",
                         mb=size_mb(c[3]) if len(c) > 3 else None, batch="snap"))
    return rows


def snap_outdated(job=None):
    snap = which("snap")
    if not snap:
        return [], None
    code, out, err = run([snap, "refresh", "--list"], timeout=120)
    if code is None or code != 0:
        if code is not None and re.search(r"cannot communicate with server|snapd", err or "", re.I) and not out:
            return [], None   # snap without its service (a container, WSL): nothing to update
        return [], last_line(err, out) or "snap"
    if not out.strip():
        return [], None
    _c, inst, _e = run([snap, "list"], timeout=60)
    return parse_snap_refresh(out, inst), None


def snap_upgrade(job, it, on_line=None):
    snap, pkexec = which("snap"), which("pkexec")
    if not snap:
        return "fail", tr("snap isn't installed."), False
    if not pkexec:
        return "fail", tr("pkexec isn't installed, so StellarHub can't ask for permission."), False
    names = list(it.get("refs") or [it.get("ref")])
    if not names or not all(isinstance(n, str) and _SNAP_NAME.match(n) for n in names):
        return "fail", tr("Not a package StellarHub can update."), False
    code, out = stream([pkexec, snap, "refresh", *names], job, on_line, timeout=7200)
    if code == 0:
        return "done", None, False
    if code in (126, 127):   # pkexec: the dialog was dismissed / not authorized
        return "fail", tr("You didn't give permission, so nothing was updated."), False
    if code is None and job is not None and getattr(job, "cancelled", False):
        return "cancel", None, False
    return "fail", last_line(out) or tr("Failed"), False


# ---------------------------------------------------------------------------------------------------- Arch
_CU_LINE = re.compile(r"^\s*([A-Za-z0-9@._+-]+)\s+(\S+)\s+->\s+(\S+)")
_REBOOT_PKGS = re.compile(r"^(linux(-lts|-zen|-hardened|-rt)?|systemd|glibc|nvidia(-open|-lts)?|amd-ucode|intel-ucode)$")


def parse_checkupdates(text):
    """`checkupdates` (pacman-contrib): "name old -> new" (a trailing [ignored] is left out). Every row is whole: on
    Arch a partial update can break the system, so they are only updated all together (pacman -Syu)."""
    rows = []
    for ln in (text or "").splitlines():
        if "[ignored]" in ln:
            continue
        m = _CU_LINE.match(ln)
        if m:
            rows.append(item("pacman", m.group(1), m.group(1), m.group(2), m.group(3), cat="system", pub="pacman",
                             whole=True, reboot=bool(_REBOOT_PKGS.match(m.group(1)))))
    return rows


def checkupdates(job=None):
    """(rows, error, missing): missing is the package to install when pacman is here but checkupdates is not."""
    ck = which("checkupdates")
    if not ck:
        return [], None, "pacman-contrib"
    code, out, err = run([ck], timeout=300)
    if code == 2:   # no updates
        return [], None, None
    if code is None or code != 0:
        return [], last_line(err, out) or "checkupdates", None
    return parse_checkupdates(out), None, None


def pacman_upgrade(job, it, on_line=None):
    """Everything at once, only when the page says the user confirmed it (it.confirmed) and asks for all ("*")."""
    pacman, pkexec = which("pacman"), which("pkexec")
    if it.get("ref") != "*" or it.get("confirmed") is not True:
        return "fail", tr("On Arch everything is updated together, after you confirm it."), False
    if not pacman:
        return "fail", tr("pacman isn't installed."), False
    if not pkexec:
        return "fail", tr("pkexec isn't installed, so StellarHub can't ask for permission."), False
    code, out = stream([pkexec, pacman, "-Syu", "--noconfirm"], job, on_line, timeout=7200)
    if code == 0:
        reboot = any(_REBOOT_PKGS.match(m) for m in re.findall(r"upgrading (\S+)\.\.\.", out or ""))
        return "done", None, reboot
    if code in (126, 127):
        return "fail", tr("You didn't give permission, so nothing was updated."), False
    if code is None and job is not None and getattr(job, "cancelled", False):
        return "cancel", None, False
    return "fail", last_line(out) or tr("Failed"), False


def open_linux_updates():
    """The desktop's own software centre, on its updates page when it has one."""
    for argv in (["gnome-software", "--mode=updates"], ["plasma-discover", "--mode", "update"],
                 ["mintupdate"], ["update-manager"], ["pamac-manager", "--updates"]):
        exe = which(argv[0])
        if not exe:
            continue
        try:
            subprocess.Popen([exe, *argv[1:]], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
            return True
        except OSError:
            continue
    return False


# ---------------------------------------------------------------------------------------------------- together
def gather(*fns):
    """Run the managers' reads at once (each is a separate program: the slowest decides) and return their results
    in order; one that raises gives None."""
    out = [None] * len(fns)

    def one(i, f):
        try:
            out[i] = f()
        except Exception as e:  # noqa: BLE001  a parser bug must not hide the other managers
            print(f"[packages] {getattr(f, '__name__', f)}: {e}", flush=True)
    ts = [threading.Thread(target=one, args=(i, f), daemon=True) for i, f in enumerate(fns)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    return out
