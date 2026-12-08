"""Linux: the PC's raw facts (base.hwinfo), read from files an ordinary user may read, no administrator needed:
/sys/class/dmi/id (maker, model, family, SKU, chassis, BIOS, motherboard), /proc/cpuinfo and sysfs (processor,
caches), /sys/class/drm (graphics cards and the monitors' EDID), /sys/block or `lsblk -J` (disks), /proc/asound
(sound), /etc/os-release (the system), psutil (network links). The memory modules (DMI type 17) are root-only: the
list stays empty and Home shows the total. `xrandr` (when installed) gives the displays' layout.

SYS, PROC and ETC are the roots read, so the tests point them at tests/fixtures/platform/linux/. Never raises: what
cannot be read is None / []. Owner: WP-B."""
import os
import re

SYS, PROC, ETC = "/sys", "/proc", "/etc"

PCI_VENDORS = {"10de": "NVIDIA", "1002": "AMD", "1022": "AMD", "8086": "Intel", "1af4": "Virtio", "15ad": "VMware",
               "1234": "QEMU", "80ee": "VirtualBox", "1414": "Microsoft", "5143": "Qualcomm", "13b5": "ARM"}
# WmiMonitorConnectionParams' VideoOutputTechnology for the DRM connector types (system._build reads 6/11/13 as built in)
CONNECTOR_TECH = {"edp": 11, "lvds": 6, "dsi": 13, "dpi": 13, "hdmi": 5, "dp": 10, "dvi": 4, "vga": 0}
# SMBIOS memory types (what WMI's SMBIOSMemoryType gives), for the type names macOS and lshw write
MEMORY_TYPES = {"DDR3": 24, "DDR4": 26, "LPDDR3": 29, "LPDDR4": 30, "LPDDR4X": 30, "DDR5": 34, "LPDDR5": 35, "LPDDR5X": 35}


def _read(*parts, default=None):
    try:
        with open(os.path.join(*parts), encoding="utf-8", errors="replace") as fh:
            return fh.read().strip()
    except OSError:
        return default


def _int(v, base=10):
    try:
        return int(str(v).strip(), base)
    except (TypeError, ValueError):
        return None


def _ls(*parts):
    try:
        return sorted(os.listdir(os.path.join(*parts)))
    except OSError:
        return []


# ---------------------------------------------------------------------------------------------- the system
def os_release(text):
    """{KEY: value} of an os-release file's text."""
    out = {}
    for line in (text or "").splitlines():
        m = re.match(r"^([A-Z0-9_]+)=(.*)$", line.strip())
        if m:
            v = m.group(2).strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1]
            out[m.group(1)] = v
    return out


def _os():
    rel = os_release(_read(ETC, "os-release") or _read("/usr/lib/os-release") or "")
    name = rel.get("PRETTY_NAME") or rel.get("NAME") or "Linux"
    kernel = _read(PROC, "sys", "kernel", "osrelease")
    if kernel is None:
        import platform as _std
        kernel = _std.release()
    return {"os": name, "osVer": rel.get("VERSION_ID"), "build": kernel, "ubr": None}


# ---------------------------------------------------------------------------------------------- the processor
def cpuinfo(text):
    """(model name, max MHz from cpuinfo or None, socket count) of /proc/cpuinfo's text (x86 "model name"; ARM
    "Model" / "Hardware" / "CPU part")."""
    name = mhz = None
    sockets = set()
    for line in (text or "").splitlines():
        k, _, v = line.partition(":")
        k, v = k.strip().lower(), v.strip()
        if k == "model name" and not name:
            name = v
        elif k in ("model", "hardware") and not name and v and not v.isdigit():
            name = v
        elif k == "cpu mhz" and mhz is None:
            mhz = int(float(v)) if re.match(r"^[\d.]+$", v) else None
        elif k == "physical id":
            sockets.add(v)
    return name, mhz, max(1, len(sockets))


def _cache_kb(text):
    m = re.match(r"^(\d+)\s*([KMG]?)", text or "")     # sysfs writes "48K", "1280K", "12M"
    if not m:
        return None
    return int(m.group(1)) * {"": 1, "K": 1, "M": 1024, "G": 1024 * 1024}[m.group(2)]


