"""Privacy > Protection's Windows readings taken inside this process, the same rows the two PowerShell scripts in
privacy.py (_SC2_PS, _QFE_PS) give, without starting powershell.exe:

    sc2() -> {"mp": Get-MpComputerStatus' fields or None, "av": [...], "fwp": [...], "fw": [...], "bl": ...}
    qfe() -> {"sec": newest security update or None, "any": newest update or None, "tpm": [...]}

Defender's status is WMI's MSFT_MpComputerStatus (what Get-MpComputerStatus reads), Security Center's products are
root/SecurityCenter2, the firewall profiles are MSFT_NetFirewallProfile (Get-NetFirewallProfile), BitLocker is the
shell's System.Volume.BitLockerProtection of the system drive, the updates are Win32_QuickFixEngineering and the TPM
is the present SecurityDevices from SetupAPI (Get-PnpDevice). Values are written the way the scripts wrote them
(enum names, dates as .NET's ToString('o')), and the newest update is picked the way Sort-Object picks it, ties
included. ImportError/OSError/ValueError when something can't be read as the script would: the caller then runs it."""
import ctypes
import datetime
import os
import re
from ctypes import wintypes as wt

from . import wmi

_GPO_BOOL = {0: "False", 1: "True", 2: "NotConfigured"}            # NetSecurity.GpoBoolean
_ACTION = {0: "NotConfigured", 2: "Allow", 4: "Block"}              # NetSecurity.Action
_CIM = re.compile(r"^(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})\.(\d{6})([+-])(\d{3})$")


# ------------------------------------------------------------------------------------------------- dates
def cim_o(value):
    """A CIM datetime as Get-CimInstance's DateTime (local time) writes it with ToString('o'):
    "2026-12-02T00:03:54.2708010+01:00". None for no value."""
    if value in (None, ""):
        return None
    m = _CIM.match(str(value))
    if not m:
        raise ValueError(f"CIM date {value!r}")
    y, mo, d, h, mi, s, us, sign, off = m.groups()
    utc = datetime.datetime(int(y), int(mo), int(d), int(h), int(mi), int(s), int(us)) - \
        datetime.timedelta(minutes=int(off) * (1 if sign == "+" else -1))
    loc = utc.replace(tzinfo=datetime.timezone.utc).astimezone()
    return loc.strftime("%Y-%m-%dT%H:%M:%S") + ".%06d0" % loc.microsecond + loc.isoformat()[-6:]


_QFE_DATE = re.compile(r"^\s*(\d{1,2})/(\d{1,2})/(\d{4})(?:\s+(\d{1,2}):(\d{2})(?::(\d{2}))?\s*([AP]M)?)?\s*$", re.I)


def qfe_date(value):
    """Win32_QuickFixEngineering.InstalledOn as PowerShell's type data reads it ([DateTime]::Parse(value,
    invariant format), so "11/23/2026" is November 23): a naive datetime, None for no value. Raises ValueError
    for a text that is not month/day/year (the caller lets PowerShell read it)."""
    if value in (None, ""):
        return None
    m = _QFE_DATE.match(str(value))
    if not m:
        raise ValueError(f"InstalledOn {value!r}")
    mo, d, y, h, mi, s, ampm = m.groups()
    h = int(h or 0)
    if ampm:
        h = h % 12 + (12 if ampm.upper() == "PM" else 0)
    return datetime.datetime(int(y), int(mo), int(d), h, int(mi or 0), int(s or 0))


def dt_o(dt):
    """A naive (DateTimeKind.Unspecified) datetime as .NET's ToString('o'): "2026-11-23T00:00:00.0000000"."""
    return dt.strftime("%Y-%m-%dT%H:%M:%S") + ".%06d0" % dt.microsecond


