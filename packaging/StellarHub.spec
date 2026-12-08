# PyInstaller recipe for StellarHub.exe. Run it through packaging/build.ps1, which prepares the assets first.
#
# Choices that keep the installed app as fast as running from source:
#   * one folder (onedir), not one file: a onefile exe unpacks the whole runtime to %TEMP% on every launch,
#     onedir starts straight from Program Files.
#   * no UPX: compressed DLLs must be unpacked in memory on every start, and packed executables are a classic
#     antivirus false-positive trigger (which also makes Defender scan them longer).
#   * a clean build environment (.buildenv) with pinned versions, so only what StellarHub imports ships.
#   * the bootloader (the stub every PyInstaller program starts with) is compiled from source in release builds
#     (packaging/build.ps1, packaging/check_bootloader.py): the prebuilt one is byte-identical in thousands of other
#     programs, some of them malware, and antivirus machine-learning models match on it.
#   * everything else in _internal, so the install folder holds just StellarHub.exe and that one folder.
#   * the Python code (PYZ) in StellarHub.pkg next to StellarHub.exe, not appended to it (append_pkg=False). Windows
#     runs a new program only once the antivirus has scanned it, and it scanned the 5 MB exe with the archive inside
#     for 9-16 s before any of StellarHub could start (Kaspersky, fresh unzip of the portable); a 0.4 MB exe starts
#     in 0.2 s and the archive is read like any data file. The bootloader marks itself for this, so it still differs
#     from the stock one.
#   * only what runs: no UCRT forwarders (Windows 10+ always uses its own), no bz2/lzma (nothing unpacks such files;
#     shutil and zipfile do without them), and of the translations only the one-file dictionaries the app reads.
import os
import sys

from PyInstaller.utils.hooks import collect_submodules

ROOT = os.path.dirname(SPECPATH)  # noqa: F821  (SPECPATH is provided by PyInstaller)
ASSETS = os.path.join(ROOT, "build", "assets")

# the page reads each language in one request: make the merged dictionaries before the UI folder is collected
sys.path.insert(0, ROOT)
from stellarhub import i18n as _i18n  # noqa: E402
_i18n.build_bundles(os.path.join(ROOT, "stellarhub", "ui", "i18n"))
# only the bundles ship (_ships below): a language without one would open in English, so the build stops instead
_missing = [f"{c}{x}" for c in _i18n.CODES[1:] for x in (".json", ".py.json")
            if not os.path.isfile(os.path.join(ROOT, "stellarhub", "ui", "i18n", "_bundle", c + x))]
if _missing:
    raise SystemExit("translation bundles missing (stellarhub/i18n.py build_bundles): " + ", ".join(_missing))

a = Analysis(  # noqa: F821
    [os.path.join(ROOT, "run.py")],
    pathex=[ROOT],
    datas=[
        (os.path.join(ROOT, "stellarhub", "ui"), os.path.join("stellarhub", "ui")),
        (os.path.join(ASSETS, "project_stats.json"), "stellarhub"),
        # LibreHardwareMonitorLib 0.9.6 (MPL-2.0) and the four .NET Framework helpers it needs (MIT), loaded only when
        # PawnIO is installed and StellarHub runs as administrator (engine/lhm.py); their licenses and NOTICE.txt with
        # them. 1.5 MB. Data files, not binaries: nothing of Python's links to them, .NET loads them from this folder.
        (os.path.join(ROOT, "stellarhub", "vendor", "lhm"), os.path.join("stellarhub", "vendor", "lhm")),
    ],
    # engine modules are loaded by name when the UI first asks for them, and so are the platform interfaces (4.0.0:
    # stellarhub.platform.get("paths") imports stellarhub.platform.windows.paths)
    hiddenimports=collect_submodules("stellarhub.engine") + collect_submodules("stellarhub.platform.windows")
    + ["pystray._win32"],
    excludes=["tkinter", "_tkinter", "test", "idlelib", "lib2to3", "pydoc_data", "ensurepip", "venv",
              "turtledemo", "PIL.ImageTk", "PIL.ImageQt", "webview.platforms.qt", "webview.platforms.gtk",
              "webview.platforms.cocoa", "webview.platforms.android", "webview.platforms.cef",
              # nothing at runtime imports these (setuptools/distutils only get in through cffi's build helpers);
              # less to ship, less for Defender to scan on the first run
              "setuptools", "pkg_resources", "pydoc", "doctest", "unittest",
              "xmlrpc", "ftplib", "curses", "_pyrepl", "asyncio", "pdb",
              # Pillow's AVIF codec (7.9 MB): the app icons come as PNG/ICO/WebP, never AVIF (WebP is kept)
              "PIL._avif", "PIL.AvifImagePlugin",
              # bz2 / lzma: shutil (imported at every start) loaded both .pyd before main; no file StellarHub opens
              # is compressed that way (its zips are deflate)
              "bz2", "_bz2", "lzma", "_lzma"],
    noarchive=False,
)


def _ships(dest):
    """False for what the frozen app never opens: the UCRT forwarders a CI Python brings along (Windows 10 and 11 use
    the system's Universal CRT even when a copy sits next to the program; 43 files), and the translations area by
    area (the page and the engine read ui/i18n/_bundle/<lang>.json, one file per language; i18n.set_language)."""
    d = dest.replace("\\", "/").lower()
    name = d.rsplit("/", 1)[-1]
    if "/" not in d and (name.startswith("api-ms-win-") or name == "ucrtbase.dll"):
        return False
    if d.startswith("stellarhub/ui/i18n/") and not d.startswith("stellarhub/ui/i18n/_bundle/"):
        return False
    return True


a.binaries = [e for e in a.binaries if _ships(e[0])]
a.datas = [e for e in a.datas if _ships(e[0])]
pyz = PYZ(a.pure)  # noqa: F821

exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="StellarHub",
    icon=os.path.join(ASSETS, "StellarHub.ico"),
    version=os.path.join(ASSETS, "version_info.txt"),  # CompanyName, FileDescription, ProductName... (make_assets.py)
    manifest=os.path.join(SPECPATH, "StellarHub.manifest"),  # asInvoker, supportedOS, dpiAware (see the file)
    console=False,
    disable_windowed_traceback=True,  # a failing worker process must not pop up a raw Python error dialog
    upx=False,
    uac_admin=False,  # starts as a normal user; administrator mode is the user's choice inside the app
    append_pkg=False,  # the code in StellarHub.pkg beside the exe: see the notes at the top
)
coll = COLLECT(  # noqa: F821
    exe,
    a.binaries,
    a.datas,
    upx=False,
    name="StellarHub",
)