def _cpu():
    import psutil
    name, mhz, _sockets = cpuinfo(_read(PROC, "cpuinfo") or "")
    base = os.path.join(SYS, "devices", "system", "cpu", "cpu0")
    top = _int(_read(base, "cpufreq", "cpuinfo_max_freq"))
    caches = {}
    for idx in _ls(base, "cache"):
        if not idx.startswith("index"):
            continue
        lvl, kind = _int(_read(base, "cache", idx, "level")), _read(base, "cache", idx, "type")
        if lvl in (2, 3) and kind in ("Unified", "Data"):
            caches[lvl] = _cache_kb(_read(base, "cache", idx, "size"))
    try:
        cores = psutil.cpu_count(logical=False)
    except Exception:  # noqa: BLE001
        cores = None
    return {"name": (name or "").strip(), "cores": cores, "threads": os.cpu_count(),
            "maxMhz": round(top / 1000) if top else mhz, "l2": caches.get(2), "l3": caches.get(3), "socket": None}


def cpu_name():
    name = cpuinfo(_read(PROC, "cpuinfo") or "")[0]
    return name.strip() if name else None


# ---------------------------------------------------------------------------------------------- graphics
def lspci_names(text):
    """{"0000:01:00.0": "NVIDIA GeForce RTX 3060"} from `lspci -mm -D` (machine-readable: slot "class" "vendor"
    "device" ...); the marketing name in brackets is preferred ("GA106 [GeForce RTX 3060]" -> "GeForce RTX 3060")."""
    out = {}
    for line in (text or "").splitlines():
        parts = re.findall(r'"([^"]*)"', line)
        slot = line.split(" ", 1)[0]
        if len(parts) < 3 or not re.search(r"vga|3d|display", parts[0], re.I):
            continue
        vendor, device = parts[1], parts[2]
        m = re.search(r"\[([^\]]+)\]\s*$", device)
        model = m.group(1) if m else device
        maker = ("NVIDIA" if "nvidia" in vendor.lower() else "AMD" if re.search(r"\b(amd|ati)\b|advanced micro", vendor, re.I)
                 else "Intel" if "intel" in vendor.lower() else vendor.split()[0] if vendor else "")
        if maker == "AMD" and "radeon" not in model.lower() and "amd" not in model.lower():
            model = "Radeon " + model
        out[slot if ":" in slot[:5] else "0000:" + slot] = f"{maker} {model}".strip() if maker and not model.lower().startswith(maker.lower()) else model
    return out


def _lspci():
    import shutil
    import subprocess
    exe = shutil.which("lspci")
    if not exe:
        return {}
    try:
        r = subprocess.run([exe, "-mm", "-D"], capture_output=True, text=True, timeout=5, stdin=subprocess.DEVNULL)
        return lspci_names(r.stdout) if r.returncode == 0 else {}
    except (OSError, subprocess.SubprocessError):
        return {}


def gpus():
    """[{name, pnp, driver, driverDate, ram, w, h, hz, slot, vendor}] of /sys/class/drm/card<N> (one per device)."""
    names = None
    out, seen = [], set()
    for card in _ls(SYS, "class", "drm"):
        if not re.match(r"^card\d+$", card):
            continue
        dev = os.path.join(SYS, "class", "drm", card, "device")
        slot = os.path.basename(os.path.realpath(dev))
        if slot in seen:
            continue
        seen.add(slot)
        ven = (_read(dev, "vendor") or "").lower().replace("0x", "")
        did = (_read(dev, "device") or "").lower().replace("0x", "")
        if not ven:
            continue
        if names is None:
            names = _lspci()
        drv = os.path.basename(os.path.realpath(os.path.join(dev, "driver"))) if os.path.exists(os.path.join(dev, "driver")) else None
        vram = _int(_read(dev, "mem_info_vram_total"))
        name = names.get(slot) or fallback_gpu_name(ven, did, vram)
        out.append({"name": name, "pnp": f"PCI\\VEN_{ven.upper()}&DEV_{did.upper()}", "driver": drv,
                    "driverDate": None, "ram": vram, "w": None, "h": None, "hz": None, "slot": slot, "vendor": ven})
    return out