# ------------------------------------------------------------------------------------------------- Sort-Object
def net_sort(items, cmp):
    """items sorted in place exactly as Windows PowerShell 5.1's Sort-Object leaves them: .NET's
    DepthLimitedQuickSort (Array.Sort for code built before .NET 4.5), which is not stable, so items that compare
    equal come out in its order, not in the input's (on 8 updates with 2 per date, it was not the input's)."""
    def swap_if_greater(a, b):
        if a != b and cmp(items[a], items[b]) > 0:
            items[a], items[b] = items[b], items[a]

    def heapsort(lo, hi):
        n = hi - lo + 1

        def down(i, n):
            d = items[lo + i - 1]
            while i <= n >> 1:
                child = 2 * i
                if child < n and cmp(items[lo + child - 1], items[lo + child]) < 0:
                    child += 1
                if not cmp(d, items[lo + child - 1]) < 0:
                    break
                items[lo + i - 1] = items[lo + child - 1]
                i = child
            items[lo + i - 1] = d
        for i in range(n >> 1, 0, -1):
            down(i, n)
        for i in range(n, 1, -1):
            items[lo], items[lo + i - 1] = items[lo + i - 1], items[lo]
            down(1, i - 1)

    def qs(left, right, depth):
        while True:
            if depth == 0:
                heapsort(left, right)
                return
            i, j = left, right
            mid = i + ((j - i) >> 1)
            swap_if_greater(i, mid)
            swap_if_greater(i, j)
            swap_if_greater(mid, j)
            x = items[mid]
            while True:
                while cmp(items[i], x) < 0:
                    i += 1
                while cmp(x, items[j]) < 0:
                    j -= 1
                if i > j:
                    break
                if i < j:
                    items[i], items[j] = items[j], items[i]
                i += 1
                j -= 1
                if i > j:
                    break
            depth -= 1
            if j - left <= right - i:
                if left < j:
                    qs(left, j, depth)
                left = i
            else:
                if i < right:
                    qs(i, right, depth)
                right = j
            if left >= right:
                return
    if len(items) > 1:
        qs(0, len(items) - 1, 32)
    return items


# ------------------------------------------------------------------------------------------------- BitLocker
class _GUID(ctypes.Structure):
    _fields_ = [("d1", wt.DWORD), ("d2", wt.WORD), ("d3", wt.WORD), ("d4", ctypes.c_ubyte * 8)]


class _PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", _GUID), ("pid", wt.DWORD)]


class _PROPVARIANT(ctypes.Structure):
    _fields_ = [("vt", wt.USHORT), ("r1", wt.WORD), ("r2", wt.WORD), ("r3", wt.WORD), ("v", ctypes.c_int64),
                ("v2", ctypes.c_int64)]


_IID_IPropertyStore = "{886d8eeb-8cf2-4446-8d02-cdba1dbdcf99}"
_VT_INT = {2: ctypes.c_int16, 3: ctypes.c_int32, 16: ctypes.c_int8, 17: ctypes.c_uint8, 18: ctypes.c_uint16,
           19: ctypes.c_uint32, 22: ctypes.c_int32, 23: ctypes.c_uint32}


