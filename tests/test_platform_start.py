"""4.0.0, phase 1 (WP-A): the start, the window and the system on macOS and Linux (stellarhub/platform/{macos,linux,
posix}). What can be checked anywhere runs anywhere: the parsers, the paths, the autostart files (in a temp folder),
the polling device watcher, the addresses with ?app=1, the tray menu. A missing tool (shutil.which says None) never
raises: the function answers None, "en", False or nothing. The lock (fcntl.flock) runs where fcntl exists.
Nothing here starts a program, shows a box or writes outside a temp folder."""
import os
import plistlib
import shutil
import sys
import tempfile
import unittest
from unittest import mock

from stellarhub.platform.linux import autostart as lx_auto, paths as lx_paths, shell as lx_shell, window as lx_window
from stellarhub.platform.macos import autostart as mac_auto, paths as mac_paths, shell as mac_shell, window as mac_window
from stellarhub.platform.posix import shell as px

try:
    import fcntl  # noqa: F401
except ImportError:
    fcntl = None


def no_tools():
    """No program on PATH at all (a minimal system)."""
    return mock.patch.object(shutil, "which", return_value=None)


class MissingTools(unittest.TestCase):
    def test_nothing_raises_without_programs(self):
        with no_tools(), mock.patch.dict(os.environ, {"LANGUAGE": "", "LC_ALL": "", "LC_MESSAGES": "", "LANG": ""}), \
                mock.patch.object(mac_shell, "_global_prefs", return_value={}):
            self.assertIsNone(px.output(["gsettings", "get", "x", "y"]))
            self.assertEqual(px.run_ok(["zenity", "--question"]), (False, None))
            self.assertIsNone(lx_shell.system_dark())
            self.assertIsNone(mac_shell.system_dark())
            self.assertEqual(lx_shell.language(), "en")
            self.assertEqual(mac_shell.language(), "en")
            self.assertFalse(lx_shell.confirm("StellarHub", "Quit anyway?"))
            self.assertFalse(mac_shell.confirm("StellarHub", "Quit anyway?"))
            with mock.patch.object(px, "stderr_alert") as err:
                lx_shell.alert("StellarHub", "boom")
                mac_shell.alert("StellarHub", "boom")
            self.assertEqual(err.call_count, 2)   # said on stderr instead

    def test_opening_without_a_program_is_an_oserror(self):
        """base.shell: OSError when it cannot be started (the callers already catch it, as with os.startfile)."""
        here = os.path.dirname(os.path.abspath(__file__))
        with no_tools():
            self.assertRaises(OSError, lx_shell.open_path, here)
            self.assertRaises(OSError, lx_shell.open_path, os.path.join(here, "no such file"))
            self.assertRaises(OSError, mac_shell.open_path, os.path.join(here, "no such file"))
            self.assertRaises(OSError, lx_shell.reveal, os.path.join(here, "no such file"))
            self.assertRaises(OSError, px.spawn, ["xdg-open", here])


class Boxes(unittest.TestCase):
    def test_macos_confirm_is_yes_only_for_the_yes_button(self):
        from stellarhub import i18n
        with mock.patch.object(i18n, "tc", side_effect=lambda ctx, t: {"Yes": "Sí", "No": "No"}[t]):
            for printed, want in (("Sí\n", True), ("No\n", False), (None, False)):
                with mock.patch.object(px, "output", return_value=printed) as run:
                    self.assertIs(mac_shell.confirm("StellarHub", "¿Salir?"), want)
                argv, kw = run.call_args[0][0], run.call_args[1]
                self.assertEqual(argv, ["osascript", "-", "StellarHub", "¿Salir?", "Sí", "No"])   # texts as argv
                self.assertIn("display dialog", kw["stdin_text"])                             # the script on stdin

    def test_linux_confirm_uses_zenity_or_kdialog(self):
        with mock.patch.object(px, "which", side_effect=lambda n: "/usr/bin/kdialog" if n == "kdialog" else None), \
                mock.patch.object(px, "run_ok", return_value=(True, 0)) as run:
            self.assertTrue(lx_shell.confirm("StellarHub", "Quit?"))
        self.assertEqual(run.call_args[0][0], ["kdialog", "--title", "StellarHub", "--yesno", "Quit?"])
        with mock.patch.object(px, "which", return_value="/usr/bin/zenity"), mock.patch.object(px, "run_ok", return_value=(True, 1)):
            self.assertFalse(lx_shell.confirm("StellarHub", "Quit?"))


