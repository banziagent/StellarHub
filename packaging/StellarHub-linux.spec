# PyInstaller recipe for StellarHub on Linux (x86_64). Run it through packaging/build_linux.sh, which prepares the
# assets first and then makes the AppImage and the .deb from the folder this produces (build/dist-linux/StellarHub).
#
# The same choices as packaging/StellarHub.spec (Windows): one folder, no UPX, only the merged translation bundles.
# What differs: pywebview's Qt backend (PySide6 + QtWebEngine, the same Chromium as WebView2: decision D1) instead of
# WinForms/WebView2, so the Windows backends, pythonnet and the LibreHardwareMonitor files (vendor/lhm) stay out; the
# platform layer's Linux and shared POSIX modules are imported by name. QtWebEngine (QtWebEngineProcess, its .pak
# resources, ICU data and locales) comes in through PyInstaller's PySide6 hooks: most of the size is Chromium. The Qt
# modules nothing here uses stay out (3D, charts, multimedia, SQL, Bluetooth...). Built on Ubuntu 22.04 (glibc 2.35)
# so it runs on distributions as old as that.
import os
import sys

from PyInstaller.utils.hooks import collect_submodules

ROOT = os.path.dirname(SPECPATH)  # noqa: F821  (SPECPATH is provided by PyInstaller)
ASSETS = os.path.join(ROOT, "build", "assets")

sys.path.insert(0, ROOT)
from stellarhub import i18n as _i18n  # noqa: E402
_i18n.build_bundles(os.path.join(ROOT, "stellarhub", "ui", "i18n"))
_missing = [f"{c}{x}" for c in _i18n.CODES[1:] for x in (".json", ".py.json")
            if not os.path.isfile(os.path.join(ROOT, "stellarhub", "ui", "i18n", "_bundle", c + x))]
if _missing:
    raise SystemExit("translation bundles missing (stellarhub/i18n.py build_bundles): " + ", ".join(_missing))

_UNUSED_QT = ["Qt3DAnimation", "Qt3DCore", "Qt3DExtras", "Qt3DInput", "Qt3DLogic", "Qt3DRender", "QtBluetooth",
              "QtCharts", "QtDataVisualization", "QtDesigner", "QtGraphs", "QtGraphsWidgets", "QtHelp", "QtHttpServer",
              "QtLocation", "QtMultimedia", "QtMultimediaWidgets", "QtNfc", "QtQuick3D", "QtRemoteObjects", "QtScxml",
              "QtSensors", "QtSerialBus", "QtSerialPort", "QtSpatialAudio", "QtSql", "QtStateMachine", "QtTest",
              "QtTextToSpeech", "QtUiTools", "QtAxContainer"]

a = Analysis(  # noqa: F821
    [os.path.join(ROOT, "run.py")],
    pathex=[ROOT],
    datas=[
        (os.path.join(ROOT, "stellarhub", "ui"), os.path.join("stellarhub", "ui")),
        (os.path.join(ASSETS, "project_stats.json"), "stellarhub"),
    ],
    hiddenimports=collect_submodules("stellarhub.engine") + collect_submodules("stellarhub.platform.linux")
    + collect_submodules("stellarhub.platform.posix") + ["webview.platforms.qt", "qtpy"],
    excludes=["tkinter", "_tkinter", "test", "idlelib", "lib2to3", "pydoc_data", "ensurepip", "venv", "turtledemo",
              "PIL.ImageTk", "PIL.ImageQt", "webview.platforms.winforms", "webview.platforms.edgechromium",
              "webview.platforms.mshtml", "webview.platforms.cocoa", "webview.platforms.gtk", "webview.platforms.android",
              "webview.platforms.cef", "clr", "clr_loader", "pythonnet", "pystray", "PyQt5", "PyQt6", "gi", "objc",
              "AppKit", "Foundation", "WebKit", "Quartz", "PyObjCTools", "CoreWLAN", "setuptools", "pkg_resources",
              "PIL._avif", "PIL.AvifImagePlugin"] + ["PySide6." + m for m in _UNUSED_QT],
    noarchive=False,
)


def _ships(dest):
    """Of the translations only the one-file dictionaries the app reads (ui/i18n/_bundle)."""
    d = dest.replace("\\", "/").lower()
    return not (d.startswith("stellarhub/ui/i18n/") and not d.startswith("stellarhub/ui/i18n/_bundle/"))


a.datas = [e for e in a.datas if _ships(e[0])]

# The C++ runtime stays the system's, like glibc: the system's graphics drivers (Mesa) are loaded into this process and
# a newer distribution's are built against its newer libstdc++; with Ubuntu 22.04's copy loaded first they fail to load
# ("Could not initialize GLX" on Ubuntu 24.04). Every distribution newer than the build's has a newer, compatible one.
_SYSTEM_RUNTIME = ("libstdc++.so", "libgcc_s.so")
a.binaries = [b for b in a.binaries if not os.path.basename(b[0]).startswith(_SYSTEM_RUNTIME)]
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
    strip=False,
)
coll = COLLECT(exe, a.binaries, a.datas, upx=False, name="StellarHub")  # noqa: F821
