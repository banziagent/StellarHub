"""Everything that happens before the window exists: the command-line modes (installer, updater, uninstaller), the
start screen, waiting for the previous copy, administrator relaunch, the single-instance lock, the staged update and
the WebView2 check, plus the pieces that prepare the window (UI cache, port, prefetch). Heavy modules are imported
inside the functions that need them: launch time depends on it.

macOS and Linux (4.0.0): the steps that only exist on Windows (the start screen, administrator mode, the staged
update, the WebView2 runtime, .NET's SystemEvents, WebView2's own switches and request filter) return at once without
doing anything; what decides is the window interface (windows_desktop()) or a capability (platform/caps.py)."""
import ctypes
import hashlib
import os
import shutil
import sys
import threading
import time
from pathlib import Path

from . import VERSION, autostart, config, elevation, instance, paths, settings
from .i18n import tr
from .log import fatal, log_to_file, phase
from .platform import caps

UI_PORT = 47822  # the interface's local web server. pywebview's default (42001) is shared by every pywebview app
WV2 = r"Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"


def windows_desktop():
    """True where the main window is WebView2 inside a WinForms form (Windows: the window interface's GUI is
    edgechromium). The start screen (a Win32 window), the WebView2 runtime check, .NET's SystemEvents, WebView2's
    browser switches and its request filter exist only there; elsewhere those steps do nothing."""
    from .platform import get
    return get("window").GUI == "edgechromium"


# ---------------------------------------------------------------- command-line modes
def run_command(argv):
    """The modes that do their job and exit instead of opening the app. True when one was handled."""
    if any(a.startswith("--multiprocessing") for a in argv[1:]):
        return True  # a worker process that freeze_support() did not catch: never boot the app from it
    if "--quit" in argv:
        instance.quit_running()
    elif "--uninstall-cleanup" in argv:
        uninstall_cleanup()
    elif "--warm" in argv:
        log_to_file()
        warm()
    elif "--setup" in argv:
        cli_setup(argv[argv.index("--setup") + 1:])
    elif "--admin-task" in argv:
        on = argv[argv.index("--admin-task") + 1:][:1] == ["on"]
        elevation.ensure_admin_task() if on else elevation.delete_admin_task()
    elif "--self-update" in argv:  # the updater (see engine/selfupdate.py): no window, never a second app
        log_to_file()
        from .engine import selfupdate
        selfupdate.run_updater()
    elif "--finish-update" in argv:  # a new portable copy putting itself in place (engine/selfupdate.py)
        from .engine import selfupdate
        i = argv.index("--finish-update")
        selfupdate.finish_update(argv[i + 1], argv[i + 2] if len(argv) > i + 2 else "0")
    elif "--update-task" in argv:  # the installer, as administrator
        from .engine import selfupdate
        on = argv[argv.index("--update-task") + 1:][:1] == ["on"]
        selfupdate.ensure_task() if on else selfupdate.delete_task()
    elif "--restore-profile" in argv:  # RunOnce at sign-in: a profile left on puts Windows back, no window (3.0.0)
        log_to_file()
        from .engine import profiles
        profiles.restore_left_over(headless=True)
    else:
        return False
    return True


# ---------------------------------------------------------------- how this start goes
class Launch:
    """What the command line and the environment say about this start."""

    def __init__(self, argv):
        self.hidden = "--tray" in argv
        if "--from-task" in argv and os.path.exists(elevation.START_HIDDEN):
            self.hidden = True
        self.handoff = "--wait-pid" in argv or "--from-task" in argv  # a copy the previous one is handing over to
        self.splash = not self.hidden and os.environ.get("STELLARHUB_NO_SPLASH") != "1" and windows_desktop()
        self.debug = "--debug" in argv
        self.splash_later = False  # another copy had its start screen up: this one shows its own once it starts


def prepare():
    """Log, language and the file migrations: the first things the main start does. Returns the Launch."""
    log_to_file()
    phase("main")
    if config.FROZEN:
        settings.migrate_store_python_data()
    from . import i18n
    i18n.set_language(os.environ.get("STELLARHUB_LANG") or settings.read().get("language"))
    return Launch(sys.argv)


