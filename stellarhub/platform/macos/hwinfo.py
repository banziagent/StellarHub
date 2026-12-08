"""macOS: the PC's raw facts (base.hwinfo), with no administrator rights: `system_profiler -json` (hardware, displays,
memory, NVMe / SATA storage, audio; ~1-3 s, it runs in the background and its result is cached by engine/system.py),
`sysctl` (processor name and caches), `sw_vers` (the build), psutil and `networksetup` (network links), and
CoreGraphics through ctypes for the displays' layout (no pyobjc needed).

Every parser takes the data, so the tests feed it tests/fixtures/platform/system_profiler.json. Never raises: what
cannot be read is None / []. Owner: WP-B."""
import json
import os
import re
import shutil
import subprocess

PROFILER_TYPES = ("SPHardwareDataType", "SPDisplaysDataType", "SPMemoryDataType", "SPNVMeDataType",
                  "SPSerialATADataType", "SPAudioDataType", "SPStorageDataType")
MEMORY_TYPES = {"DDR3": 24, "DDR4": 26, "LPDDR3": 29, "LPDDR4": 30, "LPDDR4X": 30, "DDR5": 34, "LPDDR5": 35, "LPDDR5X": 35}
APPLE_PNP = {"610": "APP"}     # displays' vendor id -> PNP id (system.PNP_VENDORS names it)


def _run(cmd, timeout=10):
    """stdout of a command, or "" when it is missing or fails."""
    if not shutil.which(cmd[0]):
        return ""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        return r.stdout if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def sysctl(name):
    return _run(["sysctl", "-n", name], 5).strip() or None


def _int(v):
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return None


def size_bytes(text):
    """"16 GB" / "1536 MB" / "500.28 GB" -> bytes (decimal units for disks are given as size_in_bytes instead)."""
    m = re.match(r"^\s*([\d.,]+)\s*([KMGT]B)", str(text or ""))
    if not m:
        return None
    n = float(m.group(1).replace(",", "."))
    return int(n * {"KB": 1024, "MB": 1024 ** 2, "GB": 1024 ** 3, "TB": 1024 ** 4}[m.group(2)])


def profiler(types=PROFILER_TYPES):
    """system_profiler's JSON for the given data types, or {}."""
    out = _run(["system_profiler", "-json", "-detailLevel", "mini", *types], 60)
    try:
        return json.loads(out) if out else {}
    except ValueError:
        return {}


def _first(data, key):
    items = data.get(key) or []
    return items[0] if items and isinstance(items[0], dict) else {}


def chassis_of(name):
    """SMBIOS-like chassis codes from the Mac's name, for system.classify (with the battery it already checks)."""
    n = (name or "").lower()
    if "macbook" in n:
        return [10]           # notebook
    if "imac" in n:
        return [13]           # all-in-one
    if "mac mini" in n:
        return [35]           # mini PC
    if "mac" in n:
        return [3]            # desktop (Mac Studio, Mac Pro)
    return []


def parse_hardware(data):
    """The system part of query() from SPHardwareDataType."""
    hw = _first(data, "SPHardwareDataType")
    name = hw.get("machine_name") or ""
    chip = hw.get("chip_type") or hw.get("cpu_type") or ""
    return {"maker": "Apple Inc." if hw else None, "model": hw.get("machine_model") or None, "family": name or None,
            "sku": hw.get("model_number") or None, "chassis": chassis_of(name), "pcType": None, "pcTypeEx": None,
            "bios": hw.get("boot_rom_version") or hw.get("os_loader_version") or None, "biosDate": None,
            "board": None, "boardMaker": None, "_chip": chip, "_mem": size_bytes(hw.get("physical_memory"))}


def _hex(v):
    v = str(v or "").lower()
    return v[2:] if v.startswith("0x") else v


