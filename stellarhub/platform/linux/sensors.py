"""Linux: live readings psutil does not give (base.sensors), from files an ordinary user may read:

  - CPU: the real average clock (psutil, from /proc/cpuinfo / cpufreq), the package temperature from hwmon (coretemp's
    "Package id 0", k10temp / zenpower's Tdie or Tctl, an ARM SoC's cpu_thermal; acpitz as the last resort), a CPU fan
    from hwmon, and the package power from RAPL (/sys/class/powercap: root-only on kernels since 5.10, so usually None).
  - Graphics (plan D5): AMD through amdgpu's sysfs (gpu_busy_percent, mem_info_vram_used/total, its hwmon: edge /
    junction temperature, power, sclk, pwm fan); Intel through i915 / xe's current clock (no usage without root);
    NVIDIA through NVML (libnvidia-ml.so.1, the same calls telemetry.py makes on Windows) only while the card is awake
    (runtime PM "active": a suspended card is never woken, as on Windows), else nouveau's hwmon.
  - Battery: /sys/class/power_supply/BAT*/ (power, design and full capacity, cycles).
  - Wi-Fi signal: /proc/net/wireless (link quality out of 70).

SYS and PROC are the roots read, so the tests point them at tests/fixtures/platform/linux/. Every reading is cheap
(small sysfs files): read() runs once per telemetry sample. Owner: WP-B."""
import os
import re
import threading
import time

NATIVE = False
SYS, PROC = "/sys", "/proc"
GB = 1024 ** 3


def _read(*parts):
    try:
        with open(os.path.join(*parts), encoding="ascii", errors="replace") as fh:
            return fh.read().strip()
    except OSError:
        return None


def _num(*parts):
    v = _read(*parts)
    try:
        return int(v) if v is not None else None
    except ValueError:
        try:
            return float(v)
        except ValueError:
            return None


def _ls(*parts):
    try:
        return sorted(os.listdir(os.path.join(*parts)))
    except OSError:
        return []


# ---------------------------------------------------------------------------------------------- hwmon
def hwmons(root=None):
    """[(chip name, folder, device folder or None)] of /sys/class/hwmon."""
    root = root or os.path.join(SYS, "class", "hwmon")
    out = []
    for h in _ls(root):
        folder = os.path.join(root, h)
        dev = os.path.join(folder, "device")
        out.append(((_read(folder, "name") or "").lower(), folder, os.path.realpath(dev) if os.path.exists(dev) else None))
    return out


def _temps(folder):
    """{label (lower case) or "tempN": °C} of one hwmon chip."""
    out = {}
    for f in _ls(folder):
        m = re.match(r"^temp(\d+)_input$", f)
        if not m:
            continue
        v = _num(folder, f)
        if v is None:
            continue
        label = (_read(folder, f"temp{m.group(1)}_label") or f"temp{m.group(1)}").lower()
        out[label] = v / 1000
    return out


CPU_CHIPS = ("coretemp", "k10temp", "zenpower", "cpu_thermal", "soc_thermal", "cpu-thermal", "apple_soc")


def cpu_temp(chips):
    """(°C, source) of the processor from hwmon chips [(name, folder, dev)], or (None, None)."""
    for want in CPU_CHIPS:
        for name, folder, _dev in chips:
            if name != want:
                continue
            t = _temps(folder)
            for key in ("package id 0", "tdie", "tctl", "temp1"):
                if key in t and 0 < t[key] < 125:
                    return round(t[key], 1), "hwmon"
            vals = [v for v in t.values() if 0 < v < 125]
            if vals:
                return round(max(vals), 1), "hwmon"
    for name, folder, _dev in chips:
        if name == "acpitz":
            vals = [v for v in _temps(folder).values() if 35 < v < 110]   # 27.8 °C placeholders are no reading
            if vals:
                return round(max(vals), 1), "acpi"
    return None, None