def fallback_gpu_name(ven, did, vram=None):
    """A name telemetry.gpu_kind() sorts right when lspci is not installed: Intel integrated, NVIDIA discrete, AMD
    discrete only with more than 2 GB of its own memory (an APU's carve-out is 512 MB to 2 GB)."""
    tag = f"[{ven}:{did}]"
    if ven == "10de":
        return f"NVIDIA GPU {tag}"
    if ven in ("1002", "1022"):
        return f"AMD Radeon RX GPU {tag}" if (vram or 0) > 2 * 1024 ** 3 else f"AMD Radeon Graphics {tag}"
    if ven == "8086":
        return f"Intel Graphics {tag}"
    return f"{PCI_VENDORS.get(ven, 'Display')} adapter {tag}"


# ---------------------------------------------------------------------------------------------- monitors (EDID)
def parse_edid(raw):
    """{maker (PNP id, 3 letters), code (product code, hex), name, w, h (cm)} of an EDID block, or None."""
    if not raw or len(raw) < 128 or raw[:8] != b"\x00\xff\xff\xff\xff\xff\xff\x00":
        return None
    v = (raw[8] << 8) | raw[9]
    maker = "".join(chr(((v >> s) & 0x1F) + 64) for s in (10, 5, 0))
    code = f"{raw[10] | (raw[11] << 8):04X}"
    name = None
    for i in range(54, 126, 18):
        d = raw[i:i + 18]
        if d[0:3] == b"\x00\x00\x00" and d[3] == 0xFC:
            name = d[5:18].split(b"\x0a")[0].decode("cp437", "replace").strip()
    return {"maker": maker, "code": code, "name": name or "", "w": raw[21] or None, "h": raw[22] or None}


def connector_tech(connector):
    """The connection's VideoOutputTechnology from a DRM connector name ("card0-eDP-1" -> 11)."""
    kind = re.sub(r"^card\d+-", "", connector).split("-")[0].lower()
    return CONNECTOR_TECH.get(kind, CONNECTOR_TECH.get(kind.rstrip("abcd"), -1))


def monitor_inst(connector):
    """The id a monitor gets in both monitors[] and displays()[].mons: the connector without its card ("eDP-1")."""
    return re.sub(r"^card\d+-", "", connector)


def monitors():
    """(monitors, monSizes, monConn) in system._query()'s format, from the connected DRM connectors' EDID."""
    mons, sizes, conn = [], [], []
    for c in _ls(SYS, "class", "drm"):
        if not re.match(r"^card\d+-", c):
            continue
        folder = os.path.join(SYS, "class", "drm", c)
        if (_read(folder, "status") or "") != "connected":
            continue
        try:
            with open(os.path.join(folder, "edid"), "rb") as fh:
                e = parse_edid(fh.read())
        except OSError:
            e = None
        inst = monitor_inst(c)
        if e:
            mons.append({"inst": inst, "name": e["name"], "maker": e["maker"], "code": e["code"]})
            if e["w"] and e["h"]:
                sizes.append({"inst": inst, "w": e["w"], "h": e["h"]})
        else:
            mons.append({"inst": inst, "name": "", "maker": "", "code": ""})
        conn.append({"inst": inst, "tech": connector_tech(c)})
    return mons, sizes, conn


# ---------------------------------------------------------------------------------------------- disks
_BUS = {"nvme": "NVMe", "sata": "SATA", "ata": "ATA", "usb": "USB", "sas": "SAS", "scsi": "SCSI", "mmc": "MMC",
        "spi": "SPI", "virtio": "Virtual", "ufs": "UFS"}