class Language(unittest.TestCase):
    def test_the_first_variable_set_decides(self):
        self.assertEqual(px.language_from("", None, "es_ES.UTF-8", "fr_FR.UTF-8"), "es")
        self.assertEqual(px.language_from("pt_BR:en", "de_DE.UTF-8"), "pt")
        self.assertEqual(px.language_from("de_DE:fr", None), "fr")          # LANGUAGE lists several
        self.assertEqual(px.language_from("C", "C.UTF-8", "ja_JP.UTF-8"), "ja")   # "C" says nothing
        self.assertEqual(px.language_from("de_DE.UTF-8", "es_ES.UTF-8"), "en")    # set, but not one StellarHub has
        self.assertEqual(px.language_from("zh-Hans", None), "zh")
        self.assertEqual(px.language_from("uk_UA@euro"), "uk")
        self.assertEqual(px.language_from(None, "", None), "en")

    def test_linux_reads_the_locale_variables_in_order(self):
        with mock.patch.dict(os.environ, {"LANGUAGE": "", "LC_ALL": "", "LC_MESSAGES": "it_IT.UTF-8", "LANG": "ru_RU.UTF-8"}):
            self.assertEqual(lx_shell.language(), "it")

    def test_macos_reads_applelanguages(self):
        with mock.patch.object(mac_shell, "_global_prefs", return_value={"AppleLanguages": ["de-DE", "fr-FR", "en"]}):
            self.assertEqual(mac_shell.language(), "fr")


class DarkMode(unittest.TestCase):
    def test_the_portal_answer(self):
        self.assertIs(lx_shell.parse_portal("(<<uint32 1>>,)\n"), True)
        self.assertIs(lx_shell.parse_portal("(<<<uint32 2>>>,)"), False)
        self.assertIsNone(lx_shell.parse_portal("(<<uint32 0>>,)"))   # no preference: ask GNOME's settings
        self.assertIsNone(lx_shell.parse_portal(None))

    def test_gnome_settings(self):
        self.assertIs(lx_shell.parse_gsettings("'prefer-dark'", "'Adwaita'"), True)
        self.assertIs(lx_shell.parse_gsettings("'prefer-light'", "'Adwaita-dark'"), False)
        self.assertIs(lx_shell.parse_gsettings("'default'", "'Adwaita-dark'"), True)
        self.assertIs(lx_shell.parse_gsettings("'default'", "'Yaru'"), False)
        self.assertIs(lx_shell.parse_gsettings("'default'", None), False)
        self.assertIsNone(lx_shell.parse_gsettings(None, None))


