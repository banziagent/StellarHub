"""Linux: live readings psutil does not give (base.sensors), from files an ordinary user may read:

  - CPU: the real average clock (psutil, from /proc/cpuinfo / cpufreq), the package temperature from hwmon (coretemp's
    "Package id 0", k10temp / zenpower's Tdie or Tctl, an ARM SoC's cpu_thermal; acpitz as the last resort), a CPU fan
    from hwmon, and the package power from RAPL (/sys/class/powercap: root-only on kernels since 5.10, so usually
    None), else from a CPU chip's hwmon power (zenpower's SVI2 core + SoC).
  - Graphics (plan D5): AMD through amdgpu's sysfs (gpu_busy_percent, mem_info_vram_used/total, its hwmon: edge /
    junction temperature, power, sclk, pwm fan); Intel through i915 / xe's current clock (no usage without root);
    NVIDIA through NVML (libnvidia-ml.so.1, the same calls telemetry.py makes on Windows), else `nvidia-smi`, only
    while the card is awake (runtime PM "active": a suspended card is never woken, as on Windows), else nouveau's
    hwmon.
  - Disks: the NVMe drives' own temperature (hwmon "nvme": Composite, and its warning threshold) and SATA drives' when
    the drivetemp module is loaded, for Live Monitor > Disks (disk_temps()).
  - Battery: /sys/class/power_supply/BAT*/ (power, design and full capacity, cycles).
  - Wi-Fi signal: /proc/net/wireless (link quality out of 70).

Cheap: which file holds which reading is found once (discover(), again every DISCOVER_EVERY seconds, since drivers
load and hwmon numbers change), and each sample then only reads those few small files. A dedicated card the kernel
may power down (runtime PM "auto", a laptop's second GPU) is left alone while it sleeps, and while it is idle it is
read only every IDLE_EVERY seconds: every read of amdgpu's files, and an open NVML session, keeps it awake.

SYS and PROC are the roots read, so the tests point them at a fake tree (tests/fixtures/platform/linux/hwmon_*.json).
Owner: WP-B; discovery cache, disks, nvidia-smi and the idle rule: 4.0.0 (v4-sensors)."""
import os
import re
import shutil
import subprocess
import threading
import time

NATIVE = False
SYS, PROC = "/sys", "/proc"
GB = 1024 ** 3
DISCOVER_EVERY = 60.0     # s between two looks for the sensor files
IDLE_EVERY = 10.0         # s between two reads of an idle dedicated card the kernel may power down (it sleeps after ~5 s)
BUSY = 10                 # % of use above which such a card counts as in use (read every sample)
SMI_EVERY = 2.0           # s between two nvidia-smi runs (~100 ms each), only when NVML cannot be loaded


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


# ---------------------------------------------------------------------------------------------- discovery cache
_memo = {}
_memo_lock = threading.Lock()


def _cached(key, fn):
    """fn()'s result, computed again only every DISCOVER_EVERY seconds (per key)."""
    now = time.monotonic()
    with _memo_lock:
        hit = _memo.get(key)
        if hit is not None and now - hit[0] < DISCOVER_EVERY:
            return hit[1]
    v = fn()
    with _memo_lock:
        _memo[key] = (now, v)
    return v


def forget():
    """Look for the sensor files again at the next reading (and forget the cards' last values)."""
    with _memo_lock:
        _memo.clear()
    with _card_lock:
        _card_last.clear()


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


def temp_files(folder):
    """{label (lower case) or "tempN": temp*_input path} of one hwmon chip."""
    out = {}
    for f in _ls(folder):
        m = re.match(r"^temp(\d+)_input$", f)
        if m:
            label = (_read(folder, f"temp{m.group(1)}_label") or f"temp{m.group(1)}").lower()
            out.setdefault(label, os.path.join(folder, f))
    return out


def _celsius(path):
    v = _num(path)
    return v / 1000 if v is not None else None


