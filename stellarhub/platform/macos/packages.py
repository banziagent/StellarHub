"""macOS: what the Program Updater checks and updates (base.packages):

  - apps: Homebrew (formulae and casks, auto-updating casks too: brew outdated --json=v2 --greedy-auto-updates;
    brew upgrade --formula|--cask <name>) and the Mac App Store through mas when it is installed (mas outdated,
    mas upgrade <id>; as root through macOS' own password prompt when mas wants it);
  - the system: softwareupdate -l, listed only. Installing macOS updates needs an administrator and usually a restart,
    so the page opens System Settings > General > Software Update for it (open_system_updates).

The shared code (finding the tools, running them, the parsers) is posix/packages.py."""
from ..posix import packages as _p

NATIVE = False
_UPGRADE = {"brew": _p.brew_upgrade, "mas": _p.mas_upgrade}


def managers():
    """[{id, name, found, scope ("apps" | "system"), install (what to install to have it, "" when it is there)}]."""
    brew, mas = bool(_p.which("brew")), bool(_p.which("mas"))
    return [
        {"id": "brew", "name": "Homebrew", "found": brew, "scope": "apps", "install": "" if brew else "https://brew.sh"},
        {"id": "mas", "name": "Mac App Store (mas)", "found": mas, "scope": "apps",
         "install": "" if mas else "brew install mas"},
        {"id": "softwareupdate", "name": "Software Update", "found": True, "scope": "system", "install": ""},
    ]


def outdated(job=None):
    (brew_rows, pins, brew_err), (mas_rows, mas_err) = _p.gather(lambda: _p.brew_outdated(job),
                                                                 lambda: _p.mas_outdated(job))
    errors = {k: v for k, v in (("brew", brew_err), ("mas", mas_err)) if v}
    return {"items": brew_rows + mas_rows, "pins": pins, "errors": errors, "managers": managers()}


def system_updates(job=None):
    rows, err = _p.softwareupdate_list(job)
    return {"tool": "softwareupdate", "items": rows, "error": err, "missing": None, "manual": True, "whole": False,
            "reboot": False}


def upgrade(job, item, on_line=None):
    mgr = (item or {}).get("mgr")
    if mgr == "softwareupdate":   # macOS' own updates are never installed here
        return "fail", _p.tr("Install it from System Settings > General > Software Update."), False
    f = _UPGRADE.get(mgr)
    if f is None:
        return "fail", _p.tr("Not a package StellarHub can update."), False
    return f(job, item, on_line)


def open_system_updates():
    return _p.open_macos_updates()