def parse_displays(data):
    """(gpus, monitors, monSizes, monConn) from SPDisplaysDataType."""
    gpus, mons, conn = [], [], []
    for g in data.get("SPDisplaysDataType") or []:
        if not isinstance(g, dict):
            continue
        ven, dev = _hex(g.get("spdisplays_vendor-id")), _hex(g.get("spdisplays_device-id"))
        vram = size_bytes(g.get("spdisplays_vram") or g.get("_spdisplays_vram") or g.get("spdisplays_vram_shared"))
        main = None
        for d in g.get("spdisplays_ndrvs") or []:
            if not isinstance(d, dict):
                continue
            inst = f"{_hex(d.get('_spdisplays_display-vendor-id'))}-{_hex(d.get('_spdisplays_display-product-id'))}"
            internal = d.get("spdisplays_connection_type") == "spdisplays_internal" or "built-in" in str(d.get("spdisplays_display_type") or "")
            vid = _hex(d.get("_spdisplays_display-vendor-id"))
            mons.append({"inst": inst, "name": d.get("_name") or "", "maker": APPLE_PNP.get(vid, ""),
                         "code": _hex(d.get("_spdisplays_display-product-id")).upper()})
            conn.append({"inst": inst, "tech": 11 if internal else 10})
            if main is None or d.get("spdisplays_main") == "spdisplays_yes":
                main = d
        w = h = hz = None
        if main:
            px = re.match(r"(\d+)\s*x\s*(\d+)", str(main.get("_spdisplays_pixels") or ""))
            if px:
                w, h = int(px.group(1)), int(px.group(2))
            r = re.search(r"@\s*([\d.]+)\s*Hz", str(main.get("_spdisplays_resolution") or ""))
            if r:
                hz = round(float(r.group(1)))
        name = g.get("sppci_model") or g.get("_name") or ""
        gpus.append({"name": name, "pnp": f"PCI\\VEN_{ven.upper()}&DEV_{dev.upper()}" if ven and dev else None,
                     "driver": None, "driverDate": None, "ram": vram, "w": w, "h": h, "hz": hz})
    return gpus, mons, [], conn


def parse_memory(data, total=None):
    """query()'s ram list from SPMemoryDataType: the DIMMs of an Intel Mac; one entry for Apple silicon's unified
    memory (its size from SPHardwareDataType)."""
    out = []
    for m in data.get("SPMemoryDataType") or []:
        if not isinstance(m, dict):
            continue
        items = m.get("_items")
        if items:
            for d in items:
                cap = size_bytes(d.get("dimm_size"))
                if not cap:
                    continue
                out.append({"cap": cap, "speed": _int(re.sub(r"\D", "", str(d.get("dimm_speed") or ""))) or None,
                            "maker": d.get("dimm_manufacturer") or None, "part": (d.get("dimm_part_number") or "").strip(),
                            "slot": d.get("_name"), "type": MEMORY_TYPES.get(str(d.get("dimm_type") or "").upper())})
        else:
            cap = size_bytes(m.get("SPMemoryDataType")) or total
            if cap:
                out.append({"cap": cap, "speed": None, "maker": m.get("dimm_manufacturer") or None, "part": "",
                            "slot": None, "type": MEMORY_TYPES.get(str(m.get("dimm_type") or "").upper())})
    return out


_HEALTH = {"verified": "Healthy", "failing": "Unhealthy", "not supported": "Unknown"}


def parse_disks(data):
    """query()'s disks from SPNVMeDataType and SPSerialATADataType (the internal drives)."""
    out = []
    for key, bus in (("SPNVMeDataType", "NVMe"), ("SPSerialATADataType", "SATA")):
        for ctrl in data.get(key) or []:
            for d in (ctrl.get("_items") or []) if isinstance(ctrl, dict) else []:
                if not isinstance(d, dict):
                    continue
                rot = str(d.get("spsata_medium_type") or "").lower()
                out.append({"id": d.get("bsd_name") or d.get("_name") or "", "name": d.get("device_model") or d.get("_name") or "",
                            "media": "HDD" if "rotational" in rot else "SSD", "bus": bus,
                            "size": _int(d.get("size_in_bytes")) or size_bytes(d.get("size")),
                            "health": _HEALTH.get(str(d.get("smart_status") or "").lower(), "Unknown")})
    if not out:   # a virtual Mac (and some external boot drives) lists no NVMe / SATA drive: the startup volume's disk
        out = [d for d in [_storage_disk(data)] if d]
    return out


def _root_volume(data):
    """SPStorageDataType's entry of the volume mounted at "/", or None."""
    vols = [v for v in data.get("SPStorageDataType") or [] if isinstance(v, dict)]
    return next((v for v in vols if v.get("mount_point") == "/"), None)