def _temps(folder, files=None):
    """{label (lower case) or "tempN": °C} of one hwmon chip (its temp_files() when already known)."""
    out = {}
    for label, path in (files if files is not None else temp_files(folder)).items():
        v = _celsius(path)
        if v is not None:
            out[label] = v
    return out


CPU_CHIPS = ("coretemp", "k10temp", "zenpower", "cpu_thermal", "soc_thermal", "cpu-thermal", "apple_soc")
GPU_CHIPS = ("amdgpu", "nouveau", "radeon", "i915", "xe", "nvidia")
DISK_CHIPS = ("nvme", "drivetemp")
CPU_LABELS = ("package id 0", "tdie", "tctl", "temp1")


def cpu_sensor(chips):
    """Where the processor's temperature is: {"files": [paths], "lo", "hi", "src"} (the hottest valid one of the files
    is the reading), or None. A file that reads nothing sensible now is passed over."""
    def ok(path, lo, hi):
        v = _celsius(path)
        return v is not None and lo < v < hi
    for want in CPU_CHIPS:
        for name, folder, _dev in chips:
            if name != want:
                continue
            files = temp_files(folder)
            for key in CPU_LABELS:
                if key in files and ok(files[key], 0, 125):
                    return {"files": [files[key]], "lo": 0, "hi": 125, "src": "hwmon"}
            good = [p for p in files.values() if ok(p, 0, 125)]
            if good:
                return {"files": good, "lo": 0, "hi": 125, "src": "hwmon"}
    for name, folder, _dev in chips:
        if name == "acpitz":                          # 27.8 °C placeholders are no reading
            good = [p for p in temp_files(folder).values() if ok(p, 35, 110)]
            if good:
                return {"files": good, "lo": 35, "hi": 110, "src": "acpi"}
    return None


def read_sensor(s):
    """(°C, source) of a cpu_sensor(), or (None, None)."""
    if not s:
        return None, None
    vals = [v for v in (_celsius(p) for p in s["files"]) if v is not None and s["lo"] < v < s["hi"]]
    return (round(max(vals), 1), s["src"]) if vals else (None, None)


def cpu_temp(chips):
    """(°C, source) of the processor from hwmon chips [(name, folder, dev)], or (None, None)."""
    return read_sensor(cpu_sensor(chips))


def fan_files(chips):
    """[(fan*_input path, labelled CPU)] of the chips that are not a graphics card or a disk."""
    out = []
    for name, folder, _dev in chips:
        if name in GPU_CHIPS or name in DISK_CHIPS:
            continue
        for f in _ls(folder):
            m = re.match(r"^fan(\d+)_input$", f)
            if m:
                label = (_read(folder, f"fan{m.group(1)}_label") or "").lower()
                out.append((os.path.join(folder, f), "cpu" in label or "processor" in label))
    return out


def read_fan(files):
    """rpm of the processor fan (a spinning fan labelled CPU, else the first spinning one), or None."""
    first = None
    for path, is_cpu in files:
        v = _num(path)
        if not v or v <= 0:
            continue
        if is_cpu:
            return int(v)
        if first is None:
            first = int(v)
    return first


def cpu_fan(chips):
    """rpm of the processor fan (a fan labelled CPU, else the first spinning fan of a non-graphics chip), or None."""
    return read_fan(fan_files(chips))


def power_files(chips):
    """[power*_average / power*_input path] of the processor's hwmon chip (zenpower: SVI2 core + SoC), µW each."""
    for want in CPU_CHIPS:
        for name, folder, _dev in chips:
            if name != want:
                continue
            got = {}
            for f in _ls(folder):
                m = re.match(r"^power(\d+)_(average|input)$", f)
                if m:
                    got.setdefault(m.group(1), os.path.join(folder, f))   # average before input (sorted)
            if got:
                return [got[k] for k in sorted(got)]
    return []


def read_power(files):
    """W: the sum of power_files(), or None."""
    vals = [v for v in (_num(p) for p in files) if v is not None and v >= 0]
    if not vals:
        return None
    w = sum(vals) / 1e6
    return round(w, 1) if 0.1 < w < 1000 else None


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
_gpu_on = [True]          # gpu_wanted(): may NVML / nvidia-smi be asked at all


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