GPU_CHIPS = ("amdgpu", "nouveau", "radeon", "i915", "xe", "nvidia")


def cpu_fan(chips):
    """rpm of the processor fan (a fan labelled CPU, else the first spinning fan of a non-graphics chip), or None."""
    first = None
    for name, folder, _dev in chips:
        if name in GPU_CHIPS:
            continue
        for f in _ls(folder):
            m = re.match(r"^fan(\d+)_input$", f)
            if not m:
                continue
            v = _num(folder, f)
            if not v or v <= 0:
                continue
            label = (_read(folder, f"fan{m.group(1)}_label") or "").lower()
            if "cpu" in label or "processor" in label:
                return int(v)
            if first is None:
                first = int(v)
    return first


# ---------------------------------------------------------------------------------------------- RAPL
_rapl = {"e": None, "t": None, "max": None}
_rapl_lock = threading.Lock()


def cpu_power(root=None):
    """W of the processor package from RAPL's energy counter (the change since the last call); None when the counter
    can't be read (root-only on most kernels) or on the first call."""
    root = root or os.path.join(SYS, "class", "powercap", "intel-rapl:0")
    e = _num(root, "energy_uj")
    if e is None:
        return None
    now = time.monotonic()
    with _rapl_lock:
        pe, pt = _rapl["e"], _rapl["t"]
        _rapl["e"], _rapl["t"] = e, now
        if _rapl["max"] is None:
            _rapl["max"] = _num(root, "max_energy_range_uj") or 0
        if pe is None or now - pt < 0.05:
            return None
        d = e - pe
        if d < 0:                                    # the counter wrapped
            d += _rapl["max"] or 0
    w = d / 1e6 / (now - pt)
    return round(w, 1) if 0.1 < w < 1000 else None


# ---------------------------------------------------------------------------------------------- graphics
_nvml = []
_nvml_lock = threading.Lock()


def _nv():
    """telemetry._Nvml loading libnvidia-ml.so.1 instead of nvml.dll (the same calls); None without the driver."""
    with _nvml_lock:
        if not _nvml:
            try:
                import ctypes
                from ...engine.telemetry import _Nvml

                class _LinuxNvml(_Nvml):
                    def _load(self):
                        return ctypes.CDLL("libnvidia-ml.so.1")
                _nvml.append(_LinuxNvml())
            except Exception:  # noqa: BLE001
                _nvml.append(None)
        return _nvml[0]


def cards(root=None):
    """[{slot, vendor, dev (device folder), kind ("discrete" | "integrated"), driver}] of /sys/class/drm/card<N>."""
    root = root or os.path.join(SYS, "class", "drm")
    out, seen = [], set()
    for c in _ls(root):
        if not re.match(r"^card\d+$", c):
            continue
        dev = os.path.realpath(os.path.join(root, c, "device"))
        if dev in seen:
            continue
        seen.add(dev)
        ven = (_read(dev, "vendor") or "").lower().replace("0x", "")
        if not ven:
            continue
        drv = os.path.basename(os.path.realpath(os.path.join(dev, "driver"))) if os.path.exists(os.path.join(dev, "driver")) else ""
        vram = _num(dev, "mem_info_vram_total") or 0
        if ven == "10de":
            kind = "discrete"
        elif ven in ("1002", "1022"):
            kind = "discrete" if vram > 2 * GB else "integrated"
        elif ven == "8086":
            kind = "discrete" if vram > 2 * GB else "integrated"     # Arc cards report their memory through xe
        else:
            kind = "integrated"
        out.append({"slot": os.path.basename(dev), "vendor": ven, "dev": dev, "kind": kind, "driver": drv})
    return out


def _hwmon_of(dev):
    for h in _ls(dev, "hwmon"):
        return os.path.join(dev, "hwmon", h)
    return None


def _asleep(dev):
    st = _read(dev, "power", "runtime_status")
    return st in ("suspended", "suspending")


