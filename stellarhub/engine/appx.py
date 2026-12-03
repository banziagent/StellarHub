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


def _families():
    """Family names (name_publisherid) of the packages in the user's repository."""
    out = set()
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REPO) as k:
        i = 0
        while True:
            try:
                n = winreg.EnumKey(k, i)
            except OSError:
                break
            i += 1
            parts = n.split("_")
            if len(parts) == 5:         # name_version_arch_resourceid_publisherid
                out.add(parts[0] + "_" + parts[4])
    return out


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
    for fam in sorted(_families()):
        for full in _installed(fam):
            loc = _path(full)
            if _is_main(loc):
                out.append({"Name": full.split("_")[0], "PackageFamilyName": fam, "PackageFullName": full,
                            "InstallLocation": loc})
    return out