def _nv_close():
    with _nvml_lock:
        nv = _nvml[0] if _nvml else None
    if nv is not None:
        try:
            nv.shutdown()
        except Exception:  # noqa: BLE001
            pass


def gpu_wanted(on):
    """base.sensors.gpu_wanted: False lets go of NVML (an open session keeps an NVIDIA card awake) and leaves the
    cards the kernel may power down alone until True again."""
    _gpu_on[0] = bool(on)
    if not on:
        _nv_close()


# a virtual machine's display adapter has no sensors: Hyper-V, QEMU's VGA, VMware, virtio-gpu, VirtualBox, QXL
VIRTUAL_VENDORS = ("1414", "1234", "15ad", "1af4", "80ee", "1b36")


def cards(root=None):
    """[{slot, vendor, dev (device folder), kind ("discrete" | "integrated"), driver, folder (card<N>), pm}] of
    /sys/class/drm/card<N>; pm: the kernel powers the card down when idle (runtime PM "auto")."""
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
        if not ven or ven in VIRTUAL_VENDORS:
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
        out.append({"slot": os.path.basename(dev), "vendor": ven, "dev": dev, "kind": kind, "driver": drv,
                    "folder": os.path.join(root, c), "pm": _read(dev, "power", "control") == "auto"})
    return out


def _hwmon_of(dev):
    for h in _ls(dev, "hwmon"):
        return os.path.join(dev, "hwmon", h)
    return None


def _asleep(dev):
    st = _read(dev, "power", "runtime_status")
    return st in ("suspended", "suspending")


def amd_card(dev, hw=None, files=None):
    """{gpu, vram, vramTotal, temp, hotspot, power, clock (GHz), fan (%)} of an amdgpu card, each None when missing
    (hw / files: its hwmon folder and temp_files(), when already known)."""
    hw = hw or _hwmon_of(dev)
    t = _temps(hw, files) if hw else {}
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


def _loc(dev):
    """(bus, device, function) of a PCI folder name "0000:01:00.0", or None."""
    parts = os.path.basename(dev).split(":")
    try:
        return int(parts[1], 16), int(parts[2].split(".")[0], 16), int(parts[2].split(".")[1], 16)
    except (IndexError, ValueError):
        return None


def _smi_num(v):
    v = (v or "").strip()
    try:
        return float(v)
    except ValueError:
        return None                                   # "[N/A]", "[Not Supported]"


def parse_smi(text):
    """{(bus, device, function): readings} from `nvidia-smi --query-gpu=` SMI_FIELDS (csv, noheader, nounits)."""
    out = {}
    for line in (text or "").splitlines():
        p = [x.strip() for x in line.split(",")]
        if len(p) < 9:
            continue
        m = re.match(r"^[0-9a-fA-F]+:([0-9a-fA-F]+):([0-9a-fA-F]+)\.([0-7])$", p[0])
        if not m:
            continue
        util, used, total, temp, power, clock, mclock, fan = (_smi_num(x) for x in p[1:9])
        out[(int(m.group(1), 16), int(m.group(2), 16), int(m.group(3), 16))] = {
            "gpu": util, "vramUsed": round(used / 1024, 2) if used is not None else None,
            "vramTotal": round(total / 1024) if total else None, "temp": round(temp) if temp is not None else None,
            "power": round(power) if power is not None else None,
            "clock": round(clock / 1000, 2) if clock else None, "memClock": round(mclock / 1000, 2) if mclock else None,
            "fan": round(fan) if fan is not None else None}
    return out


SMI_FIELDS = "pci.bus_id,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw,clocks.gr,clocks.mem,fan.speed"
_smi = {"at": None, "v": {}}
_smi_lock = threading.Lock()


