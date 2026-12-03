"""The current user's packaged (Store / MSIX) apps read inside this process, the rows
`Get-AppxPackage -PackageTypeFilter Main` gives, without starting PowerShell (~0.1 s here; the cmdlet took 1-6 s):

    main_packages() -> [{"Name", "PackageFamilyName", "PackageFullName", "InstallLocation"}]

The package families come from the user's AppModel repository in the registry; Windows itself says which packages of
each family are installed for this user (GetPackagesByPackageFamily) and where (GetPackagePathByFullName), so a stale
registry entry is not listed. Framework, resource and optional packages are left out by their manifest, as the Main
filter leaves them out. Raises OSError when the API or the registry key is missing (the caller uses PowerShell)."""
import ctypes
import os
import re
import winreg
from ctypes import wintypes as wt

REPO = r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages"
_ERROR_INSUFFICIENT_BUFFER = 122
_NOT_MAIN = [re.compile(p, re.I) for p in (r"<(\w+:)?Framework>\s*true\s*</", r"<(\w+:)?ResourcePackage>\s*true\s*</")] + \
    [re.compile(r"<(\w+:)?MainPackageDependency\b")]

_k32 = None


def _api():
    global _k32
    if _k32 is None:
        k = ctypes.WinDLL("kernel32")
        k.GetPackagesByPackageFamily.argtypes = [wt.LPCWSTR, ctypes.POINTER(wt.UINT), ctypes.c_void_p,
                                                 ctypes.POINTER(wt.UINT), ctypes.c_void_p]
        k.GetPackagesByPackageFamily.restype = wt.LONG
        k.GetPackagePathByFullName.argtypes = [wt.LPCWSTR, ctypes.POINTER(wt.UINT), wt.LPWSTR]
        k.GetPackagePathByFullName.restype = wt.LONG
        _k32 = k
    return _k32


ALL_USERS = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Appx\AppxAllUserStore\Applications"
_FOLDERS = (os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "SystemApps"),
            os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "WindowsApps"))


def _family_of(name):
    """'name_version_arch_resourceid_publisherid' (a full name) or 'name_publisherid' (a family) -> family, else None."""
    parts = name.split("_")
    if len(parts) == 5 and parts[0] and parts[4]:
        return parts[0] + "_" + parts[4]
    if len(parts) == 2 and all(parts):
        return name
    return None


def _subkeys(root, path):
    out = []
    with winreg.OpenKey(root, path) as k:
        i = 0
        while True:
            try:
                out.append(winreg.EnumKey(k, i))
            except OSError:
                break
            i += 1
    return out


def _families():
    """Family names (name_publisherid) that may be installed for this user. The user's AppModel repository in the
    registry is the main source (its key missing raises OSError, so the caller uses PowerShell), but it can lag behind
    what Windows has registered (a GitHub runner's account missed WSL, Feedback Hub and Narrator's quick start there),
    so the all-users store and the package folders are added too: a family from any of them is only listed when
    Windows says it is installed for this user (GetPackagesByPackageFamily)."""
    names = _subkeys(winreg.HKEY_CURRENT_USER, REPO)
    try:
        names += _subkeys(winreg.HKEY_LOCAL_MACHINE, ALL_USERS)
    except OSError:
        pass
    for d in _FOLDERS:
        try:
            names += os.listdir(d)
        except OSError:
            pass
    out = {}
    for n in names:
        f = _family_of(n)
        if f:
            out.setdefault(f.lower(), f)
    return set(out.values())


def _installed(family):
    """Full names of the family's packages installed for this user."""
    k = _api()
    cnt, blen = wt.UINT(0), wt.UINT(0)
    rc = k.GetPackagesByPackageFamily(family, ctypes.byref(cnt), None, ctypes.byref(blen), None)
    if rc not in (0, _ERROR_INSUFFICIENT_BUFFER) or not cnt.value:
        return []
    names = (ctypes.c_wchar_p * cnt.value)()
    buf = ctypes.create_unicode_buffer(max(1, blen.value))
    if k.GetPackagesByPackageFamily(family, ctypes.byref(cnt), names, ctypes.byref(blen), buf) != 0:
        return []
    return [names[i] for i in range(cnt.value)]


def _path(full):
    k = _api()
    n = wt.UINT(0)
    k.GetPackagePathByFullName(full, ctypes.byref(n), None)
    if not n.value:
        return ""
    buf = ctypes.create_unicode_buffer(n.value + 1)
    return buf.value if k.GetPackagePathByFullName(full, ctypes.byref(n), buf) == 0 else ""


def _is_main(loc):
    try:
        with open(os.path.join(loc, "AppxManifest.xml"), "rb") as fh:
            txt = fh.read().decode("utf-8", "ignore")
    except OSError:
        return True             # listed as the cmdlet lists it; its caller skips a package without a manifest
    return not any(p.search(txt) for p in _NOT_MAIN)


def main_packages():
    try:
        _api()
    except AttributeError as e:     # Windows without the packaging API
        raise OSError(str(e)) from e
    out = []
    seen = set()
    for fam in sorted(_families(), key=str.lower):
        for full in _installed(fam):
            if full.lower() in seen:
                continue
            seen.add(full.lower())
            loc = _path(full)
            if _is_main(loc):
                out.append({"Name": full.split("_")[0], "PackageFamilyName": _family_of(full) or fam,
                            "PackageFullName": full, "InstallLocation": loc})
    return out