def lsblk_disks(data):
    """system._query()'s disks from `lsblk -J -b -d -o NAME,MODEL,ROTA,TRAN,SIZE,TYPE` (parsed JSON)."""
    out = []
    for d in (data or {}).get("blockdevices") or []:
        if d.get("type") != "disk" or re.match(r"^(loop|ram|zram|sr|fd)", d.get("name") or ""):
            continue
        rota = d.get("rota")
        rota = rota in (True, 1, "1", "true")
        tran = (d.get("tran") or "").lower()
        name = d.get("name") or ""
        bus = _BUS.get(tran) or ("NVMe" if name.startswith("nvme") else "MMC" if name.startswith("mmcblk")
                                 else "Virtual" if name.startswith("vd") else tran.upper() or "Unknown")
        out.append({"id": name, "name": (d.get("model") or "").strip() or name,
                    "media": "HDD" if rota else "SSD", "bus": bus, "size": _int(d.get("size")), "health": "Unknown"})
    return out


def _sysfs_disks():
    out = []
    for name in _ls(SYS, "block"):
        if re.match(r"^(loop|ram|zram|sr|fd|dm-|md)", name):
            continue
        b = os.path.join(SYS, "block", name)
        sectors = _int(_read(b, "size")) or 0
        if not sectors:
            continue
        rota = _read(b, "queue", "rotational") == "1"
        model = _read(b, "device", "model") or _read(b, "device", "name") or name
        bus = ("NVMe" if name.startswith("nvme") else "MMC" if name.startswith("mmcblk") else
               "Virtual" if name.startswith("vd") else "USB" if "/usb" in os.path.realpath(b) else "SATA")
        out.append({"id": name, "name": model.strip(), "media": "HDD" if rota else "SSD", "bus": bus,
                    "size": sectors * 512, "health": "Unknown"})
    return out


def _lsblk():
    import json
    import shutil
    import subprocess
    exe = shutil.which("lsblk")
    if not exe:
        return None
    try:
        r = subprocess.run([exe, "-J", "-b", "-d", "-o", "NAME,MODEL,ROTA,TRAN,SIZE,TYPE"], capture_output=True,
                           text=True, timeout=10, stdin=subprocess.DEVNULL)
        return lsblk_disks(json.loads(r.stdout)) if r.returncode == 0 else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def disks():
    """The physical disks (query()'s format) alone, for Live Monitor: lsblk, else /sys/block. The one the system runs
    from ("/") has "system": True (Live Monitor puts it first)."""
    try:
        out = _lsblk() or _sysfs_disks()
    except Exception:  # noqa: BLE001
        return []
    try:
        sd = _sys_disk()
    except Exception:  # noqa: BLE001
        sd = None
    for d in out:
        if sd and str(d.get("id")) == sd:
            d["system"] = True
    return out


# ---------------------------------------------------------------------------------------------- disk health
# What SMART says about a disk WITHOUT root (4.0.0, base.hwinfo.disk_health). Two sources, the first that answers:
#   - smartctl (smartmontools) -j: only when this user may open the device (root, or the "disk" group for SATA); a
#     refusal (exit status bit 1: "device open failed") is no answer, never an error;
#   - UDisks (udisksctl dump, one call for every disk): it reads SMART as root itself and lets any user read the
#     result: SATA (Drive.Ata: SmartFailing, bad sectors, hours, temperature) and, since UDisks 2.10, NVMe
#     (NVMe.Controller: SmartCriticalWarning, hours, temperature).
# /sys/class/nvme/* has no health without root (the health log is an admin command): there only the temperature, which
# sensors.disk_temps reads already. A disk neither source knows stays without health: the interface says that this
# system gives no SMART data for it without administrator rights (never "Unknown").
_NVME_WARNINGS = {"spare", "temperature", "degraded", "readonly", "volatile_mem", "pmr_readonly"}