class Paths(unittest.TestCase):
    def test_linux_follows_xdg(self):
        h = os.path.join(tempfile.gettempdir(), "u")   # (an absolute path on this system too)
        env = {"XDG_CONFIG_HOME": os.path.join(h, ".cfg"), "XDG_CACHE_HOME": os.path.join(h, ".c"),
               "XDG_STATE_HOME": os.path.join(h, ".st"), "XDG_DATA_HOME": os.path.join(h, ".d")}
        with mock.patch.dict(os.environ, env):
            self.assertEqual(lx_paths.data_dir(), os.path.join(h, ".cfg", "StellarHub"))
            self.assertEqual(lx_paths.local_dir(), os.path.join(h, ".c", "StellarHub"))
            self.assertEqual(lx_paths.log_dir(), os.path.join(h, ".st", "StellarHub"))
            self.assertEqual(lx_paths.machine_dir(), os.path.join(h, ".d", "StellarHub"))

    def test_linux_defaults_when_unset_or_relative(self):
        home = os.path.expanduser("~")
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": "relative/path", "XDG_CACHE_HOME": ""}):
            self.assertEqual(lx_paths.data_dir(), os.path.join(home, ".config", "StellarHub"))
            self.assertEqual(lx_paths.local_dir(), os.path.join(home, ".cache", "StellarHub"))

    def test_linux_lock_in_the_runtime_folder(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": d}):
            self.assertEqual(lx_paths.lock_dir(), d)
        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": os.path.join(d, "gone")}):
            self.assertEqual(lx_paths.lock_dir(), lx_paths.local_dir())

    def test_macos_library(self):
        lib = os.path.join(os.path.expanduser("~"), "Library")
        self.assertEqual(mac_paths.data_dir(), os.path.join(lib, "Application Support", "StellarHub"))
        self.assertEqual(mac_paths.local_dir(), os.path.join(lib, "Caches", "StellarHub"))
        self.assertEqual(mac_paths.log_dir(), os.path.join(lib, "Logs", "StellarHub"))


class Autostart(unittest.TestCase):
    CMDS = ('"/usr/bin/python3" "/home/u/My Apps/StellarHub/run.py" --tray',
            '"/opt/Stellar$Hub `x`/StellarHub" --tray',
            '"/home/u/100% \\back\\slash/StellarHub" --tray')

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)

    def test_desktop_exec_reads_back(self):
        for cmd in self.CMDS:
            self.assertEqual(lx_auto.command_of(lx_auto.exec_of(cmd)), cmd)
        self.assertIn("%%", lx_auto.exec_of(self.CMDS[2]))
        self.assertIn("\\\\$", lx_auto.exec_of(self.CMDS[1]))

    def test_desktop_entry_write_read_remove(self):
        path = os.path.join(self.d, "autostart", "stellarhub.desktop")
        cmd = self.CMDS[0]
        with mock.patch.object(lx_auto, "desktop_path", return_value=path), mock.patch.object(lx_auto, "command", return_value=cmd):
            self.assertIsNone(lx_auto.current())
            lx_auto.write(True)
            self.assertEqual(lx_auto.current(), cmd)
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            self.assertTrue(text.startswith("[Desktop Entry]\n"))
            self.assertIn("Type=Application", text)
            mtime = os.path.getmtime(path)
            lx_auto.write(True)                       # already right: not written again
            self.assertEqual(os.path.getmtime(path), mtime)
            with open(path, "a", encoding="utf-8") as fh:
                fh.write("Hidden=true\n")             # turned off in the desktop's own settings
            self.assertIsNone(lx_auto.current())
            lx_auto.write(False, now=cmd)
            self.assertFalse(os.path.exists(path))
            lx_auto.write(False)                      # nothing there: nothing to do

    def test_launch_agent_write_read_remove(self):
        path = os.path.join(self.d, "LaunchAgents", mac_auto.LABEL + ".plist")
        cmd = self.CMDS[0]
        with mock.patch.object(mac_auto, "plist_path", return_value=path), mock.patch.object(mac_auto, "command", return_value=cmd):
            self.assertIsNone(mac_auto.current())
            mac_auto.write(True)
            self.assertEqual(mac_auto.current(), cmd)
            with open(path, "rb") as fh:
                d = plistlib.load(fh)
            self.assertEqual(d["ProgramArguments"], ["/usr/bin/python3", "/home/u/My Apps/StellarHub/run.py", "--tray"])
            self.assertIs(d["RunAtLoad"], True)
            self.assertEqual(d["Label"], mac_auto.LABEL)
            d["Disabled"] = True
            with open(path, "wb") as fh:
                plistlib.dump(d, fh)
            self.assertIsNone(mac_auto.current())
            mac_auto.write(False, now=cmd)
            self.assertFalse(os.path.exists(path))

    def test_a_broken_file_reads_as_none(self):
        path = os.path.join(self.d, "x.plist")
        with open(path, "wb") as fh:
            fh.write(b"\x00not a plist")
        with mock.patch.object(mac_auto, "plist_path", return_value=path):
            self.assertIsNone(mac_auto.current())
        with mock.patch.object(lx_auto, "desktop_path", return_value=path):
            self.assertIsNone(lx_auto.current())

    def test_the_shared_rules_use_the_layer(self):
        from stellarhub import autostart
        layer = mock.Mock(**{"current.return_value": "x"})
        with mock.patch.object(autostart, "_layer", return_value=layer):
            self.assertEqual(autostart.current(), "x")
            autostart.write(False)
        layer.write.assert_called_once_with(False, now="x")


@unittest.skipIf(fcntl is None, "fcntl (macOS, Linux)")
class Lock(unittest.TestCase):
    def test_one_holder_and_exists(self):
        from stellarhub.platform.posix import instance as lk
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        with mock.patch.object(lk, "_lock_dir", return_value=d), mock.patch.dict(lk._held, {}, clear=True):
            self.assertFalse(lk.exists())
            self.assertTrue(lk.claim())
            self.assertTrue(lk.claim())                # this process holds it already
            self.assertFalse(lk.exists())              # (its own lock is not "another copy")
            path = lk.lock_path()
            fd, busy = lk._try(path)                   # another open file of the same lock: busy
            self.assertTrue(busy)
            for f in list(lk._held.values()):
                os.close(f if isinstance(f, int) else f.fileno())

    def test_session_id_is_the_user(self):
        from stellarhub.platform.posix import instance as lk
        self.assertEqual(lk.session_id(), os.getuid())