def _smi_read(loc):
    """nvidia-smi's readings of the card at `loc` (run at most every SMI_EVERY s), or None."""
    with _smi_lock:
        now = time.monotonic()
        if _smi["at"] is None or now - _smi["at"] >= SMI_EVERY:
            _smi["at"] = now
            exe = shutil.which("nvidia-smi")
            text = ""
            if exe:
                try:
                    r = subprocess.run([exe, f"--query-gpu={SMI_FIELDS}", "--format=csv,noheader,nounits"],
                                       capture_output=True, text=True, timeout=5, stdin=subprocess.DEVNULL)
                    text = r.stdout if r.returncode == 0 else ""
                except (OSError, subprocess.SubprocessError):
                    text = ""
            _smi["v"] = parse_smi(text)
        v = _smi["v"]
    if loc in v:
        return v[loc]
    return next(iter(v.values())) if len(v) == 1 else None


def nvidia_card(dev, hw=None, files=None):
    """NVML's readings (else nvidia-smi's) while the card is awake and GPU data is wanted; nouveau's hwmon
    temperature otherwise. "asleep" when suspended."""
    if _asleep(dev):
        return {"state": "asleep"}
    if os.path.basename(os.path.realpath(os.path.join(dev, "driver"))) == "nvidia":
        if not _gpu_on[0]:
            return {"state": "idle"}
        r, nv = None, _nv()
        if nv is not None:
            try:
                r = nv.read(_loc(dev))
            except Exception:  # noqa: BLE001
                r = None
        if r is None and (nv is None or nv.missing):
            r = _smi_read(_loc(dev))
        if r:
            return {"gpu": r.get("gpu"), "vram": r.get("vramUsed"), "vramTotal": r.get("vramTotal"),
                    "temp": r.get("temp"), "power": r.get("power"), "clock": r.get("clock"), "fan": r.get("fan"),
                    "memClock": r.get("memClock")}
    hw = hw or _hwmon_of(dev)
    t = _temps(hw, files) if hw else {}
    temp = t.get("temp1")
    return {"temp": round(temp) if temp else None}


def card_plan(root=None):
    """cards() with each card's hwmon folder and temp_files(), found once per DISCOVER_EVERY."""
    def find():
        out = []
        for c in cards(root):
            hw = _hwmon_of(c["dev"])
            out.append(dict(c, hwmon=hw, temps=temp_files(hw) if hw else {}))
        return out
    return _cached(("cards", root or SYS), find)


_card_last = {}           # slot -> (monotonic time of the last read, its values)
_card_lock = threading.Lock()


def _read_card(c):
    if c["vendor"] in ("1002", "1022"):
        return amd_card(c["dev"], c.get("hwmon"), c.get("temps"))
    if c["vendor"] == "8086":
        return intel_card(c["dev"], c.get("folder"))
    if c["vendor"] == "10de":
        return nvidia_card(c["dev"], c.get("hwmon"), c.get("temps"))
    return {}


def _card_values(c):
    """One card's readings. A dedicated card the kernel may power down (pm) is never read while it sleeps, nor while
    nobody wants GPU data; while it is idle (under BUSY %), only every IDLE_EVERY s and without keeping the NVML
    session open, so it can fall asleep."""
    if c["kind"] != "discrete" or not c.get("pm"):
        return _read_card(c)
    if _asleep(c["dev"]):
        return {"state": "asleep"}
    if not _gpu_on[0]:
        return {"state": "idle"}
    now = time.monotonic()
    with _card_lock:
        last = _card_last.get(c["slot"])
    if last is not None and now - last[0] < IDLE_EVERY and (last[1].get("gpu") or 0) < BUSY:
        return dict(last[1])
    v = _read_card(c)
    if c["vendor"] == "10de" and (v.get("gpu") or 0) < BUSY:
        _nv_close()
    if v.get("state") in ("asleep", "idle"):
        return v
    with _card_lock:
        _card_last[c["slot"]] = (now, dict(v))
    return v


def gpu_read(root=None):
    """The graphics part of read(): the main dedicated card's values, the integrated one's usage, every dedicated card
    when there are several."""
    out = {}
    cs = card_plan(root)
    per = []
    igpu = None
    for c in cs:
        v = _card_values(c)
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


