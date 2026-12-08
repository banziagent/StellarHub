"""Linux: what the Program Updater checks and updates (base.packages):

  - apps: Flatpak, the user's and the system's installations (flatpak remote-ls --updates; flatpak update -y
    --user|--system <app>//<branch>: the system one asks polkit itself), and snaps (snap refresh --list; updating is
    root's: pkexec snap refresh <names>);
  - the system: PackageKit (pkgcli list-updates / pkgcli update <names> since PackageKit 1.3.4, pkcon get-updates /
    pkcon update <package ids> before: it covers apt, dnf and zypper, and polkit asks for the password), or on Arch and its family, where pacman is, checkupdates to list and pkexec pacman -Syu
    --noconfirm to update. On Arch a partial update can leave the system broken, so its rows are "whole": the page
    only offers all of them at once, after a question that says so, and sends confirmed=True.

The shared code (finding the tools, running them, the parsers) is posix/packages.py."""
from ..posix import packages as _p

NATIVE = False
_UPGRADE = {"packagekit": _p.packagekit_upgrade, "flatpak": _p.flatpak_upgrade, "snap": _p.snap_upgrade,
            "pacman": _p.pacman_upgrade}


def _arch():
    return bool(_p.which("pacman"))


def managers():
    """[{id, name, found, scope ("apps" | "system"), install (the package to install to have it, "" when it is
    there)}]. The system's manager is pacman on Arch, else PackageKit."""
    fp, sn = bool(_p.which("flatpak")), bool(_p.which("snap"))
    out = [{"id": "flatpak", "name": "Flatpak", "found": fp, "scope": "apps", "install": "" if fp else "flatpak"},
           {"id": "snap", "name": "Snap", "found": sn, "scope": "apps", "install": "" if sn else "snapd"}]
    if _arch():
        ck = bool(_p.which("checkupdates"))
        out.append({"id": "pacman", "name": "pacman", "found": ck, "scope": "system",
                    "install": "" if ck else "pacman-contrib"})
    else:
        pk = bool(_p.packagekit_client()[0])
        out.append({"id": "packagekit", "name": "PackageKit", "found": pk, "scope": "system",
                    "install": "" if pk else "packagekit"})
    return out


def outdated(job=None):
    (fp_rows, fp_err), (sn_rows, sn_err) = _p.gather(lambda: _p.flatpak_outdated(job), lambda: _p.snap_outdated(job))
    errors = {k: v for k, v in (("flatpak", fp_err), ("snap", sn_err)) if v}
    return {"items": fp_rows + sn_rows, "pins": {}, "errors": errors, "managers": managers()}


def system_updates(job=None):
    if _arch():
        rows, err, missing = _p.checkupdates(job)
        return {"tool": None if missing else "pacman", "items": rows, "error": err, "missing": missing,
                "manual": False, "whole": True, "reboot": False}
    if not _p.packagekit_client()[0]:
        return {"tool": None, "items": [], "error": None, "missing": "packagekit", "manual": False,
                "whole": False, "reboot": False}
    rows, err = _p.packagekit_updates(job)
    return {"tool": "packagekit", "items": rows, "error": err, "missing": None, "manual": False, "whole": False,
            "reboot": _p.reboot_required()}


def upgrade(job, item, on_line=None):
    f = _UPGRADE.get((item or {}).get("mgr"))
    if f is None:
        return "fail", _p.tr("Not a package StellarHub can update."), False
    return f(job, item, on_line)


def open_system_updates():
    return _p.open_linux_updates()