class Window(unittest.TestCase):
    BASE = dict(title="StellarHub", url="x", js_api=None, width=1200, height=800, min_size=(900, 600), frameless=True,
                easy_drag=False, shadow=True, background_color="#000000", text_select=False, hidden=False,
                x=-32000, y=-32000)

    def test_system_frame_and_no_offscreen_start(self):
        for mod in (mac_window, lx_window):
            kw = mod.create_kwargs(dict(self.BASE))
            self.assertFalse(kw["frameless"], mod.__name__)
            self.assertIsNone(kw["x"])
            self.assertNotIn("easy_drag", kw)
            self.assertEqual(kw["title"], "StellarHub")

    def test_start_arguments(self):
        self.assertEqual(mac_window.start_kwargs()["gui"], "cocoa")
        self.assertIn(lx_window.start_kwargs()["gui"], ("qt", "gtk"))
        self.assertFalse(mac_window.zoom(object(), 1.25))   # the page scales itself with CSS

    def test_minimized_without_a_window_is_unknown(self):
        self.assertIsNone(mac_window.is_minimized(None))
        self.assertIsNone(lx_window.is_minimized(None))


class DeviceWatch(unittest.TestCase):
    def test_what_a_change_means(self):
        from stellarhub import devwatch
        a = (frozenset({"/", "/boot"}), frozenset({"1-1", "usb1"}))
        self.assertEqual(devwatch.changes(a, a), ())
        self.assertEqual(devwatch.changes(a, (a[0] | {"/media/u/USB"}, a[1] | {"1-2"})), ("devices", "volume"))
        self.assertEqual(devwatch.changes(a, (a[0], a[1] - {"1-1"})), ("devices",))

    def test_a_snapshot_never_raises(self):
        from stellarhub import devwatch
        with mock.patch.object(devwatch, "USB_DIR", os.path.join(tempfile.gettempdir(), "no such folder here")):
            vols, usb = devwatch.snapshot()
        self.assertEqual(usb, frozenset())
        self.assertIsInstance(vols, frozenset)


class Addresses(unittest.TestCase):
    def test_app_1_outside_webview2(self):
        from stellarhub import startup
        with mock.patch.object(startup, "windows_desktop", return_value=False):
            self.assertIn("?app=1", startup.page_url(s={"language": "es"}))
            self.assertTrue(startup.window_url("widget.html").endswith("widget.html?app=1"))
        with mock.patch.object(startup, "windows_desktop", return_value=True):
            self.assertNotIn("app=1", startup.page_url(s={"language": "es"}))
            self.assertTrue(startup.window_url("tray.html").endswith("tray.html"))

    def test_windows_only_steps_do_nothing_elsewhere(self):
        from stellarhub import startup
        api = mock.Mock()
        with mock.patch.object(startup, "windows_desktop", return_value=False):
            self.assertTrue(startup.webview2_present())
            self.assertFalse(startup.let_windows_shut_down(api))
            self.assertFalse(startup.watch_system_theme(api))
            self.assertFalse(startup.skip_request_events(mock.Mock()))
        api.assert_not_called()


class TrayMenu(unittest.TestCase):
    def test_the_menu_without_windows_only_modules(self):
        from stellarhub import tray
        from stellarhub.platform import caps
        api = mock.Mock(_widget=None)
        with mock.patch.object(caps, "has", side_effect=lambda k: k in ("widget", "monitor")):
            items = tray.basic_menu(api)
        texts = [i[0] for i in items if i]
        self.assertEqual(texts, ["Open StellarHub", "Always-on-top widget", "Live Monitor", "Settings", "Quit StellarHub"])
        widget = next(i for i in items if i and i[0] == "Always-on-top widget")
        self.assertFalse(widget[2]())
        next(i for i in items if i and i[0] == "Live Monitor")[1]()
        api.show_main.assert_called_once()
        api._js.assert_called_with("SH.go('monitor')")

    def test_without_a_tray_closing_quits(self):
        """No tray on this desktop (GNOME without AppIndicator): the app knows, and the X quits (api._tray None)."""
        from stellarhub.platform.linux import tray as lx_tray
        with mock.patch.object(lx_tray, "_wait_for_app", return_value=None), mock.patch.object(lx_window, "GUI", "gtk"):
            self.assertFalse(lx_tray.Tray(mock.Mock()).start())


class Scheduler(unittest.TestCase):
    def test_features_tick_without_the_autopilot(self):
        from stellarhub import app
        from stellarhub.platform import caps
        with mock.patch.object(caps, "has", return_value=False):
            sched, prof = app._scheduler(), app._profiles()
        self.assertIsInstance(sched, app._Ticker)
        self.assertIsNone(prof.restore_left_over())
        self.assertIsNone(prof.attach(a=1))
        ran = []
        t = app._Ticker()
        t.TICK = 0.05
        t.on_tick(lambda: ran.append(1))
        t.on_tick(lambda: 1 / 0)                  # one failing check never stops the others
        for _ in range(60):
            if len(ran) >= 2:
                break
            import time
            time.sleep(0.05)
        self.assertGreaterEqual(len(ran), 2)


if __name__ == "__main__":
    unittest.main()