def smartctl_health(data):
    """{health, wear, hours, temp, mediaErr, spare, src} from `smartctl -j -H -A` (parsed JSON), or None when the
    device could not be opened or smartctl gave no verdict."""
    if not isinstance(data, dict):
        return None
    status = ((data.get("smartctl") or {}).get("exit_status") or 0)
    if status & 0b11:              # bit 0: command line, bit 1: device open failed (not root / not in "disk")
        return None
    passed = (data.get("smart_status") or {}).get("passed")
    if passed is None:
        return None
    out = {"health": "Healthy" if passed else "Unhealthy", "src": "smartctl"}
    nv = data.get("nvme_smart_health_information_log") or {}
    if nv:
        out.update(wear=_int(nv.get("percentage_used")), hours=_int(nv.get("power_on_hours")),
                   mediaErr=_int(nv.get("media_errors")), spare=_int(nv.get("available_spare")))
        if passed and _int(nv.get("critical_warning")):
            out["health"] = "Warning"
    elif passed and status & 0b110000:   # bits 4-5: an attribute is, or was, past its threshold (it still passes)
        out["health"] = "Warning"
    hours = (data.get("power_on_time") or {}).get("hours")
    if out.get("hours") is None and hours is not None:
        out["hours"] = _int(hours)
    t = (data.get("temperature") or {}).get("current")
    if isinstance(t, (int, float)) and 0 < t < 125:
        out["temp"] = int(t)
    return {k: v for k, v in out.items() if v is not None}


def _udisks_value(v):
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] == "'":
        v = v[1:-1]
    return v


def udisks_dump(text):
    """`udisksctl dump` as {object path: {interface: {property: value (str)}}} (multi-line values: the first line)."""
    objs, obj, iface = {}, None, None
    for line in (text or "").splitlines():
        if not line.strip():
            continue
        ind = len(line) - len(line.lstrip(" "))
        s = line.strip()
        if ind == 0 and s.endswith(":"):
            obj = objs.setdefault(s[:-1], {})
            iface = None
        elif obj is not None and s.endswith(":") and s.startswith("org.freedesktop."):
            iface = obj.setdefault(s[:-1], {})
        elif iface is not None and ":" in s:
            k, v = s.split(":", 1)
            if re.match(r"^[A-Za-z][A-Za-z0-9]*$", k):
                iface.setdefault(k, _udisks_value(v))
    return objs


