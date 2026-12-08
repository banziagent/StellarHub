"""What antivirus behaviour engines (Kaspersky's System Watcher, issue #7; Defender; Bitdefender) watch, kept out of
StellarHub's ordinary running: no "-ExecutionPolicy Bypass" or "-WindowStyle Hidden" PowerShell, no netsh.exe or
nvidia-smi.exe every few seconds (the Wi-Fi and the NVIDIA readings are made inside the process), no reading the memory
or duplicating the handles of Windows' core processes and security software, and the elevated start's scheduled-task
checks only when they can find something. Nothing here runs PowerShell, schtasks or a real scan."""
import ctypes
import os
import re
import tempfile
import unittest
from unittest import mock

from stellarhub import elevation
from stellarhub.engine import autopilot, monitor, system, telemetry, wlan
from stellarhub.engine.removal import cleaner

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "stellarhub")
_REAL_NVIDIA_ASLEEP = telemetry.nvidia_asleep


def _sources():
    for dirpath, dirs, files in os.walk(SRC):
        dirs[:] = [d for d in dirs if d not in ("__pycache__", "ui")]
        for f in files:
            if f.endswith(".py"):
                p = os.path.join(dirpath, f)
                with open(p, encoding="utf-8") as fh:
                    yield os.path.relpath(p, ROOT), fh.read()


class CommandLines(unittest.TestCase):
    def test_no_powershell_switches_that_droppers_use(self):
        """-ExecutionPolicy never applies to -Command (and Windows' own modules load under any policy); a process
        started with CREATE_NO_WINDOW has no window to hide. Both are what behaviour rules match on."""
        bad = re.compile(r'"-(ExecutionPolicy|ep|WindowStyle|w|EncodedCommand|enc|e)"', re.I)
        for path, text in _sources():
            for m in bad.finditer(text):
                if text[:m.start()].endswith('osascript", '):
                    continue   # macOS' AppleScript runner (platform/posix, 4.0.0): its -e is the script, no PowerShell
                self.fail(f"{path}: {m.group(0)}")

    def test_no_looping_console_tools_for_readings(self):
        for path, text in _sources():
            self.assertNotRegex(text, r'\["netsh", "wlan"', path)
            self.assertNotRegex(text, r'\["nvidia-smi"', path)


class Wifi(unittest.TestCase):
    def test_band(self):
        self.assertEqual(wlan.band(2437), "2.4 GHz")
        self.assertEqual(wlan.band(5220), "5 GHz")
        self.assertEqual(wlan.band(5955), "6 GHz")
        self.assertEqual(wlan.band(None, 6), "2.4 GHz")
        self.assertEqual(wlan.band(None, 44), "5 GHz")
        self.assertIsNone(wlan.band())

    def test_quality_from_rssi(self):
        self.assertEqual(wlan.quality_from_rssi(-57), 86)
        self.assertEqual(wlan.quality_from_rssi(-30), 100)
        self.assertEqual(wlan.quality_from_rssi(-110), 0)

    def test_structures_have_windows_sizes(self):
        if ctypes.sizeof(ctypes.c_void_p) != 8:
            self.skipTest("64-bit layout")
        self.assertEqual(ctypes.sizeof(wlan._IFACE), 532)          # WLAN_INTERFACE_INFO
        self.assertEqual(ctypes.sizeof(wlan._CONNECTION), 604)     # WLAN_CONNECTION_ATTRIBUTES
        self.assertEqual(ctypes.sizeof(wlan._BSS), 360)            # WLAN_BSS_ENTRY

    def test_without_the_api_nothing_is_made_up(self):
        with mock.patch.object(wlan, "_lib", return_value=None):
            self.assertIsNone(wlan.current())
            self.assertIsNone(wlan.signal())
            self.assertIsNone(wlan.ssid())

    def test_a_real_answer_has_the_netsh_shape(self):
        """Whatever this PC has (no Wi-Fi, not connected, connected): the keys the Network page reads."""
        w = wlan.current()
        if w is None:
            self.skipTest("no Wi-Fi API here")
        self.assertIn("connected", w)
        if w["connected"]:
            for k in ("ssid", "signal", "band", "channel", "radio"):
                self.assertIn(k, w)
            self.assertTrue(0 <= w["signal"] <= 100)

    def test_callers_use_the_api_and_start_no_process(self):
        conn = {"connected": True, "ssid": "Home", "signal": 71, "band": "5 GHz", "channel": "44", "radio": "802.11ax"}
        with mock.patch.object(wlan, "current", return_value=conn), \
                mock.patch("subprocess.run", side_effect=AssertionError("no process")), \
                mock.patch("subprocess.Popen", side_effect=AssertionError("no process")):
            self.assertEqual(monitor._wifi(), conn)
            self.assertEqual(autopilot.wifi_ssid(), "Home")
            s = telemetry.Sampler.__new__(telemetry.Sampler)
            s._slow, s._wifi_probe = {}, (float("inf"), True)
            s._wifi()
            self.assertEqual(s._slow["wifiSignal"], 71)