def bitlocker(drive=None):
    """(New-Object -ComObject Shell.Application).NameSpace('C:\\').Self.ExtendedProperty(
    'System.Volume.BitLockerProtection'): an int, None when the shell has no value."""
    drive = drive or (os.environ.get("SystemDrive", "C:") + "\\")
    ole, propsys, shell = ctypes.OleDLL("ole32"), ctypes.OleDLL("propsys"), ctypes.OleDLL("shell32")
    init = ctypes.windll.ole32.CoInitializeEx(None, 0x2)        # apartment; S_OK/S_FALSE need a CoUninitialize
    try:
        key = _PROPERTYKEY()
        propsys.PSGetPropertyKeyFromName("System.Volume.BitLockerProtection", ctypes.byref(key))
        iid = _GUID()
        ole.CLSIDFromString(_IID_IPropertyStore, ctypes.byref(iid))
        store = ctypes.c_void_p()
        shell.SHGetPropertyStoreFromParsingName(drive, None, 0, ctypes.byref(iid), ctypes.byref(store))
        vtbl = ctypes.cast(ctypes.cast(store, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
        release = ctypes.WINFUNCTYPE(wt.ULONG, ctypes.c_void_p)(vtbl[2])
        get_value = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, ctypes.POINTER(_PROPERTYKEY),
                                       ctypes.POINTER(_PROPVARIANT))(vtbl[5])
        pv = _PROPVARIANT()
        try:
            get_value(store, ctypes.byref(key), ctypes.byref(pv))
            if pv.vt == 0:
                return None
            t = _VT_INT.get(pv.vt)
            if t is None:
                raise ValueError(f"BitLockerProtection type {pv.vt}")
            return t(pv.v & ((1 << (8 * ctypes.sizeof(t))) - 1)).value
        finally:
            ctypes.windll.ole32.PropVariantClear(ctypes.byref(pv))
            release(store)
    finally:
        if init in (0, 1):
            ctypes.windll.ole32.CoUninitialize()


# ------------------------------------------------------------------------------------------------- the two scripts
def _mp():
    try:
        rows = wmi.query(r"root\Microsoft\Windows\Defender", "MSFT_MpComputerStatus",
                         ["AMRunningMode", "AntivirusEnabled", "RealTimeProtectionEnabled", "AntivirusSignatureLastUpdated",
                          "QuickScanEndTime", "FullScanEndTime", "IsTamperProtected", "AMProductVersion"])
    except wmi.WmiError:
        return None                     # Get-MpComputerStatus failed: the script's catch
    if not rows:
        return None
    m = rows[0]
    return {"mode": str(m.get("AMRunningMode") or ""), "av": bool(m.get("AntivirusEnabled")),
            "rt": bool(m.get("RealTimeProtectionEnabled")), "sig": cim_o(m.get("AntivirusSignatureLastUpdated")),
            "quick": cim_o(m.get("QuickScanEndTime")), "full": cim_o(m.get("FullScanEndTime")),
            "tamper": bool(m.get("IsTamperProtected")), "ver": str(m.get("AMProductVersion") or "")}


def _rows(ns, cls, props):
    try:
        return wmi.query(ns, cls, props)
    except wmi.WmiError:
        return []                       # -ErrorAction SilentlyContinue


def _bl():
    try:
        return bitlocker()
    except (OSError, ValueError):
        return None                     # the script's catch


def sc2():
    wmi._dotnet()                       # no .NET/WMI here: ImportError now, so the caller runs the script
    # the five readings are independent and each waits on its own provider (Defender's ~0.1-0.2 s, the firewall's
    # ~0.03-0.16 s): asked at the same time, the whole takes about the slowest one
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=5) as ex:
        f_mp = ex.submit(_mp)
        f_av = ex.submit(_rows, r"root\SecurityCenter2", "AntiVirusProduct", ["displayName", "productState", "pathToSignedProductExe"])
        f_fwp = ex.submit(_rows, r"root\SecurityCenter2", "FirewallProduct", ["displayName", "productState"])
        f_fw = ex.submit(_rows, r"root\StandardCimv2", "MSFT_NetFirewallProfile", ["Name", "Enabled", "DefaultInboundAction"])
        f_bl = ex.submit(_bl)
    av = [{"n": str(r.get("displayName") or ""), "s": int(r.get("productState") or 0), "p": str(r.get("pathToSignedProductExe") or "")}
          for r in f_av.result()]
    fwp = [{"n": str(r.get("displayName") or ""), "s": int(r.get("productState") or 0)} for r in f_fwp.result()]
    fw = []
    for r in f_fw.result():
        en, inb = r.get("Enabled"), r.get("DefaultInboundAction")
        fw.append({"n": str(r.get("Name") or ""), "on": _GPO_BOOL.get(en, str(en)) == "True",
                   "inb": "" if inb is None else _ACTION.get(inb, str(inb))})
    return {"mp": f_mp.result(), "av": av, "fwp": fwp, "fw": fw, "bl": f_bl.result()}


