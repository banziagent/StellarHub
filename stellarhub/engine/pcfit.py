"""Settings that suit this PC (Settings > Performance, js/pcfit.js): how capable the PC is, in three tiers.

    assess(hints=None) -> {"tier": "light" | "balanced" | "full", "sig", "facts": [...], "ms"}

What it reads costs almost nothing and is already there: the processor's threads and base clock, the memory, battery
(psutil, the registry's CPU name), and what pc_info measured and saved (the graphics card and its memory, the system
disk's type, a virtual machine), plus the main display's size and refresh rate. No WMI, no PowerShell, nothing written:
a few milliseconds ("ms" says how many). The page asks once the window is on screen, in an idle moment, never on the
start's path. hints (from the page): {"render": "soft"} when the browser draws without a graphics chip (WebGL on a
software renderer: SwiftShader, Microsoft Basic Render Driver).

The tier (classify), with the thresholds and why:
  A limit ("weak") makes the PC Light on its own:
    - cpu: 2 threads or fewer; or 4 threads or fewer that are slow (base clock under 2.0 GHz) or of a low-power family
      (Atom, Celeron, Pentium, Athlon, Core m / Y-series). Each frame of the interface, the live data and the engine all
      share those threads: the Core m3-6Y30 (2 cores, 4 threads, 0.9 GHz) is the reference Light PC.
    - ram: under 6 GB (a 4 GB PC): WebView2 alone takes 0.5-1 GB with StellarHub open.
    - gpu: no graphics acceleration (only a basic or virtual display adapter, or the page drawn in software): every
      blur, glow and animated frame is drawn by the processor.
  A strain ("mid") keeps it from Full; four of them make it Light too:
    - cpu: fewer than 8 threads, or fewer than 12 under 1.8 GHz base (older U-series laptops), or a low-power family.
    - ram: under 12 GB (8 GB).
    - gpu: integrated graphics, or a dedicated card with under 2 GB of memory (entry level: GT 710, MX110).
    - disk: the system disk is a hard disk (HDD): the first visits read slowly.
    - vm: a virtual machine (its graphics are usually emulated).
    - screen: integrated (or no) graphics driving many pixels a second: over 5 megapixels at 60 Hz (a 4K screen;
      1440p at 144 Hz; 1080p over 150 Hz).
  Full: no limit and no strain. Balanced: the rest.
A fact that is not known (no pc_info yet, a virtual disk) counts as neither.

sig: the hardware itself (threads, memory, graphics, disk, virtual machine), not the screen: when it differs from the
saved one the PC changed (or the settings came from another PC) and the page evaluates again; plugging in another
monitor is not "new hardware". Nor is the page drawing in software for a session (render "soft": the browser's graphics
process crashed, a driver being installed): the signature has the graphics pc_info found, the tier has the soft one. A
part that is not known yet is "?" (the first start of a new install, before pc_info is measured: graphics, its memory,
the disk, virtual or not), so the page can tell "now known" from "changed" (js/pcfit.js sigCompare)."""
import json
import os
import re
import time

import psutil

EXPORTS = {"assess"}
GB = 1024 ** 3

LOW_POWER = re.compile(r"\b(atom|celeron|pentium|athlon|core\s*m\b|core\(tm\)\s*m\d|m[357]-\d|\d{4,5}y\d*\b|[ntz]\d{3,4}\b)",
                       re.I)
# a strain of the screen: megapixels drawn per 60 Hz frame (w * h * hz / 60) above this on integrated graphics
SCREEN_MP = 5.0