class Nvidia(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(telemetry, "nvidia_asleep", return_value=False)   # this PC's own card may be asleep now
        p.start()
        self.addCleanup(p.stop)

    def test_a_card_that_is_asleep_is_not_woken_for_the_temperature(self):
        # the temperature trigger asks every 10 s: opening NVML each time kept an Optimus laptop's card awake on battery
        with mock.patch.object(telemetry, "nvidia_asleep", return_value=True), \
                mock.patch.object(telemetry, "nvml_once", side_effect=AssertionError("NVML wakes the card")):
            self.assertIsNone(autopilot.gpu_temp())
        with mock.patch.object(telemetry, "nvidia_asleep", return_value=True), \
                mock.patch.object(telemetry, "nvml_once", return_value={"temp": 41}):
            self.assertEqual(autopilot.gpu_temp(wake=True), 41.0)   # the one-off "is there a card" check

    def test_asleep_only_when_every_nvidia_adapter_is_powered_down(self):
        cases = [({"Intel(R) UHD Graphics": 1, "NVIDIA GeForce RTX 4060 Laptop GPU": 4}, True),
                 ({"Intel(R) UHD Graphics": 4, "NVIDIA GeForce RTX 4060 Laptop GPU": 1}, False),
                 ({"Intel(R) UHD Graphics": 1}, False), ({}, False)]
        for states, want in cases:
            with mock.patch.object(telemetry, "_display_power_states", return_value=states):
                self.assertIs(_REAL_NVIDIA_ASLEEP(), want, states)

    def test_temperature_and_memory_through_nvml(self):
        with mock.patch.object(telemetry, "nvml_once", return_value={"temp": 54, "vramTotal": 8}), \
                mock.patch("subprocess.run", side_effect=AssertionError("no nvidia-smi")):
            self.assertEqual(autopilot.gpu_temp(), 54.0)
            self.assertEqual(system._gpu_vram("NVIDIA GeForce RTX 4060"), 8)
            self.assertIsNone(system._gpu_vram("Intel UHD Graphics"))
        with mock.patch.object(telemetry, "nvml_once", return_value=None):
            self.assertIsNone(autopilot.gpu_temp())
            self.assertIsNone(system._gpu_vram("NVIDIA GeForce RTX 4060"))


class CleanerInUse(unittest.TestCase):
    def proc(self, pid, name, cwd):
        p = mock.Mock(pid=pid, info={"name": name, "exe": None, "cmdline": []})
        p.cwd.return_value = cwd
        p.open_files.return_value = [mock.Mock(path=os.path.join(cwd, "open.bin"))]
        return p

    def test_core_and_security_processes_are_never_opened(self):
        """Their handles are never asked for, through the handle table (the normal way) or psutil (the fallback)."""
        from stellarhub.engine.removal import handles
        asked = []

        def table(order, deadline=None, on_step=None):
            asked.extend(order)
            return {-2: [r"C:\Work\tool\open.bin"]}

        for how in ("table", "psutil"):
            with self.subTest(how=how):
                tool = self.proc(-2, "tool.exe", r"C:\Work\tool")
                guarded = [self.proc(-3, "lsass.exe", r"C:\Windows\System32"), self.proc(-4, "avp.exe", r"C:\Kaspersky"),
                           self.proc(-5, "MsMpEng.exe", r"C:\ProgramData\Defender")]
                fake = mock.patch.object(handles, "open_files", side_effect=table if how == "table" else OSError("no"))

                def helpers(out, todo, t0, budget, on_step, n):
                    # psutil is asked from helper processes, never in this one (#46): here, what they are given
                    asked.extend(pid for _, pid, _, _ in todo)
                    if any(pid == -2 for _, pid, _, _ in todo):
                        out.setdefault(cleaner._norm(r"C:\Work\tool\open.bin"), "tool.exe")
                    return out
                with mock.patch("psutil.process_iter", return_value=[tool] + guarded), fake, \
                        mock.patch.object(cleaner, "_in_use_helpers", side_effect=helpers):
                    for fn in (cleaner.in_use_paths, lambda budget: cleaner.in_use_isolated(budget, helpers=0)):
                        got = fn(budget=60)
                        self.assertIn(cleaner._norm(r"C:\Work\tool"), got)
                        self.assertIn(cleaner._norm(r"C:\Work\tool\open.bin"), got)
                for p in guarded:
                    p.cwd.assert_not_called()
                    p.open_files.assert_not_called()
                for pid in (-3, -4, -5):
                    self.assertNotIn(pid, asked)
                self.assertIn(-2, asked)
                tool.open_files.assert_not_called()   # never in this process

    def test_the_list_is_lower_case(self):
        self.assertTrue(all(n == n.lower() for n in cleaner.NOT_INSPECTED))
        self.assertFalse(cleaner._inspectable("LSASS.EXE"))
        self.assertTrue(cleaner._inspectable("python.exe"))


class ElevatedStart(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp(prefix="sh-admin-checks-")
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        self.stamp = os.path.join(d, "admin-checks")
        p = mock.patch.object(elevation, "CHECKS_STAMP", self.stamp)
        p.start()
        self.addCleanup(p.stop)

    def run_start(self, per_machine=False, argv=("StellarHub.exe",), ok=True):
        with mock.patch.object(elevation, "uses_admin_task", return_value=per_machine), \
                mock.patch.object(elevation, "sync_admin_task", return_value=ok) as sync, \
                mock.patch.object(elevation, "repair_update_task", return_value=True) as repair, \
                mock.patch.object(elevation.sys, "argv", list(argv)):
            elevation.admin_maintenance()
        return sync.call_count, repair.call_count

    def test_leftovers_are_looked_for_once_per_version(self):
        self.assertEqual(self.run_start(), (1, 1))
        self.assertEqual(self.run_start(), (0, 0))   # the next elevated starts start no schtasks.exe
        with open(self.stamp, "w", encoding="utf-8") as fh:
            fh.write("1.0.0|old")                      # another version (or another folder): once more
        self.assertEqual(self.run_start(), (1, 1))

    def test_a_failed_check_is_tried_again(self):
        self.assertEqual(self.run_start(ok=False), (1, 1))
        self.assertEqual(self.run_start(), (1, 1))
        self.assertEqual(self.run_start(), (0, 0))

    def test_an_all_users_install_checks_its_task_unless_the_task_opened_it(self):
        self.run_start(per_machine=True)
        self.assertEqual(self.run_start(per_machine=True), (1, 0))
        self.assertEqual(self.run_start(per_machine=True, argv=("StellarHub.exe", "--from-task")), (0, 0))

    def test_a_task_that_is_right_is_not_made_again(self):
        with mock.patch.object(elevation, "uses_admin_task", return_value=True), \
                mock.patch.object(elevation.settings, "read", return_value={"alwaysAdmin": True}), \
                mock.patch.object(elevation, "admin_task_current", return_value=True), \
                mock.patch.object(elevation, "admin_task_stale", return_value=False), \
                mock.patch.object(elevation, "ensure_admin_task") as make:
            self.assertTrue(elevation.sync_admin_task())
        make.assert_not_called()

    def test_admin_task_current_reads_one_definition(self):
        from stellarhub import schtask
        exe, args = elevation.config.launch_cmd("--from-task")
        good = schtask.task_xml(exe, args)
        with mock.patch.object(schtask, "query_xml", return_value=good) as q:
            self.assertTrue(elevation.admin_task_current())
        q.assert_called_once()
        old = good.replace("<Priority>4</Priority>", "<Priority>7</Priority>")
        with mock.patch.object(schtask, "query_xml", return_value=old):
            self.assertFalse(elevation.admin_task_current())
        with mock.patch.object(schtask, "query_xml", return_value=schtask.task_xml(r"C:\Other\StellarHub.exe")):
            self.assertFalse(elevation.admin_task_current())
        with mock.patch.object(schtask, "query_xml", return_value=""):
            self.assertFalse(elevation.admin_task_current())


# ---------------------------------------------------------------- persistence (issue #40)
# Defender quarantined an installed StellarHub as Behavior:Win32/Persistence.A!ml: a machine-learning verdict on what a
# new, unsigned program does with Windows' autostart places. What StellarHub does there must be the user's own choice,
# done once, through Windows' documented interfaces, and never put back on its own.

class FakeScheduler:
    """Plays the Task Scheduler's COM interface (schtask.Scheduler): name -> XML."""

    def __init__(self, tasks=None, refuse=None):
        self.tasks = dict(tasks or {})
        self.refuse = refuse
        self.calls = []
        self.closed = 0

    def _check(self, what, name):
        self.calls.append((what, name))
        if self.refuse:
            from stellarhub import schtask
            raise schtask.TaskError(self.refuse, what)

    def xml(self, name):
        self._check("xml", name)
        return self.tasks.get(name, "")

    def register(self, name, xml, flags=6):
        self._check("register", name)
        self.tasks[name] = xml
        return True

    def run(self, name):
        self._check("run", name)
        return name in self.tasks

    def stop(self, name):
        self._check("stop", name)
        return name in self.tasks

    def delete(self, name):
        self._check("delete", name)
        return self.tasks.pop(name, None) is not None

    def close(self):
        self.closed += 1


def _no_process(*a, **k):
    raise AssertionError(f"a process was started: {a[0] if a else k}")


class TasksThroughTheTaskSchedulerInterface(unittest.TestCase):
    def setUp(self):
        from stellarhub import schtask
        self.schtask = schtask
        self.fake = FakeScheduler()
        for p in (mock.patch.object(schtask, "_service", lambda: self.fake),
                  mock.patch("subprocess.run", _no_process), mock.patch("subprocess.Popen", _no_process)):
            p.start()
            self.addCleanup(p.stop)

    def test_every_operation_goes_through_com_without_starting_schtasks(self):
        s = self.schtask
        self.assertTrue(s.create(r"StellarHub\Update", r"C:\Program Files\StellarHub\StellarHub.exe", "--self-update"))
        self.assertIn("<Command>", s.query_xml(r"StellarHub\Update"))
        self.assertTrue(s.exists(r"StellarHub\Update"))
        self.assertTrue(s.run(r"StellarHub\Update"))
        s.end(r"StellarHub\Update")
        self.assertTrue(s.delete(r"StellarHub\Update"))
        self.assertFalse(s.delete(r"StellarHub\Update"))
        self.assertEqual(s.query_xml(r"StellarHub\Update"), "")
        self.assertFalse(s.run(r"StellarHub\Update"))
        self.assertEqual([c[0] for c in self.fake.calls],
                         ["register", "xml", "xml", "run", "stop", "delete", "delete", "xml", "run"])
        self.assertEqual(self.fake.closed, len(self.fake.calls))   # one short session each, always closed

    def test_a_refusal_is_an_answer_not_a_reason_to_start_schtasks(self):
        self.fake.refuse = 0x80070005   # access denied
        self.assertFalse(self.schtask.create(r"StellarHub\Update", r"C:\x\StellarHub.exe"))
        self.assertEqual(self.schtask.query_xml(r"StellarHub\Update"), "")
        self.assertFalse(self.schtask.run(r"StellarHub\Update"))
        self.assertFalse(self.schtask.delete(r"StellarHub\Update"))

    def test_schtasks_only_when_the_interface_is_not_there(self):
        with mock.patch.object(self.schtask, "_service", lambda: None), \
                mock.patch("subprocess.run", return_value=mock.Mock(returncode=0, stdout=b"")) as run:
            self.assertTrue(self.schtask.delete(r"StellarHub\Update"))
        self.assertEqual(run.call_args[0][0][:2], ["schtasks", "/delete"])

    def test_the_callers_start_no_process(self):
        from stellarhub import startup
        from stellarhub.engine import selfupdate
        exe = r"C:\Program Files\StellarHub\StellarHub.exe"
        self.fake.tasks = {elevation.ADMIN_TASK: self.schtask.task_xml(r"C:\Users\x\AppData\Local\Programs\StellarHub\StellarHub.exe", "--from-task"),
                           selfupdate.TASK: self.schtask.task_xml(exe, "--self-update")}
        with mock.patch.object(elevation, "_known_folder", lambda g: r"C:\Program Files"), \
                mock.patch.object(elevation, "_registered_for_all_users", return_value=False):
            self.assertEqual(elevation.remove_unsafe_admin_task(), [elevation.ADMIN_TASK])
        with mock.patch.object(selfupdate.sys, "executable", exe):
            self.assertTrue(selfupdate._task_exists())
            with mock.patch.object(startup.autostart, "remove_if_ours"), \
                    mock.patch.object(elevation, "task_opens_this_copy", return_value=True):
                startup.uninstall_cleanup()
        self.assertEqual(self.fake.tasks, {})
        elevation.delete_admin_task()
        self.assertTrue(all(c[0] in ("xml", "delete") for c in self.fake.calls))

    def test_no_schtasks_exe_outside_the_fallback(self):
        """Only schtask.py starts schtasks.exe (as the fallback) for StellarHub's own tasks; the Auto-starts and
        Startup pages that manage other programs' tasks at the user's request are not about StellarHub's own."""
        own = {"elevation.py", "startup.py", "autostart.py", "app.py", "instance.py", "selfupdate.py", "profiles.py",
               "settings_api.py", "main_window.py"}
        for path, text in _sources():
            if os.path.basename(path) in own:
                self.assertNotIn('"schtasks"', text, path)

    def test_the_tasks_say_what_they_are(self):
        from xml.dom import minidom
        x = self.schtask.task_xml(r"C:\Program Files\StellarHub\StellarHub.exe", "--from-task",
                                  "Opens StellarHub as administrator." + self.schtask.ON_DEMAND)
        dom = minidom.parseString(x.split("?>", 1)[1])
        text = lambda tag: dom.getElementsByTagName(tag)[0].firstChild.nodeValue  # noqa: E731
        self.assertEqual(text("Author"), "StellarHub")
        self.assertIn("github.com/estebanarosemena/StellarHub", text("Source"))
        self.assertIn("never runs on its own", text("Description"))
        self.assertEqual(dom.getElementsByTagName("Triggers")[0].childNodes.length, 0)   # no trigger: on demand only
        self.assertEqual(text("Hidden"), "false")
        self.assertEqual(text("LogonType"), "InteractiveToken")

    def test_the_names_are_split_into_folder_and_task(self):
        split = self.schtask.Scheduler.split
        self.assertEqual(split(r"StellarHub\Open as administrator"), ("\\StellarHub", "Open as administrator"))
        self.assertEqual(split("\\Top"), ("\\", "Top"))
        self.assertEqual(split(r"\A\B\C"), ("\\A\\B", "C"))
        with self.assertRaises(ValueError):
            split("\\")


class TheRealInterfaceOnlyReads(unittest.TestCase):
    """The COM layer against this PC's real Task Scheduler, changing nothing: a task that is not there reads as none,
    and the XML StellarHub registers is checked with TASK_VALIDATE_ONLY (Windows registers nothing)."""

    def setUp(self):
        from stellarhub import schtask
        self.schtask = schtask
        try:
            self.s = schtask.Scheduler()
        except Exception as e:  # noqa: BLE001
            self.skipTest(f"no Task Scheduler interface here: {e}")
        self.addCleanup(self.s.close)

    def test_reads_and_validates(self):
        import uuid
        name = rf"StellarHubTestNoSuchFolder{uuid.uuid4().hex[:8]}\task"
        self.assertEqual(self.s.xml(name), "")
        self.assertFalse(self.s.delete(name))   # its folder is not there: nothing to delete
        self.assertFalse(self.s.run(name))
        xml = self.schtask.task_xml(os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "cmd.exe"),
                                    "/c exit 0", "validation only" + self.schtask.ON_DEMAND)
        leaf = f"StellarHubTestValidate{uuid.uuid4().hex[:8]}"
        try:
            self.assertTrue(self.s.register(leaf, xml, self.schtask.TASK_VALIDATE_ONLY))
        except self.schtask.TaskError as e:
            if e.hr == 0x80070005:
                self.skipTest("this account may not even validate a task")
            raise
        with self.assertRaises(self.schtask.TaskError):
            self.s.register(leaf, xml.replace("<Priority>4</Priority>", "<Priority>x</Priority>"),
                            self.schtask.TASK_VALIDATE_ONLY)
        self.assertEqual(self.s.xml(leaf), "")   # validated, never registered


class AdminTaskIsNeverPutBack(unittest.TestCase):
    def setUp(self):
        from stellarhub import schtask
        self.schtask = schtask
        d = tempfile.mkdtemp(prefix="sh-admin-checks-")
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        for p in (mock.patch.object(elevation, "CHECKS_STAMP", os.path.join(d, "admin-checks")),
                  mock.patch.object(elevation, "uses_admin_task", return_value=True),
                  mock.patch.object(elevation.settings, "read", return_value={"alwaysAdmin": True}),
                  mock.patch.object(elevation, "repair_update_task", return_value=True)):
            p.start()
            self.addCleanup(p.stop)

    def test_a_missing_task_is_not_made_again_at_a_start(self):
        with mock.patch.object(self.schtask, "query_xml", return_value=""), \
                mock.patch.object(elevation, "ensure_admin_task") as make:
            self.assertTrue(elevation.sync_admin_task())
            with mock.patch.object(elevation.sys, "argv", ["StellarHub.exe"]):
                elevation.admin_maintenance()
        make.assert_not_called()

    def test_a_task_of_another_copy_or_made_the_old_way_is_brought_up_to_date(self):
        exe, args = elevation.config.launch_cmd("--from-task")
        for xml in (self.schtask.task_xml(r"C:\Other\StellarHub.exe", "--from-task"),
                    self.schtask.task_xml(exe, args).replace("<Priority>4</Priority>", "<Priority>7</Priority>")):
            with mock.patch.object(self.schtask, "query_xml", return_value=xml), \
                    mock.patch.object(elevation, "ensure_admin_task") as make:
                elevation.sync_admin_task()
            make.assert_called_once()

    def test_turned_on_in_this_session_it_is_made(self):
        with mock.patch.object(self.schtask, "query_xml", return_value=""), \
                mock.patch.object(elevation, "ensure_admin_task") as make, \
                mock.patch.object(elevation.sys, "argv", ["StellarHub.exe", "--no-elevate", elevation.WANT_TASK_ARG]):
            elevation.admin_maintenance()
        make.assert_called_once()

    def test_a_task_that_is_right_is_not_registered_again(self):
        with mock.patch.object(elevation, "admin_task_current", return_value=True), \
                mock.patch.object(self.schtask, "create") as create:
            self.assertTrue(elevation.ensure_admin_task())
        create.assert_not_called()

    def test_the_switch_carries_the_wish_to_the_elevated_copy(self):
        from stellarhub.api.main_window import MainWindowApi
        seen = []
        api = MainWindowApi.__new__(MainWindowApi)
        for all_users, want in ((True, True), (False, False)):
            seen.clear()
            with mock.patch.object(elevation, "uses_admin_task", return_value=all_users), \
                    mock.patch.object(elevation, "relaunch_elevated", side_effect=lambda extra=(): (seen.append(extra), True)[1]), \
                    mock.patch("stellarhub.api.main_window.config.is_admin", return_value=False), \
                    mock.patch("stellarhub.api.main_window.config.ISOLATED", False), \
                    mock.patch("stellarhub.engine.jobs.running", return_value=[]), \
                    mock.patch("stellarhub.splash.show"), mock.patch("stellarhub.splash.status"), \
                    mock.patch("stellarhub.splash.hand_over"), mock.patch("threading.Timer"):
                self.assertTrue(api.relaunch_admin(None, True))
                self.assertIs(elevation.WANT_TASK_ARG in seen[0], want)
                self.assertTrue(api.relaunch_admin(None))
                self.assertNotIn(elevation.WANT_TASK_ARG, seen[1])


class RunEntry(unittest.TestCase):
    """The "open with Windows" Run value, against an in-memory registry value."""

    def setUp(self):
        from stellarhub import autostart
        self.a = autostart
        self.value = {"v": None}
        self.writes = []
        self.saved = {}
        key = mock.MagicMock()
        key.__enter__.return_value = key
        for p in (mock.patch.object(autostart, "current", lambda: self.value["v"]),
                  mock.patch("winreg.OpenKey", return_value=key),
                  mock.patch("winreg.SetValueEx", side_effect=lambda k, n, r, t, v: (self.writes.append(("set", v)), self.value.update(v=v))),
                  mock.patch("winreg.DeleteValue", side_effect=lambda k, n: (self.writes.append(("del", n)), self.value.update(v=None))),
                  mock.patch.object(autostart.config, "PORTABLE", False),
                  mock.patch.object(autostart.settings, "read", lambda: {"startWithWindows": True}),
                  mock.patch.object(autostart.settings, "update", side_effect=lambda ch: self.saved.update(ch))):
            p.start()
            self.addCleanup(p.stop)

    def test_an_entry_that_is_right_is_never_written_again(self):
        self.value["v"] = self.a.command()
        self.assertIsNone(self.a.sync())
        self.assertTrue(self.a.set_enabled(True))
        self.assertEqual(self.writes, [])

    def test_a_removed_entry_is_not_put_back_and_the_switch_says_so(self):
        self.assertEqual(self.a.sync(), "off")
        self.assertEqual(self.writes, [])
        self.assertEqual(self.saved, {"startWithWindows": False})

    def test_another_copy_that_is_still_there_is_left_alone(self):
        self.value["v"] = f'"{os.path.join(ROOT, "run.py")}" --tray'   # any existing file: a copy the user chose last
        self.assertIsNone(self.a.sync())
        self.value["v"] = r'"C:\Tools\Other.exe" --tray'
        self.assertIsNone(self.a.sync())
        self.assertEqual(self.writes, [])

    def test_a_moved_copy_is_pointed_here(self):
        self.value["v"] = r'"C:\Gone\StellarHub\StellarHub.exe" --tray'
        self.assertEqual(self.a.sync(), "repointed")
        self.assertEqual(self.writes, [("set", self.a.command())])

    def test_off_removes_once(self):
        self.assertTrue(self.a.set_enabled(False))
        self.assertEqual(self.writes, [])   # nothing there: nothing deleted
        self.value["v"] = self.a.command()
        self.assertTrue(self.a.set_enabled(False))
        self.assertEqual(self.writes, [("del", "StellarHub")])

    def test_the_setting_off_reads_nothing(self):
        with mock.patch.object(self.a.settings, "read", lambda: {}), \
                mock.patch.object(self.a, "current", side_effect=AssertionError("read")):
            self.assertIsNone(self.a.sync())

    def test_program_of(self):
        self.assertEqual(self.a.program_of(r'"C:\A B\StellarHub.exe" --tray'), r"C:\A B\StellarHub.exe")
        self.assertEqual(self.a.program_of(r"C:\A\StellarHub.exe --tray"), r"C:\A\StellarHub.exe")


class UpdateLeavesNoWatcher(unittest.TestCase):
    """A per-user update starts no PowerShell that waits to open StellarHub again: Setup reopens it. Only an elevated
    update (whose Setup can't open it as the user) leaves the reopener."""

    def test_the_reopener_only_for_an_elevated_update(self):
        from stellarhub.engine import selfupdate as su
        tmp = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, tmp, True)
        for st, want in (({"st": "ready", "reopener": False}, 0), ({"st": "ready", "reopener": True}, 1)):
            with mock.patch.dict(os.environ, {"APPDATA": tmp}), mock.patch.object(su, "state", return_value=st), \
                    mock.patch.object(su, "_portable", return_value=False), \
                    mock.patch.object(su, "spawn_reopener") as spawn:
                su.finish("9.9.9")
            self.assertEqual(spawn.call_count, want, st)

    def test_the_updater_says_whether_setup_reopens(self):
        from stellarhub.engine import selfupdate as su
        import inspect
        src = inspect.getsource(su.run_updater)
        self.assertIn('_write_state(st="ready", ver=ver, reopener=_admin())', src)
        self.assertIn('args.append("/NOREOPEN=1")', src)


class InstallerChoices(unittest.TestCase):
    def test_a_reinstall_with_the_options_checked_puts_them_in_place(self):
        """The app no longer makes a missing Run entry or administrator task at a start, so the wizard passes a
        checked option even when the settings already have it (never in an update, which keeps them as they are)."""
        with open(os.path.join(ROOT, "packaging", "StellarHub.iss"), encoding="utf-8-sig") as fh:
            iss = fh.read()
        self.assertIn("(StartupBox.Checked <> WasStartup) or (StartupBox.Checked and not IsSelfUpdate)", iss)
        self.assertIn("(AdminBox.Checked <> WasAdmin) or (AdminBox.Checked and not IsSelfUpdate)", iss)
        run = iss[iss.index("[Run]"):iss.index("[UninstallRun]")]
        self.assertNotIn("schtasks", iss.lower().replace("scheduled task", ""))
        self.assertNotIn("--update-task", run)


if __name__ == "__main__":
    unittest.main()
