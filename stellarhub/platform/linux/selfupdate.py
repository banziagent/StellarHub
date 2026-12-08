"""Linux: how StellarHub updates itself (base.selfupdate), by how it was installed.

AppImage (StellarHub-X-x86_64.AppImage): the AppImage runtime says where its file is ($APPIMAGE; the program runs from
the image mounted at $APPDIR). The updater is that file started again with --self-update (the app's own mount goes
away when the app closes); once the download is verified it is copied beside the AppImage, checked once more and put
in its place with os.replace: atomic, and the copy that is running keeps reading the old file it has open. The app
then starts the new file with --wait-pid and closes. The file keeps its name (a launcher or a menu entry that points
to it keeps working), even if the name says the old version.

.deb (stellarhub_X_amd64.deb, installed in /opt/stellarhub with the marker file .package = "deb"): the package is
downloaded and verified into the cache folder; when the app closes, this program (still the old version) runs
--finish-update: it checks the file's signature once more and installs it with `pkexec apt-get install`, which makes
the desktop ask for an administrator's password (the user's "Update now" click came first), then opens StellarHub.
Nothing is installed if the password is not given; the app then opens as it was and says the update did not install.

Anything else (from the source code, an AppImage in a folder this user can't write, an unpacked copy): no automatic
update, the release page is offered (mode "page" / "source")."""
import os
import shutil
import subprocess
import sys

from ..posix.selfupdate import FROZEN, Refused, lock, sha256, spawn, under, wait_pid, writable  # noqa: F401

NATIVE = False
DEB_DIR = "/opt/stellarhub"
DEB_MARKER = ".package"   # in DEB_DIR: "deb" (packaging/build_linux.sh)


def appimage():
    """The AppImage file this copy runs from, or None. Only when this program really runs from the image the runtime
    mounted ($APPDIR), so a stray APPIMAGE in the environment changes nothing."""
    p, d = os.environ.get("APPIMAGE") or "", os.environ.get("APPDIR") or ""
    if not (FROZEN and p and d and os.path.isfile(p) and under(sys.executable, d)):
        return None
    return os.path.realpath(p)


def deb():
    """True when this copy is the one the .deb installed (/opt/stellarhub with its marker)."""
    if not FROZEN or not under(sys.executable, DEB_DIR):
        return False
    try:
        with open(os.path.join(DEB_DIR, DEB_MARKER), encoding="utf-8") as fh:
            return fh.read().strip() == "deb"
    except OSError:
        return False


def asset_kind(portable=False):
    return "deb" if deb() else "appimage"


def mode():
    if not FROZEN:
        return "source"
    a = appimage()
    if a:
        return "appimage" if writable(os.path.dirname(a)) and os.access(a, os.W_OK) else "page"
    if deb() and shutil.which("pkexec") and shutil.which("apt-get"):
        return "deb"
    return "page"


def update_dir():
    from . import paths
    return os.path.join(paths.local_dir(), "update")


def updater_cmd():
    a = appimage()
    return [a, "--self-update"] if a else [sys.executable, "--self-update"]


def install(path, ver):
    if not deb():
        a = appimage()
        if not a:
            raise Refused("apply", "not an AppImage")
        want = sha256(path)
        tmp = os.path.join(os.path.dirname(a), "." + os.path.basename(a) + ".new")
        try:
            shutil.copyfile(path, tmp)
            os.chmod(tmp, 0o755)
            if sha256(tmp) != want:  # (a full disk, a copy cut short)
                raise Refused("apply", "the copy beside the AppImage is not the verified file")
            os.replace(tmp, a)
        except BaseException:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise
        try:
            os.remove(path)
        except OSError:
            pass
        return {"appimage": a}
    return {}  # the .deb is installed once the app has closed (apply)


def reopen_cmd(st, pid):
    if deb():
        f = str((st or {}).get("file") or "")
        return [sys.executable, "--finish-update", f, str(pid)] if f else []
    a = appimage()
    return [a, "--wait-pid", str(pid)] if a else []


def apply(dst, st):
    if not deb():
        raise Refused("apply", "not installed from the .deb")
    pk, apt = shutil.which("pkexec"), shutil.which("apt-get")
    if not pk or not apt:
        raise Refused("admin", "pkexec or apt-get is missing")
    # --no-remove: apt stops instead of removing another package to make room for this one
    r = subprocess.run([pk, apt, "install", "-y", "--no-remove", os.path.abspath(dst)], stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=1800)
    out = (r.stdout or b"").decode("utf-8", "replace")
    print("[update] apt-get:", out[-2000:], flush=True)
    if r.returncode in (126, 127):  # pkexec: the password dialog was dismissed, or not authorized
        raise Refused("admin", "the administrator password was not given")
    if r.returncode != 0:
        raise Refused("apply", out.strip().splitlines()[-1][:200] if out.strip() else f"apt-get exit {r.returncode}")
    return program(dst)


def program(dst):
    return os.path.join(DEB_DIR, "StellarHub") if deb() else sys.executable