# ---------------------------------------------------------------------------------------------- disks
def disk_sensors(chips):
    """[(block device names, temperature file, warning threshold file or None)] of the drives' hwmon chips: "nvme"
    (its Composite temperature; the device is the controller nvme0, its namespaces nvme0n1... are the disks) and
    "drivetemp" (SATA; the device is the SCSI device, its block/ folder names the disk)."""
    out = []
    for name, folder, dev in chips:
        if name not in DISK_CHIPS or not dev:
            continue
        files = temp_files(folder)
        path = files.get("composite") or files.get("temp1") or next(iter(files.values()), None)
        if not path:
            continue
        if name == "nvme":
            ctrl = os.path.basename(dev)
            names = [n for n in _ls(dev) if re.match(r"^nvme\d+n\d+$", n)] or ([ctrl + "n1"] if re.match(r"^nvme\d+$", ctrl) else [])
        else:
            names = _ls(dev, "block")
        limit = path[: -len("_input")] + "_max"
        out.append((names, path, limit))
    return out


def disk_temps(ids=None):
    """base.sensors.disk_temps: {disk id ("nvme0n1", "sda"): {"temp": °C, "tempLimit": °C or None}} of the drives
    that report one; `ids` limits it to those disks."""
    out = {}
    try:
        for names, path, limit in disk_sensors(hwmons()):
            t = _celsius(path)
            if t is None or not 0 < t < 125:
                continue
            lim = _celsius(limit)
            for n in names:
                if ids is None or n in ids:
                    out[n] = {"temp": round(t), "tempLimit": round(lim) if lim and 40 < lim <= 110 else None}
    except Exception:  # noqa: BLE001  a drive that can't be read has no temperature, nothing more
        pass
    return out


# ---------------------------------------------------------------------------------------------- battery, Wi-Fi
def battery_folder(root=None):
    """The first system battery's folder in /sys/class/power_supply (not a mouse's: scope "Device"), or None."""
    root = root or os.path.join(SYS, "class", "power_supply")
    for b in _ls(root):
        f = os.path.join(root, b)
        if (_read(f, "type") or "").lower() == "battery" and (_read(f, "scope") or "").lower() != "device":
            return f
    return None


def battery(root=None, folder=None):
    """{batteryPower (W, negative while discharging), batteryHealth, batteryCycles, batteryDesignWh, batteryFullWh}
    of the first BAT* of /sys/class/power_supply (or of `folder`)."""
    for f in [folder or battery_folder(root)]:
        if not f:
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
def discover():
    """{cpu: cpu_sensor(), fans: fan_files(), power: power_files(), rapl: RAPL folder when its counter is readable}:
    the CPU's sensor files, found once per DISCOVER_EVERY."""
    def find():
        chips = hwmons()
        rapl = os.path.join(SYS, "class", "powercap", "intel-rapl:0")
        return {"cpu": cpu_sensor(chips), "fans": fan_files(chips), "power": power_files(chips),
                "rapl": rapl if _num(rapl, "energy_uj") is not None else None}
    return _cached(("cpu", SYS), find)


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
    for what, fn in (("cpu", _cpu_part), ("gpu", gpu_read), ("battery", _battery_part),
                     ("wifi", lambda: {"wifiSignal": wifi_signal(_read(PROC, "net", "wireless"))})):
        try:
            out.update({k: v for k, v in fn().items() if v is not None})
        except Exception:  # noqa: BLE001  one reading that fails costs only its own values
            pass
    return out


def _battery_part():
    f = _cached(("battery", SYS), battery_folder)
    return battery(folder=f) if f else {}


def _cpu_part():
    p = discover()
    t, src = read_sensor(p["cpu"])
    power = cpu_power(p["rapl"]) if p["rapl"] else None
    if power is None and p["power"]:
        power = read_power(p["power"])
    return {"cpuTemp": t, "cpuTempSrc": src, "fanCpu": read_fan(p["fans"]), "cpuPower": power}
