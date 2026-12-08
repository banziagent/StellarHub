"""macOS: how StellarHub updates itself (base.selfupdate). The release file is StellarHub-X-macos-arm64.zip (the .app
compressed with `ditto -c -k --keepParent`, which keeps its links, signature and attributes).

The updater (this program with --self-update) downloads and verifies it, unpacks it with ditto into a folder beside the
bundle (<folder of the .app>/.StellarHub.update, the same volume, so the swap is a rename), checks that what came out
is StellarHub.app of that version with an intact signature (codesign --verify --deep --strict; ad hoc today, Developer
ID once the project has one) and says "ready". The app then starts the NEW copy with --finish-update <bundle> <pid> and
closes; the new copy waits for it to be gone, renames the old bundle aside, moves itself into its place, removes the
old one and opens StellarHub. If the move fails, the old bundle goes back and opens.

A file downloaded by the app itself (urllib) never gets the quarantine attribute, so Gatekeeper does not ask again
after an update (only the first time, for the .dmg a browser downloaded); the attribute is removed from the unpacked
copy anyway. A bundle this user can't write (an account without administrator rights in /Applications, the .dmg
itself, a translocated copy run from Downloads) does not update itself: the release page is offered ("page")."""
import os
import plistlib
import shutil
import subprocess
import sys

from ..posix.selfupdate import FROZEN, Refused, lock, spawn, under, wait_pid, writable  # noqa: F401

NATIVE = False
STAGE = ".StellarHub.update"
APP = "StellarHub.app"


def bundle(exe=None):
    """The .app the program `exe` (this one) runs from (…/StellarHub.app/Contents/MacOS/StellarHub), or None."""
    if exe is None:
        if not FROZEN:
            return None
        exe = sys.executable
    exe = os.path.realpath(exe)
    macos = os.path.dirname(exe)
    b = os.path.dirname(os.path.dirname(macos))
    if os.path.basename(macos) == "MacOS" and os.path.basename(os.path.dirname(macos)) == "Contents" and b.endswith(".app"):
        return b
    return None


def _exe(app):
    return os.path.join(app, "Contents", "MacOS", "StellarHub")


def asset_kind(portable=False):
    return "macos"


def mode():
    if not FROZEN:
        return "source"
    b = bundle()
    if not b or "/AppTranslocation/" in b:
        return "page"
    return "app" if writable(os.path.dirname(b)) and writable(b) else "page"


def update_dir():
    from . import paths
    return os.path.join(paths.local_dir(), "update")


def updater_cmd():
    return [sys.executable, "--self-update"]


def _stage(b):
    return os.path.join(os.path.dirname(b), STAGE)


def _version(app):
    try:
        with open(os.path.join(app, "Contents", "Info.plist"), "rb") as fh:
            return str(plistlib.load(fh).get("CFBundleShortVersionString") or "")
    except (OSError, ValueError, plistlib.InvalidFileException):
        return ""


def _codesign_ok(app):
    try:
        r = subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", app], stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=300)
    except (OSError, subprocess.SubprocessError) as e:
        print("[update] codesign:", e, flush=True)
        return False
    if r.returncode != 0:
        print("[update] codesign:", (r.stdout or b"").decode("utf-8", "replace")[-1000:], flush=True)
    return r.returncode == 0


def install(path, ver):
    b = bundle()
    if not b:
        raise Refused("apply", "not inside StellarHub.app")
    stage = _stage(b)
    shutil.rmtree(stage, ignore_errors=True)
    os.makedirs(stage)
    try:
        r = subprocess.run(["/usr/bin/ditto", "-x", "-k", path, stage], stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=600)
        if r.returncode != 0:
            raise Refused("apply", "ditto: " + (r.stdout or b"").decode("utf-8", "replace")[-200:])
        new = os.path.join(stage, APP)
        if sorted(os.listdir(stage)) != [APP] or os.path.islink(new) or not os.path.isfile(_exe(new)):
            raise Refused("apply", "the update holds no StellarHub.app")
        if _version(new) != ver:
            raise Refused("signature", f"the bundle says version {_version(new) or '?'}, the release {ver}")
        if not _codesign_ok(new):
            raise Refused("signature", "the bundle's code signature does not verify")
        subprocess.run(["/usr/bin/xattr", "-dr", "com.apple.quarantine", new], stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    try:
        os.remove(path)
    except OSError:
        pass
    return {"new": new}


def reopen_cmd(st, pid):
    b, new = bundle(), str((st or {}).get("new") or "")
    if not b or not new or os.path.realpath(os.path.dirname(new)) != os.path.realpath(_stage(b)):
        return []
    if not os.path.isfile(_exe(new)):
        return []
    return [_exe(new), "--finish-update", b, str(pid)]


def apply(dst, st):
    """Run by the NEW copy (in <folder>/.StellarHub.update/StellarHub.app) once the old one has closed."""
    new, dst = bundle(), os.path.realpath(dst)
    if not new or not dst.endswith(".app") or os.path.realpath(os.path.dirname(new)) != os.path.realpath(_stage(dst)):
        raise Refused("apply", "this copy is not where an update waits")
    if not _codesign_ok(new):
        raise Refused("signature", "the bundle's code signature does not verify")
    old = dst + ".old"
    shutil.rmtree(old, ignore_errors=True)
    os.rename(dst, old)
    try:
        os.rename(new, dst)
    except OSError:
        os.rename(old, dst)
        raise
    shutil.rmtree(old, ignore_errors=True)
    shutil.rmtree(_stage(dst), ignore_errors=True)
    return _exe(dst)


def program(dst):
    return _exe(os.path.realpath(dst))