def amd_card(dev):
    """{gpu, vram, vramTotal, temp, power, clock (GHz), fan (%)} of an amdgpu card, each None when missing."""
    hw = _hwmon_of(dev)
    t = _temps(hw) if hw else {}
    temp = t.get("edge") or t.get("temp1")
    hot = t.get("junction")
    power = (_num(hw, "power1_average") or _num(hw, "power1_input")) if hw else None
    clock = _num(hw, "freq1_input") if hw else None
    pwm = _num(hw, "pwm1") if hw else None
    used, total = _num(dev, "mem_info_vram_used"), _num(dev, "mem_info_vram_total")
    busy = _num(dev, "gpu_busy_percent")
    return {"gpu": float(busy) if busy is not None else None, "vram": round(used / GB, 2) if used is not None else None,
            "vramTotal": round(total / GB) if total else None, "temp": round(temp) if temp else None,
            "hotspot": round(hot) if hot else None, "power": round(power / 1e6) if power else None,
            "clock": round(clock / 1e9, 2) if clock else None,
            "fan": round(pwm / 255 * 100) if pwm is not None else None}


def intel_card(dev, card_folder=None):
    """{clock (GHz)} of an Intel card (i915 / xe): no usage without root."""
    for base in [card_folder] if card_folder else []:
        mhz = _num(base, "gt_act_freq_mhz") or _num(base, "gt_cur_freq_mhz")
        if mhz:
            return {"clock": round(mhz / 1000, 2)}
    return {}


def nvidia_card(dev):
    """NVML's readings while the card is awake; nouveau's hwmon temperature otherwise. "asleep" when suspended."""
    if _asleep(dev):
        return {"state": "asleep"}
    if os.path.basename(os.path.realpath(os.path.join(dev, "driver"))) == "nvidia":
        nv = _nv()
        if nv is not None:
            parts = os.path.basename(dev).split(":")      # 0000:01:00.0 -> bus 1, device 0
            loc = None
            try:
                loc = (int(parts[1], 16), int(parts[2].split(".")[0], 16), int(parts[2].split(".")[1], 16))
            except (IndexError, ValueError):
                pass
            try:
                r = nv.read(loc)
            except Exception:  # noqa: BLE001
                r = None
            if r:
                return {"gpu": r.get("gpu"), "vram": r.get("vramUsed"), "vramTotal": r.get("vramTotal"),
                        "temp": r.get("temp"), "power": r.get("power"), "clock": r.get("clock"), "fan": r.get("fan"),
                        "memClock": r.get("memClock")}
    hw = _hwmon_of(dev)
    t = _temps(hw) if hw else {}
    temp = t.get("temp1")
    return {"temp": round(temp) if temp else None}


def gpu_read(root=None):
    """The graphics part of read(): the main dedicated card's values, the integrated one's usage, every dedicated card
    when there are several."""
    root = root or os.path.join(SYS, "class", "drm")
    out = {}
    cs = cards(root)
    per = []
    igpu = None
    for c in cs:
        folder = next((os.path.join(root, n) for n in _ls(root)
                       if re.match(r"^card\d+$", n) and os.path.realpath(os.path.join(root, n, "device")) == c["dev"]), None)
        if c["vendor"] in ("1002", "1022"):
            v = amd_card(c["dev"])
        elif c["vendor"] == "8086":
            v = intel_card(c["dev"], folder)
        elif c["vendor"] == "10de":
            v = nvidia_card(c["dev"])
        else:
            v = {}
        if c["kind"] == "integrated":
            if igpu is None:
                igpu = v
            continue
        v.setdefault("state", "active")
        per.append(dict(v, name=c["slot"]))
    rank = {"10de": 0, "1002": 1, "1022": 1, "8086": 2}
    order = {c["slot"]: rank.get(c["vendor"], 3) for c in cs}
    per.sort(key=lambda v: (order.get(v["name"], 3), -(v.get("vramTotal") or 0)))
    if igpu is not None:
        out["igpu"] = igpu.get("gpu")
    if not per:
        if igpu is not None:
            out.update(gpu=igpu.get("gpu"), gpuState="integrated", gpuTemp=igpu.get("temp"), gpuPower=igpu.get("power"),
                       gpuClock=igpu.get("clock"))
        return {k: v for k, v in out.items() if v is not None}
    m = per[0]
    out.update(gpu=m.get("gpu"), gpuTemp=m.get("temp"), gpuPower=m.get("power"), gpuClock=m.get("clock"),
               vram=m.get("vram"), vramTotal=m.get("vramTotal"), fanGpu=m.get("fan"), gpuState=m.get("state"),
               gpuHotspot=m.get("hotspot"), gpuMemClock=m.get("memClock"))
    if len(per) > 1:
        out["gpus"] = [{k: v.get(k) for k in ("name", "gpu", "vram", "vramTotal", "temp", "power", "clock", "fan", "state")}
                       for v in per]
    return {k: v for k, v in out.items() if v is not None}