def _storage_disk(data):
    """query()'s disk entry for the startup volume's physical drive (SPStorageDataType), or None."""
    v = _root_volume(data)
    if not v:
        return None
    pd = v.get("physical_drive") if isinstance(v.get("physical_drive"), dict) else {}
    bsd = str(v.get("bsd_name") or "")
    m = re.match(r"^(disk\d+)", bsd)
    media = str(pd.get("medium_type") or "").lower()
    name = str(pd.get("device_name") or "").strip()
    return {"id": m.group(1) if m else bsd, "name": name or str(v.get("_name") or ""),
            "media": "HDD" if media in ("rotational", "hdd") else "SSD", "bus": str(pd.get("protocol") or ""),
            "size": _int(v.get("size_in_bytes")), "health": _HEALTH.get(str(pd.get("smart_status") or "").lower(), "Unknown")}


def sys_volume(data):
    """The startup volume's name ("Macintosh HD"), or None."""
    v = _root_volume(data)
    name = str(v.get("_name") or "").strip() if v else ""
    return name or None


def mark_system(disks, data):
    """Marks "system": True on the disk that holds the startup volume ("/"): the drive SPStorageDataType names for it
    (its device name), else the only disk there is. Returns `disks`."""
    v = _root_volume(data)
    if not v or not disks:
        return disks
    pd = v.get("physical_drive") if isinstance(v.get("physical_drive"), dict) else {}
    name = str(pd.get("device_name") or "").strip()
    hit = [d for d in disks if name and str(d.get("name") or "").strip() == name]
    for d in hit if len(hit) == 1 else disks if len(disks) == 1 else []:
        d["system"] = True
    return disks


def disks():
    """The internal disks (query()'s format) alone, for Live Monitor. The one the startup volume is on has
    "system": True (Live Monitor puts it first)."""
    data = profiler(("SPNVMeDataType", "SPSerialATADataType", "SPStorageDataType"))
    return mark_system(parse_disks(data), data)


def disk_health(ids=None):
    """base.hwinfo.disk_health: {} on macOS: disks() already carries the system's SMART status (system_profiler's
    smart_status), the only verdict macOS gives without root."""
    return {}


def parse_audio(data):
    out = []
    for a in data.get("SPAudioDataType") or []:
        for d in (a.get("_items") or []) if isinstance(a, dict) else []:
            if isinstance(d, dict) and d.get("_name"):
                out.append(d["_name"])
    return out


def hardware_ports(text):
    """{device: port name} from `networksetup -listallhardwareports` ("Hardware Port: Wi-Fi" / "Device: en0")."""
    out, port = {}, None
    for line in (text or "").splitlines():
        if line.startswith("Hardware Port:"):
            port = line.split(":", 1)[1].strip()
        elif line.startswith("Device:") and port:
            out[line.split(":", 1)[1].strip()] = port
    return out


def nets():
    from ...engine.system import _link_speed
    import psutil
    ports = hardware_ports(_run(["networksetup", "-listallhardwareports"], 5))
    out = []
    try:
        stats = psutil.net_if_stats()
    except Exception:  # noqa: BLE001
        return out
    for name, st in sorted(stats.items()):
        port = ports.get(name)
        if not st.isup or not port:
            continue
        wifi = "wi-fi" in port.lower() or "airport" in port.lower()
        out.append({"name": port, "speed": _link_speed(st.speed * 1e6) if st.speed and st.speed > 0 else "–",
                    "media": "Native 802.11" if wifi else "802.3"})
    return out


def build(data):
    """query()'s dict from system_profiler's JSON (the parts that need no other tool)."""
    hw = parse_hardware(data)
    gpus, mons, sizes, conn = parse_displays(data)
    disks = parse_disks(data)
    out = {k: v for k, v in hw.items() if not k.startswith("_")}
    out.update(gpus=gpus, monitors=mons, monSizes=sizes, monConn=conn, ram=parse_memory(data, hw.get("_mem")),
               slots=None, disks=disks, sysDisk=(disks[0]["id"] if disks else None), audio=parse_audio(data),
               installDate=None, sysVol=sys_volume(data))
    out["cpu"] = {"name": hw.get("_chip") or "", "cores": None, "threads": os.cpu_count(), "maxMhz": None,
                  "l2": None, "l3": None, "socket": None}
    return out


