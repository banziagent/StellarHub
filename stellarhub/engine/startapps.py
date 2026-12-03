"""The Start menu's apps read inside this process, the rows `Get-StartApps | Select-Object Name, AppID` gives,
without starting PowerShell (~0.15 s here; the cmdlet took 0.6 s warm and about 2 s on a first call in the app):

    start_apps() -> [{"Name": ..., "AppID": ...}, ...]

Get-StartApps lists the shell's Applications folder (FOLDERID_AppsFolder, what shell:AppsFolder shows): each item's
display name and its parsing name inside the folder (an app's AppUserModelID, or a path for a desktop shortcut), in
the order the folder enumerates them, then sorted by name. That sort is .NET's Array.Sort with the current culture's
comparer (CompareStringEx with the user's locale), which is not stable, so it is reproduced with
secstatus.net_sort: on this PC the same 203 rows in the same order, the 19 names that appear twice included.
Raises OSError when the folder can't be read (the caller then runs the cmdlet)."""
import ctypes
from ctypes import wintypes as wt

FOLDERID_AppsFolder = "{1e87508d-89c2-42f0-8a7e-645a0f50ca58}"
_IID_IShellItem = "{43826d1e-e718-42ee-bc55-a1e261c37bfe}"
_IID_IEnumShellItems = "{70629033-e363-4a28-a567-0db78006e6d7}"
_BHID_EnumItems = "{94f60519-2850-4924-aa5a-d15e84868039}"
_SIGDN_NORMALDISPLAY = 0
_SIGDN_PARENTRELATIVEPARSING = ctypes.c_int(0x80018001).value
_CSTR_EQUAL = 2


class _GUID(ctypes.Structure):
    _fields_ = [("d1", wt.DWORD), ("d2", wt.WORD), ("d3", wt.WORD), ("d4", ctypes.c_ubyte * 8)]


def _guid(text):
    g = _GUID()
    ctypes.OleDLL("ole32").CLSIDFromString(text, ctypes.byref(g))
    return g


def _method(obj, index, *args):
    """The COM method at `index` of obj's vtable, as a callable taking obj first (failed HRESULTs raise OSError)."""
    vtbl = ctypes.cast(ctypes.cast(obj, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
    return ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, *args)(vtbl[index])


def _release(obj):
    if obj:
        vtbl = ctypes.cast(ctypes.cast(obj, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
        ctypes.WINFUNCTYPE(wt.ULONG, ctypes.c_void_p)(vtbl[2])(obj)


def _name(item, sigdn):
    ole = ctypes.windll.ole32
    s = ctypes.c_void_p()
    _method(item, 5, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))(item, sigdn, ctypes.byref(s))   # GetDisplayName
    try:
        return ctypes.wstring_at(s.value) if s.value else ""
    finally:
        ole.CoTaskMemFree(s)


def enumerate_apps():
    """The Applications folder's items in the folder's own order: [{"Name", "AppID"}]."""
    ole = ctypes.windll.ole32
    init = ole.CoInitializeEx(None, 0x2)        # apartment; S_OK/S_FALSE need a CoUninitialize
    folder, items = ctypes.c_void_p(), ctypes.c_void_p()
    try:
        ctypes.OleDLL("shell32").SHGetKnownFolderItem(ctypes.byref(_guid(FOLDERID_AppsFolder)), 0, None,
                                                      ctypes.byref(_guid(_IID_IShellItem)), ctypes.byref(folder))
        _method(folder, 3, ctypes.c_void_p, ctypes.POINTER(_GUID), ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p))(
            folder, None, ctypes.byref(_guid(_BHID_EnumItems)), ctypes.byref(_guid(_IID_IEnumShellItems)), ctypes.byref(items))
        nxt = _method(items, 3, wt.ULONG, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wt.ULONG))
        out = []
        while True:
            item, got = ctypes.c_void_p(), wt.ULONG()
            if nxt(items, 1, ctypes.byref(item), ctypes.byref(got)) != 0 or not got.value:
                break
            try:
                out.append({"Name": _name(item, _SIGDN_NORMALDISPLAY), "AppID": _name(item, _SIGDN_PARENTRELATIVEPARSING)})
            finally:
                _release(item)
        return out
    finally:
        _release(items)
        _release(folder)
        if init in (0, 1):
            ole.CoUninitialize()


def _culture_compare():
    k32 = ctypes.WinDLL("kernel32")
    f = k32.CompareStringEx
    f.argtypes = [wt.LPCWSTR, wt.DWORD, wt.LPCWSTR, ctypes.c_int, wt.LPCWSTR, ctypes.c_int, ctypes.c_void_p,
                  ctypes.c_void_p, wt.LPARAM]
    f.restype = ctypes.c_int

    def cmp(a, b):
        r = f(None, 0, a["Name"], -1, b["Name"], -1, None, None, 0)   # LOCALE_NAME_USER_DEFAULT, no flags
        if not r:
            raise OSError("CompareStringEx failed")
        return r - _CSTR_EQUAL
    return cmp


def start_apps():
    """Get-StartApps' rows: the folder's items sorted by name exactly as the cmdlet sorts them."""
    from .secstatus import net_sort
    return net_sort(enumerate_apps(), _culture_compare())