# ---------------------------------------------------------------------------------------------- battery, Wi-Fi
def battery(root=None):
    """{batteryPower (W, negative while discharging), batteryHealth, batteryCycles, batteryDesignWh, batteryFullWh}
    of the first BAT* of /sys/class/power_supply."""
    root = root or os.path.join(SYS, "class", "power_supply")
    for b in _ls(root):
        f = os.path.join(root, b)
        if (_read(f, "type") or "").lower() != "battery" or (_read(f, "scope") or "").lower() == "device":
            continue
        volt = _num(f, "voltage_now")
        vmin = _num(f, "voltage_min_design") or volt
        design = _num(f, "energy_full_design")
        full = _num(f, "energy_full")
        if design is None and _num(f, "charge_full_design") and vmin:
            design = _num(f, "charge_full_design") * vmin / 1e6
            full = (_num(f, "charge_full") or 0) * vmin / 1e6 or None
        power = _num(f, "power_now")
        if power is None and _num(f, "current_now") is not None and volt:
            power = abs(_num(f, "current_now")) * volt / 1e6
        status = (_read(f, "status") or "").lower()
        out = {}
        if power is not None:
            w = round(power / 1e6, 1)
            out["batteryPower"] = -w if status == "discharging" else w
        if design and full:
            out["batteryHealth"] = round(min(100, full / design * 100))
            out["batteryDesignWh"], out["batteryFullWh"] = round(design / 1e6, 1), round(full / 1e6, 1)
        cycles = _num(f, "cycle_count")
        if cycles:
            out["batteryCycles"] = cycles
        return out
    return {}


def wifi_signal(text):
    """0-100 from /proc/net/wireless's text (link quality, out of 70), or None."""
    for line in (text or "").splitlines()[2:]:
        parts = line.split()
        if len(parts) >= 4 and parts[0].endswith(":"):
            try:
                q = float(parts[2].rstrip("."))
            except ValueError:
                continue
            return max(0, min(100, round(q / 70 * 100)))
    return None


# ---------------------------------------------------------------------------------------------- the interface
def read():
    """base.sensors.read."""
    out = {}
    try:
        import psutil
        f = psutil.cpu_freq()
        if f and f.current:
            out["cpuFreq"] = round(f.current / 1000, 2)
    except Exception:  # noqa: BLE001
        pass
    for what, fn in (("cpu", _cpu_part), ("gpu", gpu_read), ("battery", battery),
                     ("wifi", lambda: {"wifiSignal": wifi_signal(_read(PROC, "net", "wireless"))})):
        try:
            out.update({k: v for k, v in fn().items() if v is not None})
        except Exception:  # noqa: BLE001  one reading that fails costs only its own values
            pass
    return out


def _cpu_part():
    chips = hwmons()
    t, src = cpu_temp(chips)
    return {"cpuTemp": t, "cpuTempSrc": src, "fanCpu": cpu_fan(chips), "cpuPower": cpu_power()}