def elevate_early(launch):
    """Always open as administrator, decided before the start screen and the heavy imports (elevation.elevate_early).
    Never fails the start: an error just leaves the decision to acquire(). True when this copy must exit. (Nothing to
    decide where administrator mode does not exist: caps admin.)"""
    if launch.handoff or not caps.has("admin"):
        return False
    try:
        return elevation.elevate_early()
    except Exception as e:  # noqa: BLE001
        print("[start] early elevation:", e, flush=True)
        elevation._early.clear()
        return False


def show_splash(launch):
    """The start screen comes first, before anything that can wait (StellarHub opens with it, like FL Studio).
    Never two at once: when another copy is starting with its start screen up (StellarHub opened twice), this one
    waits without its own (acquire shows it if this copy does start); a copy handing its start screen over to this one
    (administrator relaunch, update) gives it its card (splash.py)."""
    if launch.splash:
        try:
            from . import splash
            if splash.other_starting():
                launch.splash_later = True
                phase("splash deferred: another copy is starting")
                return
            splash.show()
            if launch.handoff or elevation.wants_elevation():
                splash.status(tr("Opening as administrator…"))
        except Exception as e:
            print("splash:", e)
            launch.splash = False
    phase("splash shown" if launch.splash else "no splash")


def acquire(launch):
    """Waits for the previous copy, relaunches elevated if the user chose that, and takes the single-instance lock
    (or hands over to the running copy). True when this copy must go on starting."""
    instance.wait_for_previous()
    claimed = False
    if not launch.handoff and instance.mutex_exists():  # already running (even elevated): show it, or take over if stuck
        if not instance.take_over_running_copy():
            return False
        claimed = True
    if not claimed:
        if caps.has("admin") and elevation.elevate_on_start():
            return False
        if not instance.claim_single_instance(10 if launch.handoff else 0) and not instance.take_over_running_copy():
            return False
    if launch.splash_later:
        try:
            from . import splash
            splash.show()
        except Exception as e:
            print("splash:", e)
            launch.splash = False
    phase("single-instance claimed")
    return True


def start_background_work(launch):
    """Work the window does not wait for: the prefetch, the housekeeping that follows an install or update. Returns
    False when a staged update took over (the installer opens StellarHub again, updated)."""
    start_prefetch()
    try:
        os.remove(elevation.START_HIDDEN)
    except OSError:
        pass
    if not launch.hidden and install_staged_update(launch.splash):
        return False
    if not config.ISOLATED:  # a test copy never takes over the user's "open with Windows" entry or administrator task
        threading.Thread(target=autostart.sync, daemon=True).start()
    if config.PORTABLE and caps.has("selfUpdate"):
        from .engine import selfupdate
        threading.Thread(target=selfupdate.cleanup_after_update, daemon=True).start()
    if not caps.has("admin"):
        return True  # (macOS, Linux: no administrator task, no taskbar identity of Windows')
    if config.is_admin() and not config.ISOLATED:
        # an all-users install makes its task again if it is missing; leftovers of earlier versions (an unsafe task,
        # an update task made the old way) are looked for once per version, not at every start (admin_maintenance)
        threading.Thread(target=elevation.admin_maintenance, daemon=True).start()
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(config.APP_ID)
    except Exception:
        pass
    return True


def warm():
    """--warm (the installer, once the files are in place, with its progress window up): loads every DLL of the
    program once. The first time Windows runs a new file, Defender / SmartScreen scan it, and that can take 15-20 s
    on the first start of a fresh install or update, with nothing on screen. Paying it here, while the installer
    shows its progress, makes the first real start as fast as any other. Every other file is read once too: the
    code archive (StellarHub.pkg), the standard library (base_library.zip) and the interface's files, which the start
    opens right after (an antivirus that looks at a file when a new program first opens it does that here)."""
    t0 = time.monotonic()
    k32 = ctypes.windll.kernel32
    k32.LoadLibraryExW.restype = ctypes.c_void_p
    n = m = 0
    # the exe's folder (StellarHub.pkg is there); from source, the package (never the repository's .git or venvs)
    top = paths.program_dir() if config.FROZEN else os.path.join(config.base_dir(), "stellarhub")
    for root, dirs, files in os.walk(top):
        if root == top:  # a portable copy's settings and downloaded update are not the program
            dirs[:] = [d for d in dirs if d.lower() not in ("data", "update")]
        for f in files:
            path = os.path.join(root, f)
            if f.lower().endswith((".dll", ".pyd")):
                h = k32.LoadLibraryExW(path, None, 0x1)  # DONT_RESOLVE_DLL_REFERENCES: mapped (and scanned), not run
                if h:
                    k32.FreeLibrary(ctypes.c_void_p(h))
                n += 1
            else:
                try:
                    with open(path, "rb") as fh:
                        while fh.read(1 << 20):
                            pass
                    m += 1
                except OSError:
                    pass
    print(f"[warm] {n} libraries and {m} other files in {time.monotonic() - t0:.1f} s", flush=True)