def _tpm():
    from .drivers import present_devices
    out = []
    for d in present_devices():
        if (d.prop("cls") or "").lower() == "securitydevices":
            st = "OK" if d.problem == 0 else "Unknown" if d.problem is None else "Error"
            out.append({"n": d.prop("friendly") or d.prop("desc") or "", "st": st})
    return out


def _updates():
    """{"sec", "any"}: the newest security update and the newest update, from Win32_QuickFixEngineering (2.7-4.9 s
    here: the provider asks Windows' servicing stack for every package)."""
    q = []
    for r in wmi.query(r"root\cimv2", "Win32_QuickFixEngineering", ["HotFixID", "Description", "InstalledOn"]):
        d = qfe_date(r.get("InstalledOn"))
        if d is not None:
            q.append((r, d))
    net_sort(q, lambda a, b: -((a[1] > b[1]) - (a[1] < b[1])))       # Sort-Object InstalledOn -Descending
    s = next((x for x in q if "security" in str(x[0].get("Description") or "").lower()), None)
    a = q[0] if q else None
    one = (lambda x: {"kb": str(x[0].get("HotFixID") or ""), "d": dt_o(x[1])} if x else None)
    return {"sec": one(s), "any": one(a)}


# ------------------------------------------------------------------------------------------------- servicing stamp
_CBS = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing"
_NT = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion"
_STAMP_VERSION = 1
_UPDATES_MAX_AGE = 3 * 86400            # read again at least this often, whatever the stamp says


