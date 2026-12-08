# PyInstaller recipe for StellarHub.app (macOS, Apple Silicon: decision D4). Run it through packaging/build_macos.sh,
# which prepares the assets first and then signs, zips and makes the .dmg.
#
# The same choices as packaging/StellarHub.spec (Windows): one folder inside the bundle (Contents/MacOS +
# Frameworks + Resources), no UPX, only the merged translation bundles. What differs: pywebview's Cocoa backend
# (WKWebView, through pyobjc) instead of WinForms/WebView2, so the Windows backends, pythonnet and the LibreHardwareMonitor
# files (vendor/lhm) stay out; the platform layer's macOS and shared POSIX modules are imported by name.
#
# Code signing: ad hoc by default (what every app needs to run on Apple Silicon). With STELLARHUB_MACOS_IDENTITY set
# ("Developer ID Application: ..."; build_macos.sh does it only when the signing secrets exist, decision D2) PyInstaller
# signs every binary and the bundle with it, with the hardened runtime and packaging/macos/entitlements.plist.
import os
import sys

from PyInstaller.utils.hooks import collect_submodules

ROOT = os.path.dirname(SPECPATH)  # noqa: F821  (SPECPATH is provided by PyInstaller)
ASSETS = os.path.join(ROOT, "build", "assets")

sys.path.insert(0, ROOT)
from stellarhub import VERSION, i18n as _i18n  # noqa: E402
_i18n.build_bundles(os.path.join(ROOT, "stellarhub", "ui", "i18n"))
_missing = [f"{c}{x}" for c in _i18n.CODES[1:] for x in (".json", ".py.json")
            if not os.path.isfile(os.path.join(ROOT, "stellarhub", "ui", "i18n", "_bundle", c + x))]
if _missing:
    raise SystemExit("translation bundles missing (stellarhub/i18n.py build_bundles): " + ", ".join(_missing))

IDENTITY = os.environ.get("STELLARHUB_MACOS_IDENTITY") or None
ENTITLEMENTS = os.path.join(SPECPATH, "macos", "entitlements.plist") if IDENTITY else None  # noqa: F821

a = Analysis(  # noqa: F821
    [os.path.join(ROOT, "run.py")],
    pathex=[ROOT],
    datas=[
        (os.path.join(ROOT, "stellarhub", "ui"), os.path.join("stellarhub", "ui")),
        (os.path.join(ASSETS, "project_stats.json"), "stellarhub"),
    ],
    hiddenimports=collect_submodules("stellarhub.engine") + collect_submodules("stellarhub.platform.macos")
    + collect_submodules("stellarhub.platform.posix") + ["webview.platforms.cocoa"],
    excludes=["tkinter", "_tkinter", "test", "idlelib", "lib2to3", "pydoc_data", "ensurepip", "venv", "turtledemo",
              "PIL.ImageTk", "PIL.ImageQt", "webview.platforms.winforms", "webview.platforms.edgechromium",
              "webview.platforms.mshtml", "webview.platforms.qt", "webview.platforms.gtk", "webview.platforms.android",
              "webview.platforms.cef", "clr", "clr_loader", "pythonnet", "pystray", "PySide6", "PyQt5", "PyQt6",
              "qtpy", "gi", "setuptools", "pkg_resources", "PIL._avif", "PIL.AvifImagePlugin"],
    noarchive=False,
)


def _ships(dest):
    """Of the translations only the one-file dictionaries the app reads (ui/i18n/_bundle)."""
    d = dest.replace("\\", "/").lower()
    return not (d.startswith("stellarhub/ui/i18n/") and not d.startswith("stellarhub/ui/i18n/_bundle/"))


a.datas = [e for e in a.datas if _ships(e[0])]
pyz = PYZ(a.pure)  # noqa: F821

exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="StellarHub",
    console=False,
    disable_windowed_traceback=True,
    upx=False,
    argv_emulation=False,
    target_arch="arm64",
    codesign_identity=IDENTITY,
    entitlements_file=ENTITLEMENTS,
)
coll = COLLECT(exe, a.binaries, a.datas, upx=False, name="StellarHub")  # noqa: F821
app = BUNDLE(  # noqa: F821
    coll,
    name="StellarHub.app",
    icon=os.path.join(ASSETS, "StellarHub.icns"),
    bundle_identifier="io.github.estebanarosemena.stellarhub",
    version=VERSION,
    codesign_identity=IDENTITY,
    entitlements_file=ENTITLEMENTS,
    info_plist={
        "CFBundleName": "StellarHub",
        "CFBundleDisplayName": "StellarHub",
        "CFBundleShortVersionString": VERSION,
        "CFBundleVersion": VERSION,
        "LSMinimumSystemVersion": "13.0",
        "LSApplicationCategoryType": "public.app-category.utilities",
        "LSUIElement": False,
        "NSHighResolutionCapable": True,
        "NSRequiresAquaSystemAppearance": False,
        "NSHumanReadableCopyright": "Esteban Arosemena. GNU GPL v3.",
        # the window and the engine talk over a port on this Mac (the single instance, the interface's own server)
        "NSLocalNetworkUsageDescription": "StellarHub's window talks to its engine through a port on this Mac.",
    },
)
