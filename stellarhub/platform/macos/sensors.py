"""macOS: live readings psutil does not give (base.sensors), only what an ordinary user can read:

  - Graphics: `ioreg -a -r -d 1 -c IOAccelerator` (a plist): each GPU's PerformanceStatistics ("Device Utilization %",
    "vramUsedBytes" / "In use system memory"). Apple silicon's GPU is integrated (unified memory: no VRAM figures).
  - Battery: `ioreg -a -r -n AppleSmartBattery`: cycles, design and full capacity (mAh x voltage), the power now.
  - Wi-Fi: CoreWLAN's RSSI through pyobjc when it is there (the network's name needs Location permission since macOS
    14: it is not asked).
  - Not available without administrator rights (powermetrics / SMC): the CPU temperature, its power, its real clock
    and the fans. Those keys are left out, and the interface shows "—", as on a Windows PC without sensors.

ioreg starts a process (~20-40 ms), so the graphics are read at most every 2 s and the battery every 10 s; read()
returns the last values in between. Owner: WP-B."""
import plistlib
import shutil
import subprocess
import threading
import time

NATIVE = False
GPU_EVERY, BATTERY_EVERY, WIFI_EVERY = 2.0, 10.0, 10.0
_cache = {}
_lock = threading.Lock()


def _ioreg(args):
    """The plist ioreg prints (a list of dicts), or []."""
    if not shutil.which("ioreg"):
        return []
    try:
        r = subprocess.run(["ioreg", "-a", *args], capture_output=True, timeout=5, stdin=subprocess.DEVNULL)
        if r.returncode != 0 or not r.stdout.strip():
            return []
        data = plistlib.loads(r.stdout)
    except (OSError, subprocess.SubprocessError, ValueError, plistlib.InvalidFileException):
        return []
    return data if isinstance(data, list) else [data]


def parse_accelerators(items):
    """{gpu, igpu, vram, vramTotal, gpuState, gpus} from IOAccelerator entries (ioreg's plist, parsed)."""
    cards = []
    for it in items or []:
        if not isinstance(it, dict):
            continue
        ps = it.get("PerformanceStatistics") or {}
        util = ps.get("Device Utilization %")
        if util is None:
            util = ps.get("GPU Activity(%)")
        cls = str(it.get("IOClass") or "")
        integrated = cls.startswith(("AGX", "IntelAccelerator", "IGAccel", "AppleIntel")) or "Intel" in cls
        used = ps.get("vramUsedBytes")
        total = it.get("VRAM,totalMB")
        cards.append({"util": float(util) if isinstance(util, (int, float)) else None, "integrated": integrated,
                      "vram": round(used / 1024 ** 3, 2) if isinstance(used, int) and not integrated else None,
                      "vramTotal": round(total / 1024) if isinstance(total, int) and total and not integrated else None,
                      "name": str(it.get("model") or cls)})
    out = {}
    dgpus = [c for c in cards if not c["integrated"]]
    igpu = next((c for c in cards if c["integrated"]), None)
    if igpu is not None:
        out["igpu"] = igpu["util"]
    if dgpus:
        m = dgpus[0]
        out.update(gpu=m["util"], vram=m["vram"], vramTotal=m["vramTotal"], gpuState="active")
        if len(dgpus) > 1:
            out["gpus"] = [{"name": c["name"], "gpu": c["util"], "vram": c["vram"], "vramTotal": c["vramTotal"],
                            "temp": None, "power": None, "clock": None, "fan": None, "state": "active"} for c in dgpus]
    elif igpu is not None:
        out.update(gpu=igpu["util"], gpuState="integrated")
    return {k: v for k, v in out.items() if v is not None}


def parse_battery(items):
    """{batteryPower, batteryHealth, batteryCycles, batteryDesignWh, batteryFullWh} from AppleSmartBattery."""
    b = next((x for x in items or [] if isinstance(x, dict)), None)
    if not b:
        return {}
    volt = b.get("Voltage") or b.get("AppleRawBatteryVoltage")      # mV
    design = b.get("DesignCapacity")                               # mAh
    full = b.get("AppleRawMaxCapacity") or b.get("NominalChargeCapacity")
    if not isinstance(full, int) or full <= 100:                   # MaxCapacity is a % on Apple silicon
        full = b.get("MaxCapacity") if isinstance(b.get("MaxCapacity"), int) and b.get("MaxCapacity", 0) > 100 else None
    amps = b.get("InstantAmperage", b.get("Amperage"))             # mA, negative while discharging
    if isinstance(amps, int) and amps >= 1 << 63:
        amps -= 1 << 64                                            # ioreg writes it as an unsigned 64-bit number
    out = {}
    if isinstance(volt, int) and volt > 0:
        if isinstance(amps, int):
            out["batteryPower"] = round(amps * volt / 1e6, 1)
        if isinstance(design, int) and design > 0 and isinstance(full, int) and full > 0:
            out["batteryHealth"] = round(min(100, full / design * 100))
            out["batteryDesignWh"] = round(design * volt / 1e6, 1)
            out["batteryFullWh"] = round(full * volt / 1e6, 1)
    if isinstance(b.get("CycleCount"), int) and b["CycleCount"] > 0:
        out["batteryCycles"] = b["CycleCount"]
    return out


def rssi_to_percent(rssi):
    """dBm -> 0-100 (-50 dBm or better = 100, -100 dBm = 0), the scale Windows' signal quality uses."""
    if not isinstance(rssi, (int, float)) or rssi >= 0:
        return None
    return max(0, min(100, round(2 * (rssi + 100))))


def _wifi():
    try:
        from CoreWLAN import CWWiFiClient  # pyobjc-framework-CoreWLAN, when installed
        itf = CWWiFiClient.sharedWiFiClient().interface()
        return rssi_to_percent(itf.rssiValue()) if itf is not None and itf.powerOn() else None
    except Exception:  # noqa: BLE001
        return None


def _every(key, secs, fn):
    now = time.monotonic()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < secs:
            return hit[1]
    try:
        v = fn()
    except Exception:  # noqa: BLE001
        v = {}
    with _lock:
        _cache[key] = (now, v)
    return v


def gpu_wanted(on):
    """base.sensors.gpu_wanted: ioreg never wakes a GPU, so nothing to let go of."""


def disk_temps(ids=None):
    """base.sensors.disk_temps: a drive's temperature needs SMART tools and administrator rights on macOS."""
    return {}


def read():
    """base.sensors.read."""
    out = {}
    out.update(_every("gpu", GPU_EVERY, lambda: parse_accelerators(_ioreg(["-r", "-d", "1", "-c", "IOAccelerator"]))))
    out.update(_every("bat", BATTERY_EVERY, lambda: parse_battery(_ioreg(["-r", "-n", "AppleSmartBattery"]))))
    sig = _every("wifi", WIFI_EVERY, lambda: {"wifiSignal": _wifi()})
    if sig.get("wifiSignal") is not None:
        out["wifiSignal"] = sig["wifiSignal"]
    return out
