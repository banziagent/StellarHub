"""The processor temperature from hardware monitors the user already runs.

Windows has no standard way to read the CPU's own temperature: StellarHub reads the ACPI thermal zones (telemetry.py),
which many desktop boards don't provide. Reading the CPU's sensors directly needs a kernel driver, which StellarHub
won't install (antivirus software flags them, and Microsoft blocks several as vulnerable). So when the thermal zones
give nothing, StellarHub takes the reading from a monitor that is already running, if there is one:

- HWiNFO, with "Shared Memory Support" on (Global\\HWiNFO_SENS_SM2)
- Core Temp (its shared memory, CoreTempMappingObject)
- LibreHardwareMonitor or OpenHardwareMonitor (their WMI namespaces)
- on AMD processors with Radeon graphics, AMD's own display driver library (engine/adl.py), which reports the
  processor's temperature for its integrated graphics
- last, when the user has installed PawnIO (a signed driver by namazso, through an explicit "Quick install" in the
  interface) and StellarHub runs as administrator: LibreHardwareMonitorLib reads the processor's own sensors
  (engine/lhm.py, loaded only then)

Everything here is read-only and quick; nothing is installed or started.
"""
import ctypes
import ctypes.wintypes as wt
import struct
import time

FILE_MAP_READ = 0x0004


def _kernel32():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenFileMappingW.restype = wt.HANDLE
    k.OpenFileMappingW.argtypes = [wt.DWORD, wt.BOOL, wt.LPCWSTR]
    k.MapViewOfFile.restype = ctypes.c_void_p
    k.MapViewOfFile.argtypes = [wt.HANDLE, wt.DWORD, wt.DWORD, wt.DWORD, ctypes.c_size_t]
    k.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
    k.CloseHandle.argtypes = [wt.HANDLE]
    return k


# macOS / Linux (4.0.0): there is no kernel32 (nor any of the monitors below): the module imports, and every reading
# says "nothing" (the platform layer's sensors read the temperatures there)
_k32 = _kernel32() if hasattr(ctypes, "WinDLL") else None

HWINFO_NAME = "Global\\HWiNFO_SENS_SM2"  # tests point these at their own fake blocks
CORETEMP_NAMES = ("CoreTempMappingObjectEx", "CoreTempMappingObject")
_ok = lambda c: c is not None and 15 < c < 125  # noqa: E731  (a plausible processor temperature)


def _read_shared(name, size):
    """The first `size` bytes of a named shared memory block, or None if nobody publishes it."""
    if _k32 is None:
        return None
    h = _k32.OpenFileMappingW(FILE_MAP_READ, False, name)
    if not h:
        return None
    try:
        p = _k32.MapViewOfFile(h, FILE_MAP_READ, 0, 0, 0)
        if not p:
            return None
        try:
            return ctypes.string_at(p, size)
        finally:
            _k32.UnmapViewOfFile(p)
    finally:
        _k32.CloseHandle(h)


def hwinfo():
    """HWiNFO's shared memory: the CPU package (or Tctl/Tdie on AMD) temperature."""
    head = _read_shared(HWINFO_NAME, 44)
    if not head or head[:4] not in (b"SiWH", b"HWiS"):
        return None
    off_r, size_r, num_r = struct.unpack_from("<III", head, 32)
    if not (0 < num_r < 10000 and 300 <= size_r < 4096 and 44 <= off_r < (1 << 22)):
        return None  # a header being rewritten (or not HWiNFO's): no read of gigabytes past the block
    data = _read_shared(HWINFO_NAME, off_r + size_r * num_r)
    if not data:
        return None
    best = None
    for i in range(num_r):
        o = off_r + i * size_r
        kind = struct.unpack_from("<I", data, o)[0]
        if kind != 1:  # 1 = temperature
            continue
        label = data[o + 12:o + 140].split(b"\0", 1)[0].decode("latin-1", "replace").lower()
        value = struct.unpack_from("<d", data, o + 284)[0]
        rank = 0 if "cpu package" in label or "tctl/tdie" in label else 1 if label.startswith("cpu (") or label == "cpu" else \
            2 if "core max" in label else None
        if rank is not None and _ok(value) and (best is None or rank < best[0]):
            best = (rank, value)
    return round(best[1]) if best else None