def cli_setup(pairs):
    """--setup key=value ...: the choices made in the installer, written to this user's settings.
    The installer runs it as the user who installs (not elevated), so it lands in their profile.
    Only the keys in settings.SETUP_KEYS are accepted; anything else is ignored."""
    changes = settings.parse_setup(pairs)
    if not changes or not settings.apply_setup(changes):
        return
    if "startWithWindows" in changes:
        try:
            autostart.write(changes["startWithWindows"])
        except OSError:
            pass


def uninstall_cleanup():
    """--uninstall-cleanup: removes what StellarHub registered in Windows outside its own folder."""
    # only the tasks that start THIS copy: another install of StellarHub on the PC (a per-user one next to an
    # all-users one, a test copy) keeps its own
    try:
        from . import schtask
        for name in (elevation.ADMIN_TASK, *elevation.LEGACY_ADMIN_TASKS):
            if elevation.task_opens_this_copy(name):
                schtask.delete(name)
    except Exception:
        pass
    try:
        from .engine import selfupdate
        if selfupdate._task_exists():
            selfupdate.delete_task()
    except Exception:
        pass
    autostart.remove_if_ours()




def webview2_present():
    """Microsoft's documented check for the WebView2 runtime. The installer adds it when missing; the portable
    version can't, so it says what to do instead of failing without a word. (True where the window is not WebView2.)"""
    if not windows_desktop():
        return True
    import winreg
    for hive, key in ((winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\WOW6432Node\\" + WV2), (winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\" + WV2),
                      (winreg.HKEY_CURRENT_USER, "SOFTWARE\\" + WV2)):
        try:
            with winreg.OpenKey(hive, key) as k:
                v = winreg.QueryValueEx(k, "pv")[0]
                if v and v != "0.0.0.0":
                    return True
        except OSError:
            continue
    return False


def no_webview2():
    msg = tr("StellarHub needs the Microsoft Edge WebView2 Runtime, and this PC doesn't have it. Download it from Microsoft now?")
    if ctypes.windll.user32.MessageBoxW(None, msg, "StellarHub", 0x04 | 0x30) == 6:  # Yes/No with a warning icon; IDYES
        import webbrowser
        webbrowser.open("https://go.microsoft.com/fwlink/p/?LinkId=2124703")


def install_staged_update(splash_on):
    """A version with new features (x.Y.0) downloaded in the background is installed here, at the start, before
    the window: the start screen says "Updating to…" and StellarHub opens again already updated. Never with
    "Install new features automatically" off, and never blocks the start if anything is off."""
    if not config.FROZEN or config.ISOLATED and not paths.env("STELLARHUB_UPDATE_URL") or not caps.has("selfUpdate"):
        return False
    try:
        from .engine import selfupdate
        ver = selfupdate.staged()
        if not ver:
            return False
        try:
            prefs = settings.load_strict()
        except OSError as e:  # unreadable for now: the choice is unknown, so nothing is installed and nothing is said
            print("staged update: the settings can't be read right now:", e)
            return False
        if prefs.get("autoUpdateFeatures") is False or prefs.get("skipVersion") == ver:
            return False  # off, or the user chose to skip this version after it was downloaded
        say = None
        if splash_on:
            from . import splash
            say = splash.status
        if not selfupdate.apply_staged_at_start(say=say):
            if say:
                say("")
            return False
        # the start screen stays up ("Installing the update…") until this process exits: the updater puts up the
        # same card right away, and then the installer's own progress window
        return True
    except Exception as e:
        print("staged update:", e)
        if splash_on:
            fatal(tr("The update could not be installed. StellarHub will open again as it was."))
        return False




# ---------------------------------------------------------------- the page, later (lazypage.py)
PAGE_LATER_S = 300.0       # a start in the tray loads its page this long after the start at the earliest,
PAGE_LATER_MAX_S = 1200.0  # once the PC is quiet, and at the latest this long after (unless something is full screen)
PAGE_CHECK_S = 30.0
PAGE_QUIET_CPU = 35.0      # % of the whole processor over the last PAGE_CHECK_S


def defer_page(launch, s=None):
    """A start in the tray (with Windows) leaves the main window's page for later, unless the widget opens at the start
    (the page opens it: WebView2 starts for it anyway). Only with WebView2 (lazypage.py holds its page back)."""
    if not launch.hidden or not windows_desktop():
        return False
    try:
        s = settings.get() if s is None else s
        return not s.get("widgetWasOpen")
    except Exception:  # noqa: BLE001
        return False


def _cpu_busy(prev):
    """% of the whole processor used since prev (psutil.cpu_times of the last call); (busy or None, now)."""
    import psutil
    now = psutil.cpu_times()
    if prev is None:
        return None, now
    total = sum(now) - sum(prev)
    idle = now.idle - prev.idle
    return (100.0 * (1 - idle / total) if total > 0 else None), now


def page_later(api, first=PAGE_LATER_S, last=PAGE_LATER_MAX_S, every=PAGE_CHECK_S, quiet=PAGE_QUIET_CPU):
    """What the page does on its own while hidden (the update check, Home's quiet check of app updates) still happens
    the same day: the page loads, still hidden, once the sign-in rush is over: `first`
    seconds after the start, when the processor was under `quiet` % for `every` seconds and nothing is full screen (a
    game, a presentation); after `last` seconds it no longer waits for a quiet moment. The user opening the window first
    makes this moot."""
    def run():
        t0 = time.monotonic()
        time.sleep(max(0.0, first - every))
        _, prev = _cpu_busy(None)
        while api._page == "deferred":
            time.sleep(every)
            if api._page != "deferred":
                return
            busy, prev = _cpu_busy(prev)
            try:
                from .engine import autopilot
                full = autopilot.fullscreen_state()
            except Exception:  # noqa: BLE001
                full = 0
            if full:
                continue
            if (busy is not None and busy < quiet) or time.monotonic() - t0 >= last:
                phase(f"page loads in the background (processor {busy if busy is None else round(busy)} %)")
                api._load_page()
                return
    t = threading.Thread(target=run, daemon=True, name="page-later")
    t.start()
    return t


def ui_port():
    """A stable port for the interface: the page's local storage (language, small preferences) belongs to the
    address, so it must not change between starts. If ours is taken, pick a free one and remember it."""
    import socket

    def free(port):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return True
            except OSError:
                return False
    saved = settings.read().get("uiPort")
    for port in ([] if config.ISOLATED else ([saved] if isinstance(saved, int) else []) + [UI_PORT]):
        if free(port):
            return port
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    if config.ISOLATED:
        return port
    try:
        settings.update({"uiPort": port})
    except OSError:
        pass
    return port


PAGE_THEMES = ("deep", "dusk", "eclipse")


def page_url(page="index.html", s=None):
    """The main window's address with what the page's first paint needs from the saved settings: the language (?lang=),
    light or dark (?look=, as the window's own background) and the theme (?theme=). The page keeps a local copy of them
    for its first paint, but a new WebView2 profile (the first start after an install) has none yet: a language other
    than Windows' then reloaded the whole page once (~0.3 s), and a light mode or a theme Windows doesn't say drew the
    start dark or in Deep space before switching. Match Windows with an apps theme that can't be read leaves ?look= out
    (the page asks prefers-color-scheme, as before). The page takes them out of the address once the window is on
    screen, and before any reload (i18n.js cleanUrl).
    Outside WebView2 (macOS, Linux) the address also says ?app=1: there the page has no window.chrome.webview to tell
    it that it runs inside StellarHub before pywebview's bridge is up (core.js SH.inApp)."""
    from urllib.parse import urlencode
    url = str(Path(config.UI_DIR) / page)
    app = {} if windows_desktop() else {"app": "1"}
    try:
        s = settings.get() if s is None else s
        q = dict(app)
        lang = s.get("language") or "auto"
        if isinstance(lang, str) and (lang == "auto" or (len(lang) == 2 and lang.isascii() and lang.isalpha() and lang.islower())):
            q["lang"] = lang
        look = settings.color_mode(s)
        if look == "system":
            from . import winmgr
            light = winmgr.system_light()
            look = None if light is None else "light" if light else "dark"
        if look:
            q["look"] = look
        if s.get("theme") in PAGE_THEMES:
            q["theme"] = s["theme"]
        return url + ("?" + urlencode(q) if q else "")
    except Exception:  # noqa: BLE001  the page still has its own copy and the settings
        return url + ("?" + urlencode(app) if app else "")


def window_url(page):
    """The address of another window's page (widget.html, tray.html): ?app=1 outside WebView2, as page_url()."""
    url = str(Path(config.UI_DIR) / page)
    return url if windows_desktop() else url + "?app=1"


# WebView2 browser switches StellarHub needs: the interface sounds play without waiting for a click (the start sound plays
# as the window appears). pywebview's own switch is repeated because the environment variable replaces, rather than
# adds to, the arguments pywebview gives WebView2.
BROWSER_ARGS = ("--autoplay-policy=no-user-gesture-required", "--disable-features=ElasticOverscroll")
BROWSER_ARGS_ENV = "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"
QT_ARGS_ENV = "QTWEBENGINE_CHROMIUM_FLAGS"  # Linux with Qt: QtWebEngine is Chromium too, and takes the same switches


def merge_browser_args(existing, extra=BROWSER_ARGS):
    """`existing` (the environment variable as it is, e.g. a test copy's --remote-debugging-port) plus every switch in
    `extra` it does not have yet. A switch already there keeps its value; --disable-features / --enable-features lists
    are joined. Order is kept: what was there first, then the new switches."""
    parts = (existing or "").split()
    for arg in extra:
        name, _, val = arg.partition("=")
        i = next((k for k, p in enumerate(parts) if p.partition("=")[0] == name), None)
        if i is None:
            parts.append(arg)
        elif name in ("--disable-features", "--enable-features") and val:
            have = [f for f in parts[i].partition("=")[2].split(",") if f]
            parts[i] = name + "=" + ",".join(have + [f for f in val.split(",") if f and f not in have])
    return " ".join(parts)


UI_SERVER_BACKLOG = 128


def widen_ui_server():
    """pywebview serves the page from a small local server (wsgiref's WSGIServer, threaded) that keeps only 5 connections
    waiting to be accepted. The page asks for ~25 files at once (its scripts, the modules' files, the sounds); when the
    PC is slow (the first start after an update, with the antivirus going through every new file) the server accepts
    them slower than they come, and Windows refuses the rest: those files never load. 4.0.0 showed an empty Home and
    "Sample data" in every module on that first start, fine on the next. A deeper queue lets them wait instead."""
    try:
        from wsgiref.simple_server import WSGIServer
        if WSGIServer.request_queue_size < UI_SERVER_BACKLOG:
            WSGIServer.request_queue_size = UI_SERVER_BACKLOG
    except Exception as e:
        print("ui server:", e)


def set_browser_args():
    """Before webview.start: merged into whatever the variable already holds (never dropped). With Qt (Linux), its
    Chromium gets the same switches."""
    os.environ[BROWSER_ARGS_ENV] = merge_browser_args(os.environ.get(BROWSER_ARGS_ENV, ""))
    try:
        from .platform import get
        if get("window").GUI == "qt":
            os.environ[QT_ARGS_ENV] = merge_browser_args(os.environ.get(QT_ARGS_ENV, ""))
    except Exception as e:  # noqa: BLE001
        print("browser switches:", e)


def refresh_ui_cache():
    """WebView2 keeps the .js/.css in its HTTP cache: after a UI change it would keep showing the old one.
    If any UI file changes, that cache is cleared."""
    if not config.FROZEN:  # the page's one-request dictionaries (the installer's build makes them: packaging spec)
        try:
            from . import i18n
            i18n.build_bundles()
        except Exception as e:
            print("i18n bundles:", e)
    h = hashlib.sha1()
    if config.FROZEN:  # installed: the UI only changes with a new build, so the version and build time identify it
        try:
            h.update(f"{VERSION}|{os.path.getmtime(sys.executable)}".encode())
        except OSError:
            h.update(VERSION.encode())
    for root, _dirs, files in ([] if config.FROZEN else sorted(os.walk(config.UI_DIR))):
        for f in sorted(files):
            if f.endswith((".html", ".js", ".css", ".json", ".ogg")):
                p = os.path.join(root, f)
                h.update(p[len(config.UI_DIR):].encode())
                try:
                    with open(p, "rb") as fh:
                        h.update(fh.read())
                except OSError:
                    pass
    web = Path(config.WEB_DIR)
    stamp = web / "ui.version"
    try:
        with open(stamp, encoding="utf-8") as fh:
            if fh.read().strip() == h.hexdigest():
                return
    except OSError:
        pass
    for sub in (("EBWebView", "Default", "Cache"), ("EBWebView", "Default", "Code Cache")):
        shutil.rmtree(web.joinpath(*sub), ignore_errors=True)
    try:
        web.mkdir(parents=True, exist_ok=True)
        with open(stamp, "w", encoding="utf-8") as fh:
            fh.write(h.hexdigest())
    except OSError:
        pass


_prefetch_started = threading.Event()


def start_prefetch():
    """Starts the prefetch once (main() calls it before the start screen so the imports overlap with it)."""
    if not _prefetch_started.is_set():
        _prefetch_started.set()
        threading.Thread(target=prefetch, daemon=True, name="prefetch").start()


def prefetch():
    """Loads, on a second thread, what the window setup below needs anyway (pywebview and its .NET bridge, the tray
    with its icon, the engine modules), so those imports overlap with the other start work instead of queueing
    after it. Everything here is only an import (or a cached drawing): failing just means it loads later.
    (macOS, Linux: pywebview only; their GUI toolkit loads on the main thread in webview.start.)"""
    if not windows_desktop():
        try:
            import webview  # noqa: F401
            from . import tray
            tray.icon_image()
            from .engine import jobs, telemetry  # noqa: F401
        except Exception as e:
            print("prefetch:", e)
        phase("prefetched")
        return
    try:  # pythonnet's loader reads its C declarations prebuilt instead of parsing them with pycparser (clrffi.py)
        from . import clrffi
        clrffi.install()
    except Exception as e:
        print("prefetch:", e)
    try:
        import webview
        from . import chrome  # noqa: F401
        import webview.platforms.edgechromium  # noqa: F401  (loads pythonnet and WinForms)
    except Exception as e:
        print("prefetch:", e)
    try:
        from . import tray
        tray.icon_image()  # draws and caches the tray icon
        from .engine import jobs, telemetry, autopilot  # noqa: F401
    except Exception as e:
        print("prefetch:", e)
    phase("prefetched")


def let_windows_shut_down(api):
    """Closing the window normally hides it to the tray (_on_closing cancels the close). When Windows is signing out,
    restarting or shutting down, that cancel would block it ("StellarHub is preventing restart"), so on SessionEnding
    StellarHub marks itself as quitting and lets every close through. A session end that was called off (another
    program held it up and the user chose Cancel) is undone a minute later: session_end_cancelled. (Windows only: .NET's
    SystemEvents.)"""
    if not windows_desktop():
        return False

    def hook():
        from Microsoft.Win32 import SystemEvents, SessionEndingEventHandler

        def ending(sender, args):
            session_ending(api)
        SystemEvents.SessionEnding += SessionEndingEventHandler(ending)
        api._session_handler = ending  # keep a reference so it is not collected
    _system_events("session end hook", hook)


def watch_system_theme(api):
    """Match Windows (light mode, 3.0.0): when Windows switches between light and dark, every window hears it at once
    (SH.emit('systheme', {light}); core.js applies it unless the user chose Light or Dark), with the window shown or
    hidden in the tray, without a reload. The same .NET SystemEvents as SessionEnding above; the event comes for many
    preferences, so only a real change of the apps theme is told. (Windows only: elsewhere the page follows the
    system itself, through prefers-color-scheme.)"""
    if not windows_desktop():
        return False
    from . import winmgr

    def hook():
        from Microsoft.Win32 import SystemEvents, UserPreferenceChangedEventHandler
        seen = {"light": winmgr.apps_light()}

        def changed(sender, args):  # on SystemEvents' own thread: never wait here
            threading.Thread(target=system_theme_changed, args=(api, seen), daemon=True, name="systheme").start()
        SystemEvents.UserPreferenceChanged += UserPreferenceChangedEventHandler(changed)
        api._theme_handler = changed  # keep a reference so it is not collected
    _system_events("theme watch", hook)


SYSTEM_EVENTS_RETRY_S = (2.0, 10.0)  # a hook that still failed is tried again on a thread of its own, this long after


def _system_events(what, hook, retry=SYSTEM_EVENTS_RETRY_S):
    """Runs hook() (a subscription to .NET's SystemEvents) once pythonnet is loaded completely (dotnet.load: the prefetch
    thread may be halfway through loading it). Never raises: a failure is logged and tried again later on a daemon
    thread, so a slow .NET start costs the window nothing and the hook still comes. True when it is in place now."""
    def attempt():
        from . import dotnet
        dotnet.load().AddReference("System")
        hook()

    try:
        attempt()
        return True
    except Exception as e:
        print(f"{what}:", e, flush=True)
    if not retry:
        return False

    def later():
        for wait in retry:
            time.sleep(wait)
            try:
                attempt()
                print(f"{what}: in place", flush=True)
                return
            except Exception as e:
                print(f"{what}:", e, flush=True)
    threading.Thread(target=later, daemon=True, name="sysevents-retry").start()
    return False


def allow_shutdown_close(api, window):
    """The second line behind the SessionEnding hook (pywebview's before_show, on the window thread, with the form
    made). Windows asks every window whether it may end the session (WM_QUERYENDSESSION) and WinForms turns that into a
    FormClosing with CloseReason.WindowsShutDown; _on_closing cancels any close that is not a quit, so if that message
    reaches the window before SystemEvents' SessionEnding does (or the hook is missing), StellarHub would hold up the
    sign-out, restart or shutdown. This handler comes after pywebview's: such a close always goes through, and the app
    is marked as quitting just as session_ending does (undone a minute later if the session goes on)."""
    if not windows_desktop():
        return False
    try:
        from System.Windows.Forms import CloseReason, FormClosingEventHandler
        form = window.native

        def closing(sender, args):
            try:
                if args.CloseReason != CloseReason.WindowsShutDown:
                    return
                args.Cancel = False
                if not getattr(api, "_quitting", False):
                    api._quitting = True
                    threading.Thread(target=session_ending, args=(api,), daemon=True, name="session-end").start()
            except Exception as e:
                print("shutdown close:", e, flush=True)
        form.FormClosing += FormClosingEventHandler(closing)
        api._shutdown_close_handler = closing  # keep a reference so it is not collected
        return True
    except Exception as e:
        print("shutdown close:", e, flush=True)
        return False


def skip_request_events(window):
    """pywebview stops every request of the page in WebView2 (AddWebResourceRequestedFilter('*')) and hands its
    headers to Python on the window's thread, then every response too, only so that its request_sent and
    response_received events can see them. StellarHub listens to neither, and each of the ~90 files the page loads at
    start waited for the window's thread and the GIL. pywebview's before_show (on the window thread, the control made,
    WebView2 not ready yet): once WebView2 is ready, right after pywebview's own handler and before the first request,
    the filter and both handlers are taken off again. Anything unexpected leaves pywebview's setup as it was."""
    if not windows_desktop():
        return False
    try:
        if len(window.events.request_sent) or len(window.events.response_received):
            return False  # someone listens after all
        form = window.native
        browser = form.browser
        from Microsoft.Web.WebView2.Core import CoreWebView2WebResourceContext

        def ready(sender, args):
            try:
                if not args.IsSuccess:
                    return
                core = sender.CoreWebView2
                core.RemoveWebResourceRequestedFilter("*", CoreWebView2WebResourceContext.All)
                core.WebResourceRequested -= browser.on_web_resource_request
                core.WebResourceResponseReceived -= browser.on_web_resource_response
            except Exception as e:
                print("request events:", e, flush=True)
        form.webview.CoreWebView2InitializationCompleted += ready
        window._sh_requests_ready = ready  # keep a reference so it is not collected
        return True
    except Exception as e:
        print("request events:", e, flush=True)
        return False


def system_theme_changed(api, seen, settle=0.3):
    """Reads Windows' apps theme; a change goes to every window. pywebview's own handler for the same event sets the
    window's dark-mode attribute from the Windows theme: a moment later the frame is put back to the mode the interface
    resolved last (api._light; so a Dark chosen in Settings stays dark on a light Windows, and a Match Windows switch,
    which the page tells through set_color_mode, wins whenever it arrives)."""
    from . import winmgr
    light = winmgr.apps_light()
    if light is None:
        return False
    told = light != seen.get("light")
    if told:
        seen["light"] = light
        print(f"[theme] Windows switched to {'light' if light else 'dark'}", flush=True)
        api._emit_all("systheme", {"light": light})
    time.sleep(settle)
    try:
        api.set_color_mode(getattr(api, "_light", False))
    except Exception as e:
        print("theme:", e)
    return told


SESSION_END_CANCELLED_AFTER = 60  # s: still running this long after Windows said the session ends, it did not
_AUTOPILOT_THREADS = ("autopilot", "autopilot-worker")


def _autopilot_alive():
    return any(t.is_alive() and t.name in _AUTOPILOT_THREADS for t in threading.enumerate())


def session_ending(api, after=SESSION_END_CANCELLED_AFTER):
    """SessionEnding (on .NET's SystemEvents thread: returns at once). Every close goes through from now on and the
    Autopilot stops; a timer undoes both if this process is still running a minute later (session_end_cancelled)."""
    api._quitting = True
    try:  # a profile that is on puts everything back before Windows ends the session (3.0.0)
        from .engine import profiles
        profiles.restore(reopen=False)   # (the apps it closed are not opened again while Windows signs out)
    except Exception as e:
        print("[session] profile:", e)
    try:
        hm = sys.modules.get("stellarhub.engine.health")   # the history keeps today's minutes (os._exit runs no atexit)
        if hm is not None:
            hm.quit_flush()
    except Exception as e:
        print("[session] health:", e)
    gen = api._session_end_gen = getattr(api, "_session_end_gen", 0) + 1
    was_on = _autopilot_alive()
    try:
        from .engine import autopilot
        autopilot.stop()
    except Exception:
        pass
    t = threading.Timer(after, session_end_cancelled, (api, gen, was_on))
    t.daemon = True
    t.start()
    return t


def session_end_cancelled(api, gen, autopilot_was_on, poll=10.0, tries=60):
    """A sign-out, restart or shutdown that was called off: Windows ends the processes within seconds of the real
    thing, so a StellarHub still running a minute later is staying. It stayed marked as quitting for good: Alt+F4 and
    the taskbar's Close quit it (without the "still running" question) instead of hiding it in the tray, and its
    Autopilot no longer ran any routine. Both come back, unless the user really quit meanwhile or another session
    end began (gen). The Autopilot starts again once its threads have ended (stop() lets a routine finish), never two."""
    lock = getattr(api, "_quit_lock", None) or threading.Lock()
    with lock:  # quit() marks itself started under this lock: never clears the flag of a quit under way
        if getattr(api, "_session_end_gen", 0) != gen or getattr(api, "_quit_started", False):
            return False
        api._quitting = False
    print("[session] Windows did not end the session: StellarHub goes on", flush=True)
    if autopilot_was_on:
        for _ in range(tries):
            if getattr(api, "_session_end_gen", 0) != gen or getattr(api, "_quit_started", False):
                return True
            if not _autopilot_alive():
                try:
                    from .engine import autopilot
                    autopilot.start()
                except Exception as e:
                    print("[session] autopilot:", e, flush=True)
                break
            time.sleep(poll)
    return True