def udisks_health(objs):
    """{disk id ("sda", "nvme0n1"): {health, hours, temp, src}} from udisks_dump(): the drives whose SMART UDisks has
    read (SmartUpdated > 0)."""
    def num(v):
        try:
            return float(v)
        except (TypeError, ValueError):
            return None
    out = {}
    for path, ifaces in objs.items():
        blk = ifaces.get("org.freedesktop.UDisks2.Block") or {}
        dev, drive = blk.get("Device") or "", blk.get("Drive") or ""
        if not dev.startswith("/dev/") or drive in ("", "/") or (ifaces.get("org.freedesktop.UDisks2.Partition")):
            continue
        d = objs.get(drive) or {}
        ata, nv = d.get("org.freedesktop.UDisks2.Drive.Ata"), d.get("org.freedesktop.UDisks2.NVMe.Controller")
        x = None
        if ata and (ata.get("SmartEnabled") == "true") and (num(ata.get("SmartUpdated")) or 0) > 0:
            failing = ata.get("SmartFailing") == "true"
            bad = num(ata.get("SmartNumAttributesFailing")) or 0
            x = {"health": "Unhealthy" if failing else "Warning" if bad > 0 else "Healthy", "src": "udisks"}
            secs, kelvin = num(ata.get("SmartPowerOnSeconds")), num(ata.get("SmartTemperature"))
        elif nv and (num(nv.get("SmartUpdated")) or 0) > 0:
            warn = {w.strip().strip("'[]") for w in re.split(r"[,\s]+", nv.get("SmartCriticalWarning") or "")} & _NVME_WARNINGS
            x = {"health": "Warning" if warn else "Healthy", "src": "udisks"}
            secs, kelvin = (num(nv.get("SmartPowerOnHours")) or 0) * 3600 or None, num(nv.get("SmartTemperature"))
        if x is None:
            continue
        if secs:
            x["hours"] = int(secs // 3600)
        if kelvin and 273 < kelvin < 400:
            x["temp"] = int(round(kelvin - 273.15))
        out[os.path.basename(dev)] = x
    return out


def _run(cmd, timeout=15):
    import subprocess
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    return r


def disk_health(ids=None):
    """base.hwinfo.disk_health: {disk id: {health, src, wear?, hours?, temp?, mediaErr?, spare?}} of the disks whose
    SMART verdict can be read without root (smartctl when allowed, else UDisks). {} when none."""
    import json
    import shutil
    want = list(ids) if ids is not None else [d["id"] for d in disks()]
    want = [str(i) for i in want if i and re.match(r"^[A-Za-z0-9_-]+$", str(i))]
    out = {}
    try:
        exe = shutil.which("smartctl")
        if exe:
            for name in want:
                r = _run([exe, "-j", "-H", "-A", "/dev/" + name])
                try:
                    x = smartctl_health(json.loads(r.stdout)) if r is not None and r.stdout else None
                except ValueError:
                    x = None
                if x:
                    out[name] = x
                elif r is not None and r.returncode & 0b10:
                    break           # not allowed to open one disk: the others are the same, UDisks below
        left = [n for n in want if n not in out]
        exe = shutil.which("udisksctl") if left else None
        if exe:
            r = _run([exe, "dump"])
            if r is not None and r.returncode == 0:
                got = udisks_health(udisks_dump(r.stdout))
                out.update({n: got[n] for n in left if n in got})
    except Exception:  # noqa: BLE001  no health is an answer too
        pass
    return out


def whole_disk(dev):
    """The disk ("nvme0n1", "sda") under a block device ("/dev/nvme0n1p2", "/dev/mapper/root" -> its slaves)."""
    name = os.path.basename(os.path.realpath(dev)) if dev.startswith("/dev/") else os.path.basename(dev)
    for _ in range(8):
        real = os.path.realpath(os.path.join(SYS, "class", "block", name))
        slaves = _ls(real, "slaves")
        if slaves:                       # device mapper (LUKS, LVM): the first disk it sits on
            name = slaves[0]
            continue
        if os.path.exists(os.path.join(real, "partition")):
            return os.path.basename(os.path.dirname(real))
        return name
    return name


def _sys_disk():
    """The disk ("nvme0n1", "sda") the system runs from: the device of "/" in /proc/self/mounts (through device mapper
    to the disk under it). Where that names no block device this system knows ("/dev/root", as on many cloud images
    and the CI runner), the device number of "/" itself (/sys/dev/block/<major>:<minor>). None when neither says."""
    for line in (_read(PROC, "self", "mounts") or "").splitlines():
        parts = line.split()
        if len(parts) > 2 and parts[1] == "/" and parts[0].startswith("/dev/"):
            name = os.path.basename(os.path.realpath(parts[0]))
            if os.path.exists(os.path.join(SYS, "class", "block", name)):
                return whole_disk(parts[0])
            break
    try:
        st = os.stat("/")
        real = os.path.realpath(os.path.join(SYS, "dev", "block", f"{os.major(st.st_dev)}:{os.minor(st.st_dev)}"))
        if os.path.exists(real):
            return whole_disk(os.path.basename(real))
    except (OSError, AttributeError, ValueError):   # (os.major: POSIX only)
        pass
    return None


# ---------------------------------------------------------------------------------------------- sound, network
def asound_cards(text):
    """Card names of /proc/asound/cards ("0 [PCH ]: HDA-Intel - HDA Intel PCH" -> "HDA Intel PCH")."""
    out = []
    for line in (text or "").splitlines():
        m = re.match(r"^\s*\d+\s+\[[^\]]*\]:\s*\S+\s+-\s+(.+)$", line)    # the driver ("HDA-Intel") has no spaces
        if m:
            out.append(m.group(1).strip())
    return out


def nets():
    """Connected physical links: [{name, speed ("1 Gbps"), media}] (wired first, as psutil and sysfs tell)."""
    from ...engine.system import _link_speed
    import psutil
    out = []
    try:
        stats = psutil.net_if_stats()
    except Exception:  # noqa: BLE001
        return out
    for name, st in sorted(stats.items()):
        if not st.isup or name == "lo" or not os.path.exists(os.path.join(SYS, "class", "net", name, "device")):
            continue
        wifi = os.path.isdir(os.path.join(SYS, "class", "net", name, "wireless"))
        speed = st.speed if st.speed and st.speed > 0 else 0
        out.append({"name": name, "speed": _link_speed(speed * 1e6) if speed else "–",
                    "media": "Native 802.11" if wifi else "802.3"})
    out.sort(key=lambda n: n["media"] != "802.3")
    return out


# ---------------------------------------------------------------------------------------------- the interface
def _dmi(k):
    v = _read(SYS, "class", "dmi", "id", k)
    return v if v else None


def query():
    """base.hwinfo.query."""
    out = {"maker": _dmi("sys_vendor"), "model": _dmi("product_name"), "family": _dmi("product_family"),
           "sku": _dmi("product_sku"), "chassis": [c for c in [_int(_dmi("chassis_type"))] if c is not None],
           "pcType": None, "pcTypeEx": None, "installDate": None, "bios": _dmi("bios_version"),
           "biosDate": _dmi("bios_date"), "board": _dmi("board_name"), "boardMaker": _dmi("board_vendor"),
           "slots": None, "ram": [], "audio": [], "gpus": [], "disks": [], "monitors": [], "monSizes": [],
           "monConn": [], "sysDisk": None, "nets": []}
    steps = (("os", lambda: out.update(_os())), ("cpu", lambda: out.update(cpu=_cpu())),
             ("gpus", lambda: out.update(gpus=gpus())),
             ("disks", lambda: out.update(disks=_lsblk())),
             ("monitors", lambda: out.update(dict(zip(("monitors", "monSizes", "monConn"), monitors())))),
             ("audio", lambda: out.update(audio=asound_cards(_read(PROC, "asound", "cards") or ""))),
             ("sysDisk", lambda: out.update(sysDisk=_sys_disk())), ("nets", lambda: out.update(nets=nets())))
    for what, fn in steps:
        try:
            fn()
        except Exception as e:  # noqa: BLE001  one part that cannot be read leaves only that part empty
            print(f"[hwinfo] {what}:", e, flush=True)
    if not out.get("disks"):
        try:
            out["disks"] = _sysfs_disks()
        except Exception:  # noqa: BLE001
            out["disks"] = []
    out.setdefault("os", "Linux")
    out.setdefault("cpu", {"name": cpu_name() or "", "cores": None, "threads": os.cpu_count(), "maxMhz": None,
                           "l2": None, "l3": None, "socket": None})
    return out


def xrandr_displays(text):
    """base.hwinfo.displays from `xrandr --query`: "eDP-1 connected primary 1920x1080+0+0 ..." and the current mode
    (marked *) for the refresh rate. Logical = physical size (X11 has no per-display scale)."""
    out, cur = [], None
    for line in (text or "").splitlines():
        m = re.match(r"^(\S+) connected( primary)? (\d+)x(\d+)\+(-?\d+)\+(-?\d+)", line)
        if m:
            cur = {"device": m.group(1), "x": int(m.group(5)), "y": int(m.group(6)), "w": int(m.group(3)),
                   "h": int(m.group(4)), "hz": None, "primary": bool(m.group(2)), "lw": int(m.group(3)),
                   "lh": int(m.group(4)), "mons": [m.group(1)]}
            out.append(cur)
            continue
        if not line.startswith((" ", "\t")):
            cur = None
            continue
        if cur is not None and cur["hz"] is None and "*" in line:
            r = re.search(r"([\d.]+)\*", line)
            if r:
                cur["hz"] = round(float(r.group(1)))
    if out and not any(d["primary"] for d in out):
        out[0]["primary"] = True
    return out


def displays():
    """base.hwinfo.displays: xrandr's layout (X11, or XWayland's view of a Wayland session); [] without xrandr."""
    import shutil
    import subprocess
    exe = shutil.which("xrandr")
    if not exe or not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return []
    try:
        r = subprocess.run([exe, "--query"], capture_output=True, text=True, timeout=5, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return []
    return xrandr_displays(r.stdout) if r.returncode == 0 else []


def sys_drive():
    return "/"