def query():
    """base.hwinfo.query."""
    import platform as _std
    out = build(profiler())
    cpu = out["cpu"]
    try:
        import psutil
        cpu["cores"] = psutil.cpu_count(logical=False)
    except Exception:  # noqa: BLE001
        pass
    cpu["name"] = cpu_name() or cpu["name"]
    hz = _int(sysctl("hw.cpufrequency_max"))          # Intel Macs; Apple silicon does not say
    cpu["maxMhz"] = round(hz / 1e6) if hz else None
    for key, lvl in (("l2", "hw.l2cachesize"), ("l3", "hw.l3cachesize")):
        v = _int(sysctl(lvl))
        cpu[key] = v // 1024 if v else None
    ver = _std.mac_ver()[0]
    out.update(os=f"macOS {ver}".strip(), osVer=ver or None, build=_run(["sw_vers", "-buildVersion"], 5).strip() or None,
               ubr=None)
    try:
        out["nets"] = nets()
    except Exception:  # noqa: BLE001
        out["nets"] = []
    return out


def cpu_name():
    """base.hwinfo.cpu_name: "Apple M2 Pro" / "Intel(R) Core(TM) i7-9750H CPU @ 2.60GHz"."""
    return sysctl("machdep.cpu.brand_string")


# ---------------------------------------------------------------------------------------------- displays (CoreGraphics)
def displays():
    """base.hwinfo.displays from CoreGraphics (ctypes, thread-safe, no pyobjc): every active display's place and size
    in points (lw, lh), its mode's pixels (w, h) and refresh rate; mons = "<vendor>-<model>" as in query()."""
    import ctypes
    import ctypes.util

    class _Point(ctypes.Structure):
        _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]

    class _Size(ctypes.Structure):
        _fields_ = [("w", ctypes.c_double), ("h", ctypes.c_double)]

    class _Rect(ctypes.Structure):
        _fields_ = [("origin", _Point), ("size", _Size)]
    try:
        cg = ctypes.CDLL(ctypes.util.find_library("CoreGraphics") or
                         "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
    except Exception:  # noqa: BLE001  no CoreGraphics (a headless or odd system)
        return []
    try:
        cg.CGGetActiveDisplayList.argtypes = [ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_uint32)]
        cg.CGDisplayBounds.restype = _Rect
        cg.CGDisplayBounds.argtypes = [ctypes.c_uint32]
        cg.CGMainDisplayID.restype = ctypes.c_uint32
        cg.CGDisplayCopyDisplayMode.restype = ctypes.c_void_p
        cg.CGDisplayCopyDisplayMode.argtypes = [ctypes.c_uint32]
        cg.CGDisplayModeGetRefreshRate.restype = ctypes.c_double
        cg.CGDisplayModeGetRefreshRate.argtypes = [ctypes.c_void_p]
        cg.CGDisplayModeGetPixelWidth.restype = ctypes.c_size_t
        cg.CGDisplayModeGetPixelWidth.argtypes = [ctypes.c_void_p]
        cg.CGDisplayModeGetPixelHeight.restype = ctypes.c_size_t
        cg.CGDisplayModeGetPixelHeight.argtypes = [ctypes.c_void_p]
        cg.CGDisplayModeRelease.argtypes = [ctypes.c_void_p]
        for f in ("CGDisplayVendorNumber", "CGDisplayModelNumber"):
            getattr(cg, f).restype = ctypes.c_uint32
            getattr(cg, f).argtypes = [ctypes.c_uint32]
        ids, n = (ctypes.c_uint32 * 16)(), ctypes.c_uint32(0)
        if cg.CGGetActiveDisplayList(16, ids, ctypes.byref(n)) != 0:
            return []
        main = cg.CGMainDisplayID()
        out = []
        for d in ids[:n.value]:
            r = cg.CGDisplayBounds(d)
            mode = cg.CGDisplayCopyDisplayMode(d)
            w = h = hz = None
            if mode:
                w, h = int(cg.CGDisplayModeGetPixelWidth(mode)), int(cg.CGDisplayModeGetPixelHeight(mode))
                hz = round(cg.CGDisplayModeGetRefreshRate(mode)) or None
                cg.CGDisplayModeRelease(mode)
            lw, lh = int(r.size.w), int(r.size.h)
            out.append({"device": f"display{d}", "x": int(r.origin.x), "y": int(r.origin.y), "w": w or lw, "h": h or lh,
                        "hz": hz, "primary": d == main, "lw": lw, "lh": lh,
                        "mons": [f"{cg.CGDisplayVendorNumber(d):x}-{cg.CGDisplayModelNumber(d):x}"]})
        return out
    except Exception:  # noqa: BLE001  never raises: no displays known
        return []


def sys_drive():
    return "/"