def coretemp():
    """Core Temp's shared memory: the hottest core."""
    for name in CORETEMP_NAMES:
        d = _read_shared(name, 2686)
        if not d:
            continue
        cores, cpus = struct.unpack_from("<II", d, 1536)
        n = cores * max(1, cpus)
        if not 0 < n <= 256:
            continue
        temps = struct.unpack_from(f"<{n}f", d, 1544)
        fahrenheit, delta = d[2684], d[2685]
        if delta:  # values are the distance to TjMax
            tj = struct.unpack_from("<128I", d, 1024)  # one TjMax per processor package
            temps = [tj[min(i // max(1, cores), 127)] - t for i, t in enumerate(temps)]
        if fahrenheit:
            temps = [(t - 32) * 5 / 9 for t in temps]
        temps = [t for t in temps if _ok(t)]
        if temps:
            return round(max(temps))
    return None


_wmi_off = {}  # namespace -> when it was found missing (WMI queries for a missing namespace are slow)


def wmi_monitor():
    """LibreHardwareMonitor / OpenHardwareMonitor publish their sensors in WMI while they run."""
    for ns, name in (("root\\LibreHardwareMonitor", "LibreHardwareMonitor"), ("root\\OpenHardwareMonitor", "OpenHardwareMonitor")):
        if time.monotonic() - _wmi_off.get(ns, -1e9) < 60:
            continue
        try:
            from ..dotnet import load
            load().AddReference("System.Management")
            from System.Management import ManagementObjectSearcher
            en = ManagementObjectSearcher(ns, "SELECT Name, Value, Parent FROM Sensor WHERE SensorType='Temperature'").Get().GetEnumerator()
            best = None
            while en.MoveNext():  # never list()/len() on a WMI collection through pythonnet
                o = en.Current
                parent, label = str(o["Parent"] or "").lower(), str(o["Name"] or "").lower()
                if "cpu" not in parent:
                    continue
                v = float(o["Value"])
                rank = 0 if "package" in label or "tctl" in label or "tdie" in label else 1 if "max" in label else 2
                if _ok(v) and (best is None or rank < best[0]):
                    best = (rank, v)
            if best:
                return round(best[1]), name
            _wmi_off[ns] = time.monotonic()
        except Exception:
            _wmi_off[ns] = time.monotonic()
    return None


_amd = {"adl": None, "names": None, "at": -1e9}


def _amd_dgpu_asleep():
    """True while a dedicated AMD card is powered down (D3), read through SetupAPI without waking it."""
    from .telemetry import _display_power_states, gpu_kind
    return any(s > 1 for n, s in _display_power_states().items()
               if gpu_kind(n) == "discrete" and ("amd" in (n or "").lower() or "radeon" in (n or "").lower()))


def amd_apu():
    """An AMD processor with Radeon graphics (an APU, or a Ryzen 7000/9000 desktop with its graphics in use and AMD's
    driver installed): AMD's own display library reports the processor's temperature (engine/adl.py, PMLog sensor
    TEMPERATURE_CPU). Only the integrated adapter is asked, never a dedicated card that may be asleep."""
    now = time.monotonic()
    if _amd["names"] is None or now - _amd["at"] > 300:
        from .telemetry import _adapters, gpu_kind
        _amd["names"] = [n for _k, n in _adapters() if gpu_kind(n) == "integrated" and ("amd" in n.lower() or "radeon" in n.lower())]
        _amd["at"] = now
    if not _amd["names"]:
        return None
    if _amd["adl"] is None:
        from .adl import Adl
        _amd["adl"] = Adl()
    if _amd["adl"].missing:
        return None
    if _amd["adl"].ctx is None and _amd_dgpu_asleep():
        return None  # opening ADL lists every AMD adapter: not while a dedicated Radeon sleeps (it is asked again later)
    t = _amd["adl"].cpu_temp(_amd["names"])
    return round(t) if _ok(t) else None


_last = {"at": -1e9, "val": (None, None)}


def peek(max_age=8.0):
    """The last reading, if recent (the slow telemetry loop refreshes it)."""
    return _last["val"] if time.monotonic() - _last["at"] < max_age else (None, None)


def cpu_temp(max_age=2.0):
    """(°C, source name) from a running hardware monitor, or (None, None). Cached for a couple of seconds."""
    if time.monotonic() - _last["at"] < max_age:
        return _last["val"]
    val = (None, None)
    for fn, name in ((hwinfo, "HWiNFO"), (coretemp, "Core Temp")):
        try:
            t = fn()
        except Exception:
            t = None
        if t is not None:
            val = (t, name)
            break
    else:
        try:
            r = wmi_monitor()
        except Exception:
            r = None
        if r:
            val = r
        else:
            try:
                t = amd_apu()
            except Exception:
                t = None
            if t is not None:
                val = (t, "AMD Software")
            else:
                t, fan = direct()
                if t is not None:
                    val = (t, "PawnIO")
    _last.update(at=time.monotonic(), val=val)
    return val


_fan = {"at": -1e9, "val": None}


def direct():
    """(°C, processor fan rpm) from the processor's own sensors through PawnIO (engine/lhm.py), or (None, None). The
    module is imported only here, once every cheaper source has said nothing; it never raises."""
    try:
        from . import lhm
        t, fan = lhm.read()
    except Exception as e:
        print("[lhm] read:", e)
        t, fan = None, None
    _fan.update(at=time.monotonic(), val=fan)
    return t, fan


def peek_fan(max_age=8.0):
    """The processor fan's rpm from the last direct reading, if recent (Windows itself never reports it)."""
    return _fan["val"] if time.monotonic() - _fan["at"] < max_age else None


def close():
    """Lets go of LibreHardwareMonitorLib's Computer, if it was ever loaded (the telemetry stops: quit)."""
    import sys
    lhm = sys.modules.get(__package__ + ".lhm")
    if lhm is not None:
        try:
            lhm.close()
        except Exception as e:
            print("[lhm] close:", e)