def _num(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v == v and v > 0 else None


def _row(comp, label):
    for r in (comp or {}).get("rows") or []:
        if isinstance(r, (list, tuple)) and len(r) == 2 and r[0] == label:
            return r[1]
    return None


def _comp(info, cid):
    return next((c for c in (info or {}).get("components") or [] if isinstance(c, dict) and c.get("id") == cid), None)


def _text(v):
    """A row's value as text: plain, or the {"tr", "kw"} pc_info saves (its first number)."""
    if isinstance(v, dict):
        for x in (v.get("kw") or {}).values():
            if isinstance(x, dict) and "num" in x:
                return str(x["num"])
            if isinstance(x, (int, float)):
                return str(x)
        return ""
    return "" if v is None else str(v)


def _ghz_from(name, info_ghz, max_mhz):
    """The base clock: the one in an Intel name ("CPU @ 0.90GHz": what the maker sells it as), else the one pc_info saved
    (Win32_Processor.MaxClockSpeed), else Windows' own (psutil: CallNtPowerInformation)."""
    m = re.search(r"@\s*([\d.]+)\s*GHz", name or "", re.I)
    if m and _num(m.group(1)):
        return round(float(m.group(1)), 2)
    if info_ghz:
        return round(info_ghz, 2)
    return round(max_mhz / 1000, 2) if max_mhz else None


def _gpu(info):
    """The graphics pc_info found: ('discrete' | 'integrated' | 'soft' | None, VRAM in GB or None, name)."""
    from .telemetry import gpu_kind
    g = _comp(info, "gpu")
    if not g or not g.get("title"):
        return None, None, ""
    name = _text(g.get("title"))
    kind = gpu_kind(name)
    if kind == "virtual":
        return "soft", None, name
    vram = _num(g.get("vram"))
    return kind, vram, name


def _disk(info):
    """'SSD' | 'HDD' | None: the system disk's media type as pc_info saved it ("SSD NVMe", "HDD SATA", "Unspecified SD")."""
    t = _text(_row(_comp(info, "ssd"), "Type")).upper()
    if re.search(r"\b(SSD|SCM)\b", t) or "NVME" in t:
        return "SSD"
    if re.search(r"\bHDD\b", t):
        return "HDD"
    return None


def _screen():
    """The main display: (width, height, refresh rate) or None."""
    try:
        from .system import displays
        ds = displays()
    except Exception:
        return None
    d = next((x for x in ds if x.get("primary")), ds[0] if ds else None)
    if not d or not d.get("w") or not d.get("h"):
        return None
    hz = d.get("hz") or 60
    return {"w": int(d["w"]), "h": int(d["h"]), "hz": int(hz) if 1 < hz < 1000 else 60}


def _info():
    """What pc_info measured (raw, language-neutral), without measuring anything: the copy in memory, else the saved file."""
    from . import fakepc, system
    if fakepc.active():
        return fakepc.pc_info()
    if system._mem:
        return system._mem
    try:
        with open(system._CACHE, encoding="utf-8") as fh:
            d = json.load(fh)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def _live():
    """This PC's own numbers, from Windows directly (each well under a millisecond)."""
    out = {"threads": os.cpu_count(), "cores": None, "mhz": None, "ram": None, "battery": None, "cpu": ""}
    try:
        out["cores"] = psutil.cpu_count(logical=False)
    except Exception:
        pass
    try:
        f = psutil.cpu_freq()
        out["mhz"] = (f.max or None) if f else None
    except Exception:
        pass
    try:
        out["ram"] = round(psutil.virtual_memory().total / GB, 1)
    except Exception:
        pass
    try:
        out["battery"] = psutil.sensors_battery() is not None
    except Exception:
        pass
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
            out["cpu"] = str(winreg.QueryValueEx(k, "ProcessorNameString")[0]).strip()
    except OSError:
        pass
    except ImportError:     # macOS / Linux: the platform layer's processor name (sysctl / /proc/cpuinfo)
        try:
            from .. import platform
            name = platform.get("hwinfo").cpu_name()
            if name:
                out["cpu"] = str(name).strip()
        except Exception:  # noqa: BLE001
            pass
    return out


def facts(info=None, live=None, screen=None, render=None):
    """The facts the tier is made from. info: pc_info's raw dict; live: _live()'s (None for a test copy posing as
    another PC: then everything comes from info, which describes that PC); screen: _screen()'s (None: unknown)."""
    info = info or {}
    live = dict(live or {})
    cpu = _comp(info, "cpu") or {}
    if not _num(live.get("threads")):
        live["threads"] = _num(_text(_row(cpu, "Threads")))
    if not _num(live.get("cores")):
        live["cores"] = _num(_text(_row(cpu, "Cores")))
    if not _num(live.get("ram")):
        m = re.match(r"\s*(\d+(?:\.\d+)?)\s*GB", _text((_comp(info, "ram") or {}).get("title")))
        live["ram"] = float(m.group(1)) if m else None
    if live.get("battery") is None:
        live["battery"] = _comp(info, "battery") is not None
    name = live.get("cpu") or _text(cpu.get("title"))
    hw, vram, gname = _gpu(info)
    kind = "soft" if render == "soft" else hw
    threads = int(live["threads"]) if _num(live.get("threads")) else None
    cores = int(live["cores"]) if _num(live.get("cores")) else None
    return {"threads": threads, "cores": cores or threads, "ghz": _ghz_from(name, _num(_text(_row(cpu, "Base clock"))), _num(live.get("mhz"))),
            "cpu": name, "ram": _num(live.get("ram")), "gpu": kind, "vram": vram, "gpuName": gname,
            "disk": _disk(info), "vm": info.get("type") == "virtual", "battery": bool(live.get("battery")),
            "screen": screen, "gpuHw": hw, "known": bool(info.get("components"))}


def classify(f):
    """{"tier", "facts": [{"id", "limit": "weak" | "mid" | None, ...the numbers the page writes the line with}]}.
    The rules are in this file's docstring."""
    f = f or {}
    weak, mid, out = set(), set(), []
    th, ghz, name = f.get("threads"), f.get("ghz"), f.get("cpu") or ""
    low = bool(LOW_POWER.search(name))
    if th:
        if th <= 2 or (th <= 4 and ((ghz is not None and ghz < 2.0) or low)):
            weak.add("cpu")
        elif th < 8 or (th < 12 and ghz is not None and ghz < 1.8) or low:
            mid.add("cpu")
    ram = f.get("ram")
    if ram:
        if ram < 6:
            weak.add("ram")
        elif ram < 12:
            mid.add("ram")
    gpu, vram = f.get("gpu"), f.get("vram")
    if gpu == "soft":
        weak.add("gpu")
    elif gpu == "integrated" or (gpu == "discrete" and vram is not None and vram < 2):
        mid.add("gpu")
    if f.get("disk") == "HDD":
        mid.add("disk")
    if f.get("vm"):
        mid.add("vm")
    sc = f.get("screen")
    mp = None
    if sc and sc.get("w") and sc.get("h"):
        mp = sc["w"] * sc["h"] * max(60, min(sc.get("hz") or 60, 360)) / 60 / 1e6
        if gpu in ("integrated", "soft") and mp > SCREEN_MP:
            mid.add("screen")
    tier = "light" if weak or len(mid) >= 4 else "full" if not mid else "balanced"
    lim = lambda k: "weak" if k in weak else "mid" if k in mid else None
    if th:
        out.append({"id": "cpu", "limit": lim("cpu"), "cores": f.get("cores") or th, "threads": th, "ghz": ghz})
    if ram:
        out.append({"id": "ram", "limit": lim("ram"), "gb": int(round(ram))})
    if gpu:
        out.append({"id": "gpu", "limit": lim("gpu"), "kind": gpu, "vram": vram})
    if f.get("disk"):
        out.append({"id": "disk", "limit": lim("disk"), "kind": f["disk"]})
    if f.get("vm"):
        out.append({"id": "vm", "limit": "mid"})
    if "screen" in mid:
        out.append({"id": "screen", "limit": "mid", "w": sc["w"], "h": sc["h"], "hz": sc.get("hz") or 60})
    return {"tier": tier, "facts": out}


def signature(f):
    """The hardware, in a few characters (see the docstring): the same PC gives the same one at every start."""
    f = f or {}
    ram, known = f.get("ram"), f.get("known", True)
    gpu = f.get("gpuHw", f.get("gpu")) if known else None
    return "|".join(str(x) for x in (f.get("threads") or "?", int(round(ram)) if ram else "?", gpu or "?",
                                     (int(round(f["vram"])) if f.get("vram") else 0) if gpu else "?", f.get("disk") or "?",
                                     ("vm" if f.get("vm") else "pc") if known else "?"))


def assess(hints=None):
    """The tier of this PC and why (see the docstring). A few milliseconds; nothing is measured, nothing written."""
    t0 = time.perf_counter()
    hints = hints if isinstance(hints, dict) else {}
    render = "soft" if hints.get("render") == "soft" else None
    from . import fakepc
    f = facts(_info(), None if fakepc.active() else _live(), _screen(), render)
    r = classify(f)
    r["sig"] = signature(f)
    r["ms"] = round((time.perf_counter() - t0) * 1000, 1)
    return r