def _key_info(root, path):
    """(subkeys, values, last write time) of a key; None when it doesn't exist."""
    import winreg
    try:
        with winreg.OpenKey(root, path, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
            return winreg.QueryInfoKey(k)
    except FileNotFoundError:
        return None


def servicing_stamp():
    """A short text that changes whenever Windows installs or removes an update (~20 ms; the update list itself takes
    seconds). Win32_QuickFixEngineering lists the servicing stack's packages, so everything that changes them is in
    it: the stack's own LastModified_UTC, the Packages key (count and last write) and the last write of each
    Package_for_* key (installing or removing one rewrites its CurrentState), the stack's session log
    (servicing\\Sessions\\Sessions.xml, written by every install or removal), the build and its update revision, and
    the old HotFix key. Raises OSError when the servicing keys can't be read (the caller then asks WMI)."""
    import hashlib
    import winreg
    hklm = winreg.HKEY_LOCAL_MACHINE
    h = hashlib.sha1()

    def add(*parts):
        h.update(("|".join(str(p) for p in parts) + "\n").encode("utf-8", "surrogatepass"))
    with winreg.OpenKey(hklm, _CBS, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
        try:
            add("cbs", winreg.QueryValueEx(k, "LastModified_UTC")[0])
        except FileNotFoundError:
            add("cbs", None)
    with winreg.OpenKey(hklm, _CBS + r"\Packages", 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
        add("packages", *winreg.QueryInfoKey(k))
        i = 0
        while True:
            try:
                name = winreg.EnumKey(k, i)
            except OSError:
                break
            i += 1
            if name[:12].lower() == "package_for_":
                with winreg.OpenKey(k, name) as sk:
                    add(name, winreg.QueryInfoKey(sk)[2])
    for path in (_CBS + r"\SessionsPending", _NT + r"\HotFix"):
        add(path, _key_info(hklm, path))
    with winreg.OpenKey(hklm, _NT, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
        for v in ("CurrentBuild", "UBR"):
            try:
                add(v, winreg.QueryValueEx(k, v)[0])
            except FileNotFoundError:
                add(v, None)
    try:
        st = os.stat(os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "servicing", "Sessions", "Sessions.xml"))
        add("sessions", st.st_mtime_ns, st.st_size)
    except OSError:
        add("sessions", None)
    return f"{_STAMP_VERSION}:{h.hexdigest()}"


def updates(cache=None, now=None):
    """_updates(), kept in the JSON file `cache` (when given) and only asked of WMI again when servicing_stamp()
    changes or the saved answer is older than three days. A stamp that can't be read means no cache."""
    import json
    import time
    now = time.time() if now is None else now
    stamp = None
    if cache:
        try:
            stamp = servicing_stamp()
        except OSError:
            stamp = None
    if stamp:
        try:
            with open(cache, encoding="utf-8") as fh:
                c = json.load(fh)
            if isinstance(c, dict) and c.get("stamp") == stamp and 0 <= now - float(c.get("t", 0)) < _UPDATES_MAX_AGE \
                    and isinstance(c.get("data"), dict):
                return c["data"]
        except (OSError, ValueError, TypeError):
            pass
    data = _updates()
    if stamp:
        try:
            os.makedirs(os.path.dirname(cache), exist_ok=True)
            tmp = cache + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump({"stamp": stamp, "t": now, "data": data}, fh)
            os.replace(tmp, cache)
        except OSError:
            pass
    return data


def updates_cache_path():
    """The file Privacy > Protection keeps the list in (privacy.py: DATA/updates-<user>.json), without importing
    privacy.py (~5 MB) for it."""
    from .. import paths as app_paths
    local = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
    tag = re.sub(r"[^\w.-]", "_", os.environ.get("USERNAME") or "user")[:40] or "user"
    base = app_paths.isolated_cache("privacy") or os.path.join(local, "StellarHub", "privacy")  # a test copy: its own
    return os.path.join(base, f"updates-{tag}.json")


def _low_io_priority():
    """This thread's disk and memory priority go down (very low I/O, low memory pages); its CPU priority stays.
    Not THREAD_MODE_BACKGROUND_BEGIN, which also drops the CPU priority to 4: on a busy PC a Python thread at that
    priority holds the interpreter lock while Windows leaves it waiting for its turn, and every other thread of the app
    (the page's calls, the live data) waits with it, 4.7 s measured (round 6, #41). The old call never applied anyway
    (ctypes passed the pseudo-handle as a 32-bit int: "invalid handle"); handles go as c_void_p here. True when both
    were set."""
    k32 = ctypes.windll.kernel32
    me = k32.GetCurrentThread()
    io = ctypes.c_ulong(0)                       # IoPriorityVeryLow
    ok = ctypes.windll.ntdll.NtSetInformationThread(ctypes.c_void_p(me), 22, ctypes.byref(io), 4) == 0  # ThreadIoPriority
    mem = ctypes.c_ulong(2)                      # MEMORY_PRIORITY_LOW (MEMORY_PRIORITY_INFORMATION)
    try:
        ok = bool(k32.SetThreadInformation(ctypes.c_void_p(me), 0, ctypes.byref(mem), 4)) and ok  # ThreadMemoryPriority
    except AttributeError:                       # (Windows 8 and later only)
        ok = False
    return ok


def warm_updates():
    """A minute after the start (api: ui_ready schedules it once per run, on its own thread, with low disk priority
    here), for a user who has checked Protection before (its file is there): the update list checked against
    the servicing stamp (~25 ms when nothing changed) and, only when Windows installed or removed an update since it
    was kept (or it is three days old), read again now (WMI, 1-5 s) instead of when Protection is opened. Nothing else
    of Protection runs; it never raises."""
    try:
        _low_io_priority()
    except Exception:  # noqa: BLE001
        pass
    try:
        path = updates_cache_path()
        if os.path.isfile(path):
            updates(cache=path)
            return True
    except Exception:  # noqa: BLE001
        pass
    return False


def qfe(cache=None):
    """The QFE script's answer: {"sec", "any", "tpm"}. With `cache` (a file path) the update list is kept between
    runs until Windows' servicing changes (updates())."""
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=1) as ex:  # the TPM (SetupAPI, ~20 ms) while the updates are read
        f_tpm = ex.submit(_tpm)
        u = updates(cache)
    return {"sec": u.get("sec"), "any": u.get("any"), "tpm": f_tpm.result()}
