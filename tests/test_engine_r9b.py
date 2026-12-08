"""Round 9 (B): engine fixes for drivers, sensors, disks and updates. Nothing here touches the PC: every Windows call
is a stand-in."""
import unittest
from unittest import mock

from stellarhub.engine import drivers
from tests import windows_only


class DriverInventoryTests(unittest.TestCase):
    def test_inf_text_is_the_inf_s_own_words(self):
        self.assertEqual(drivers._inf_text("@oem75.inf,%nvhda.devicedesc%;NVIDIA High Definition Audio"),
                         "NVIDIA High Definition Audio")
        self.assertEqual(drivers._inf_text("@usbhub3.inf,%x%;USB Root Hub (USB 3.0)"), "USB Root Hub (USB 3.0)")
        self.assertEqual(drivers._inf_text("Plain name; with a semicolon"), "Plain name; with a semicolon")
        self.assertIsNone(drivers._inf_text("@oem1.inf,%only.a.key%"))  # no text of its own: SetupAPI's is used
        self.assertIsNone(drivers._inf_text(None))
        self.assertIsNone(drivers._inf_text(5))

    def test_driver_dates_keep_the_inf_s_day_and_month(self):
        # 8 November 2026 at midnight UTC, as Windows stores DriverDate ("11-8-2026" in the registry); WMI's
        # Win32_PnPSignedDriver turned it into 11 August on a day-first Windows
        ft = (int((__import__("datetime").datetime(2026, 11, 8) - __import__("datetime").datetime(1601, 1, 1)).total_seconds())
              * 10_000_000)
        self.assertEqual(drivers._filetime_date(ft.to_bytes(8, "little")), "2026-11-08")
        self.assertEqual(drivers._filetime_date(bytes(8)), "")
        self.assertEqual(drivers._filetime_date(b"\xff" * 8), "")  # out of range: no date rather than a crash

    def test_hardware_id_prefixes_stop_at_a_separator(self):
        self.assertTrue(drivers._id_prefix("pci\\ven_10de&dev_2d04", "pci\\ven_10de&dev_2d04&subsys_205e1043&rev_a1"))
        self.assertTrue(drivers._id_prefix("acpi\\int3400", "acpi\\int3400"))
        self.assertFalse(drivers._id_prefix("acpi\\int340", "acpi\\int3400"))
        self.assertFalse(drivers._id_prefix("usb\\vid_046d&pid_c5", "usb\\vid_046d&pid_c52b"))
        u = {"hw": "ACPI\\INT340", "model": ""}
        self.assertIsNone(drivers._match(u, [{"hw": "ACPI\\INT3400", "name": "x"}]))
        u = {"hw": "PCI\\VEN_10DE&DEV_2D04", "model": ""}
        self.assertEqual(drivers._match(u, [{"hw": "PCI\\VEN_10DE&DEV_2D04&SUBSYS_1", "name": "x"}])["name"], "x")

    def test_inventory_order_of_sources(self):
        rows = [{"n": "A", "v": "1", "id": "1"}]
        with mock.patch.object(drivers, "_inventory_setupapi", return_value=rows), \
                mock.patch.object(drivers, "_inventory_wmi", side_effect=AssertionError("WMI asked")):
            self.assertEqual(drivers._inventory(), rows)
        # SetupAPI with nothing to say (or failing): WMI as before
        for bad in (mock.Mock(return_value=[]), mock.Mock(side_effect=OSError("no SetupAPI"))):
            with mock.patch.object(drivers, "_inventory_setupapi", bad), \
                    mock.patch.object(drivers, "_inventory_wmi", return_value=rows):
                self.assertEqual(drivers._inventory(), rows)

    def test_inventory_rows_from_devices(self):
        class Dev:
            def __init__(self, iid, problem, **p):
                self.iid, self.problem, self.p = iid, problem, p

            def prop(self, k):
                return self.p.get(k)
        devs = [Dev("PCI\\VEN_1\\1", 0, ver="1.2", cls="Display", provider="NVIDIA", date="2026-11-08", inf="oem3.inf",
                    hwids="PCI\\VEN_1&DEV_2", desc="Localized name", mfg="NVIDIA", service="nvlddmkm"),
                Dev("ROOT\\NODRIVER\\0", 28, desc="No driver"),                       # no driver: not a row
                Dev("USB\\X\\2", 22, ver="10.0", cls="USB", provider="Microsoft", date="2006-06-21", inf="usb.inf",
                    hwids="USB\\X", desc="Disabled thing")]
        texts = {"PCI\\VEN_1\\1": ("English name", None), "USB\\X\\2": (None, "(Standard USB)")}
        with mock.patch.object(drivers, "present_devices", lambda: iter(devs)), \
                mock.patch.object(drivers, "_enum_text", lambda iid: texts.get(iid, (None, None))):
            rows = drivers._inventory_setupapi()
        self.assertEqual(rows, [
            {"n": "English name", "c": "DISPLAY", "p": "NVIDIA", "v": "1.2", "d": "2026-11-08", "inf": "oem3.inf", "svc": "nvlddmkm",
             "hw": "PCI\\VEN_1&DEV_2", "id": "PCI\\VEN_1\\1", "m": "NVIDIA", "e": 0},
            {"n": "Disabled thing", "c": "USB", "p": "Microsoft", "v": "10.0", "d": "2006-06-21", "inf": "usb.inf", "svc": "",
             "hw": "USB\\X", "id": "USB\\X\\2", "m": "(Standard USB)", "e": 22}])
        with mock.patch.object(drivers, "present_devices", lambda: iter(devs)):
            self.assertEqual([(p["Name"], p["ConfigManagerErrorCode"]) for p in drivers.device_problems()],
                             [("No driver", 28), ("Disabled thing", 22)])


@windows_only   # AMD's display driver library (engine/adl.py): Windows only
class AdlTests(unittest.TestCase):
    def test_overdrive_temperatures_in_millidegrees_or_degrees(self):
        from stellarhub.engine import adl
        self.assertEqual([adl._milli_c(v) for v in (66000, 66, 54000000, 54000, -1, 0, None)], [66, 66, None, 54, None, None, None])

    def test_an_apu_without_an_edge_sensor_reports_its_graphics_core(self):
        from stellarhub.engine import adl
        self.assertEqual(adl.pick({adl.PMLOG["gfxTemp"]: 52, adl.PMLOG["cpuTemp"]: 70}, 8)["temp"], 52)
        self.assertEqual(adl.pick({adl.PMLOG["temp"]: 61, adl.PMLOG["gfxTemp"]: 52}, 8)["temp"], 61)

    def test_a_failure_after_the_context_is_made_does_not_leave_it_open(self):
        from tests.test_amd_sensors import FakeAdl
        from stellarhub.engine import adl
        lib = FakeAdl([(0, "AMD Radeon RX 7800 XT", 3, 0x1002, 1)])
        lib.ADL2_Adapter_NumberOfAdapters_Get = mock.Mock(side_effect=OSError("access violation"))
        a = adl.Adl(lib=lib)
        self.assertFalse(a.open())
        self.assertTrue(a.missing)
        self.assertIsNone(a.ctx)
        self.assertEqual(lib.destroyed, 1)

    def test_the_library_is_loaded_from_system32_only(self):
        from stellarhub.engine import adl
        with mock.patch.object(adl.ctypes, "CDLL", side_effect=OSError("missing")) as cdll:
            with self.assertRaises(OSError):
                adl._load()
        paths = [c.args[0].lower() for c in cdll.call_args_list]
        self.assertTrue(paths and all(p.endswith(("\\system32\\atiadlxx.dll", "\\system32\\atiadlxy.dll")) for p in paths), paths)


class NvmeAnswerTests(unittest.TestCase):
    @staticmethod
    def answer(data, version=48, off=40, dlen=None):
        import struct
        head = struct.pack("<II", version, 48) + struct.pack("<IIIIIIIIII", 3, 2, 2, 0, off, len(data) if dlen is None else dlen,
                                                              0, 0, 0, 0)
        return head + data

    def test_reads_where_the_descriptor_says(self):
        from stellarhub.engine import monitor
        log = bytes(range(256)) * 2
        self.assertEqual(monitor._nvme_payload(self.answer(log), 512), log)

    def test_a_short_or_odd_answer_is_not_read_as_zeros(self):
        from stellarhub.engine import monitor
        log = bytes(512)
        self.assertIsNone(monitor._nvme_payload(self.answer(log, version=0), 512))     # not a descriptor
        self.assertIsNone(monitor._nvme_payload(self.answer(log, off=8), 512))         # data offset inside the header
        self.assertIsNone(monitor._nvme_payload(self.answer(log, dlen=0), 512))        # no data
        self.assertIsNone(monitor._nvme_payload(self.answer(log)[:300], 512))          # cut short by the driver
        self.assertIsNone(monitor._nvme_payload(b"\x30\x00", 512))
        self.assertEqual(len(monitor._nvme_payload(self.answer(log[:256], dlen=256), 512)), 256)  # less, as it says


class _Dev:
    def __init__(self, iid, problem, **p):
        self.iid, self.problem, self.p = iid, problem, p

    def prop(self, k):
        return self.p.get(k)


@windows_only   # Live Monitor > Health: the event log and Device Manager (caps monitor.health)
class MonitorHealthTests(unittest.TestCase):
    DEVS = [_Dev("USB\\A\\1", 0, cls="USB", desc="Generic USB Hub"),
            _Dev("USB\\B\\2", 43, cls="USB", desc="Unknown USB Device (Device Descriptor Request Failed)"),
            _Dev("PCI\\C\\3", 0, cls="Display", friendly="NVIDIA GeForce RTX 5070 Laptop GPU", desc="x"),
            _Dev("ROOT\\D\\4", 28, desc="Some device"),          # no driver, no class
            _Dev("ROOT\\E\\5", None, cls="System", desc="??")]   # its status could not be read: not counted as OK

    def test_devices_as_the_script_gave_them(self):
        from stellarhub.engine import monitor
        with mock.patch.object(drivers, "present_devices", lambda: iter(self.DEVS)):
            errs, classes = monitor._health_devices()
        self.assertEqual(errs, [{"name": "Unknown USB Device (Device Descriptor Request Failed)", "code": 43, "cls": "USB", "id": "USB\\B\\2"},
                                {"name": "Some device", "code": 28, "cls": None, "id": "ROOT\\D\\4"}])
        self.assertEqual(sorted((c["cls"], c["n"], c["bad"]) for c in classes),
                         [("", 1, 1), ("Display", 1, 0), ("System", 1, 1), ("USB", 2, 1)])

    def test_only_the_events_are_asked_to_powershell(self):
        from stellarhub.engine import monitor
        ev = [{"src": "disk", "id": 7, "level": 2, "t": "2026-11-28T10:00:00+01:00", "msg": "bad block"}] * 2
        scripts = []

        def fake_ps(script, timeout=90, as_list=False):
            scripts.append(script)
            return ev
        from stellarhub.engine import wevt
        with mock.patch.object(drivers, "present_devices", lambda: iter(self.DEVS)), \
                mock.patch.object(wevt, "events", side_effect=OSError("event log can't be read")), \
                mock.patch.object(monitor, "ps_json", fake_ps):
            r = monitor.health()
        self.assertEqual(scripts, [monitor._EVENTS_PS])     # only when the event log can't be read in this process
        self.assertEqual(len(r["errors"]), 2)
        self.assertEqual([(e["id"], e["count"]) for e in r["events"]], [(7, 2)])
        self.assertIsInstance(r["fastStartup"], bool)

    def test_no_powershell_when_the_event_log_can_be_read(self):
        from stellarhub.engine import monitor, wevt
        rows = [{"src": "disk", "id": 7, "level": 2, "filetime": 134406399900747788, "msg": "bad block\r\nmore"}] * 2
        with mock.patch.object(drivers, "present_devices", lambda: iter(self.DEVS)), \
                mock.patch.object(wevt, "events", return_value=rows), \
                mock.patch.object(monitor, "ps_json", side_effect=AssertionError("no PowerShell")):
            r = monitor.health()
        self.assertEqual([(e["id"], e["count"], e["msg"]) for e in r["events"]], [(7, 2, "bad block")])

    def test_the_whole_script_when_setupapi_fails(self):
        from stellarhub.engine import monitor
        whole = {"errors": [], "classes": [{"cls": "USB", "n": 3, "bad": 0}], "events": [], "boot": None, "fastStartup": False}

        def boom():
            raise OSError("SetupDiGetClassDevs failed")
        with mock.patch.object(drivers, "present_devices", boom), \
                mock.patch.object(monitor, "ps_json", lambda s, timeout=90, as_list=False: whole if s == monitor._HEALTH_PS else []):
            self.assertEqual(monitor.health()["classes"], whole["classes"])


class ConsoleDecodeTests(unittest.TestCase):
    def test_utf16_lines_read_one_by_one_stay_aligned(self):
        from stellarhub.engine import ps
        text = "\r\r\nDebe ser administrador con una sesión\r\r\nutilidad sfc.\r\r\nПроверка 100%\r\n"
        raw = text.encode("utf-16-le")
        lines, start = [], 0
        while start < len(raw):   # what run()'s reader does: readline() on b"\n"
            end = raw.find(b"\n", start)
            end = len(raw) if end < 0 else end + 1
            lines.append(raw[start:end])
            start = end
        wide = {}
        self.assertEqual("".join(ps._decode(x, "utf-8", wide) for x in lines), text)
        self.assertTrue(wide["on"])
        self.assertEqual(ps._decode(raw, "utf-8"), text)                 # a whole output, as before
        self.assertEqual(ps._decode("plain ñ\r\n".encode("utf-8"), "utf-8"), "plain ñ\r\n")


@unittest.skipUnless(__import__("os").name == "nt", "Windows only")
class DiskBenchInFlightTests(unittest.TestCase):
    """A disk test that fails while requests are in flight cancels them and collects their completions before it
    frees their buffers (the disk would otherwise write into freed memory). It writes a small temp file only."""

    def test_an_error_mid_run_drains_the_requests_first(self):
        import os
        import shutil
        import tempfile
        from stellarhub.engine import benchmark as B
        d = tempfile.mkdtemp(prefix="shb_r9b_")
        self.addCleanup(shutil.rmtree, d, True)
        real = B.k32.GetQueuedCompletionStatusEx
        calls = []

        def first_one_times_out(*a):
            calls.append(1)
            return False if len(calls) == 1 else real(*a)

        class Job:
            cancelled = False

            def progress(self, *a, **k):
                pass

            def check(self):
                pass

            def stop(self):
                raise RuntimeError("stop")
        leaked = len(B._LEAKED)
        with mock.patch.dict(os.environ, {"TEMP": d}), \
                mock.patch.object(B.k32, "GetQueuedCompletionStatusEx", first_one_times_out):
            with self.assertRaises(OSError):
                B.disk(Job(), d[:2], 64, 0.05)
        self.assertGreater(len(calls), 1)            # the drain asked for the completions
        self.assertEqual(len(B._LEAKED), leaked)     # every request came back: the buffers were freed
        self.assertEqual([f for f in os.listdir(d) if f.startswith(B.TMP_PREFIX)], [])


@windows_only   # HWiNFO's shared memory (engine/sensors.py)
class HwinfoHeaderTests(unittest.TestCase):
    def test_a_header_that_points_gigabytes_away_is_not_read(self):
        import struct
        from stellarhub.engine import sensors
        head = b"SiWH" + struct.pack("<IIq", 2, 0, 0) + struct.pack("<IIIIII", 44, 0, 0, 0xF0000000, 316, 3)
        asked = []

        def shared(name, size):
            asked.append(size)
            return head if size == 44 else None
        with mock.patch.object(sensors, "_read_shared", shared):
            self.assertIsNone(sensors.hwinfo())
        self.assertEqual(asked, [44])


@windows_only   # the updater and App Hangar (winget)
class BusyWaitFlagTests(unittest.TestCase):
    """While an update or install waits for another installation to finish, its row says so: items[i]["wait"] is
    True (st stays "down") and goes back to False when it runs again or ends. Nothing runs: winget is mocked."""

    class Job:
        cancelled = False

        def __init__(self):
            self.data, self.seen = {}, []

        def progress(self, pct=None, text=None, force=False, **data):
            self.data.update(data)
            if "items" in data:
                self.seen.append([dict(s) for s in data["items"]])

        def log(self, line):
            pass

        def check(self):
            pass

    def test_program_updater(self):
        from stellarhub.engine import updater as u
        job, at_run = self.Job(), []
        codes = iter([0x8A150102, 0x8A150102, 0])

        def stream(*a, **k):
            at_run.append(job.data["items"][0].get("wait"))
            return next(codes), ""
        with mock.patch.object(u, "_exe", return_value="winget.exe"), mock.patch.object(u, "_stream", stream), \
                mock.patch.object(u, "_BUSY_WAIT", 0):
            r = u.install(job, [{"kind": "winget", "wid": "Foo.Bar", "name": "Foo"}])
        self.assertEqual(r["items"][0]["st"], "done")
        self.assertEqual(at_run, [None, False, False])         # never marked waiting while winget runs
        waits = [s[0] for s in job.seen if s[0].get("wait")]
        self.assertEqual(len(waits), 2)                          # once per busy answer
        self.assertTrue(all(s["st"] == "down" for s in waits))
        self.assertFalse(r["items"][0]["wait"])

    def test_program_updater_out_of_tries_ends_not_waiting(self):
        from stellarhub.engine import updater as u
        job = self.Job()
        with mock.patch.object(u, "_exe", return_value="winget.exe"), \
                mock.patch.object(u, "_stream", return_value=(0x8A150102, "")), mock.patch.object(u, "_BUSY_WAIT", 0):
            r = u.install(job, [{"kind": "winget", "wid": "Foo.Bar", "name": "Foo"}])
        self.assertEqual(r["items"][0]["st"], "fail")
        self.assertFalse(r["items"][0].get("wait"))

    def test_app_hangar(self):
        from stellarhub.engine import hangar as h, updater as u
        job, at_run = self.Job(), []
        codes = iter([0x8A150102, 0])

        def run(cmd, on_text=None, job=None, timeout=None):
            at_run.append(job.data["items"][0].get("wait"))
            return next(codes), ""
        old = h.RUNNER
        h.RUNNER = run
        self.addCleanup(setattr, h, "RUNNER", old)
        with mock.patch.object(u, "_BUSY_WAIT", 0), mock.patch.object(h, "_history_add", lambda *a: None):
            r = h.install(job, [{"id": "Wait.App", "name": "Wait"}], {})
        self.assertEqual(r["items"][0]["st"], "done")
        self.assertEqual(at_run, [None, False])
        waits = [s[0] for s in job.seen if s[0].get("wait")]
        self.assertTrue(waits and all(s["st"] == "down" for s in waits))
        self.assertFalse(r["items"][0]["wait"])


@windows_only   # Autopilot (Scheduled Tasks)
class AutopilotRestartTests(unittest.TestCase):
    """start() right after stop() (a Windows shutdown that was called off): the scheduler runs again, with one checking
    thread and one worker taking routines. No routine of the user's runs: the check and the run are stand-ins."""

    def setUp(self):
        import threading
        from stellarhub.engine import autopilot as A
        self.A = A
        self.saved = (A._thread, A._worker_thread, A._stop, list(A._queue))
        self.ticks, self.runs, self.release = [], [], threading.Event()
        A._queue.clear()
        A._thread, A._worker_thread, A._stop = None, None, threading.Event()
        for p in (mock.patch.object(A, "_tick", lambda: self.ticks.append(1)),
                  mock.patch.object(A, "restore_mute", lambda: None),
                  mock.patch.object(A, "TICK", 0.05),
                  mock.patch.object(A, "run", self.fake_run)):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.restore)

    def fake_run(self, job, rid, manual, routine, reason):
        self.runs.append(rid)
        if rid == "slow":
            self.release.wait(10)
        return {}

    def restore(self):
        A = self.A
        A.stop()
        self.release.set()
        for t in (A._thread, A._worker_thread):
            if t:
                t.join(3)
        A._thread, A._worker_thread, A._stop = self.saved[:3]
        A._queue[:] = self.saved[3]

    def alive(self, name):
        import threading
        return [t for t in threading.enumerate() if t.name == name and t.is_alive()]

    def test_start_right_after_stop_runs_again(self):
        import time
        A = self.A
        A.start()
        A.stop()
        A.start()                               # at once: the old threads may not have seen the stop yet
        self.assertTrue(A.status()["running"])
        self.assertFalse(A._stop.is_set())
        n = len(self.ticks)
        time.sleep(0.3)
        self.assertGreater(len(self.ticks), n)  # it really checks again
        self.assertEqual(len(self.alive("autopilot")), 1)
        self.assertEqual(len(self.alive("autopilot-worker")), 1)
        A.start()                               # a second start while running changes nothing
        self.assertEqual(len(self.alive("autopilot")), 1)

    def test_a_worker_busy_with_a_routine_never_takes_another_after_the_restart(self):
        import time
        A = self.A
        A.start()
        with A._lock:
            A._queue.append(("slow", {}, True, "", 1))
        for _ in range(100):
            if self.runs:
                break
            time.sleep(0.02)
        old_worker = A._worker_thread
        A.stop()
        A.start()
        with A._lock:
            A._queue.append(("next", {}, True, "", 1))
        for _ in range(100):                     # the new worker takes it while the old one is still busy
            if "next" in self.runs:
                break
            time.sleep(0.02)
        self.assertEqual(self.runs, ["slow", "next"])
        self.release.set()
        old_worker.join(5)
        self.assertFalse(old_worker.is_alive())  # it ended after its routine instead of taking another one
        self.assertEqual(len(self.alive("autopilot-worker")), 1)
        self.assertEqual(self.runs.count("next"), 1)


@windows_only   # Autopilot and the remover's quarantine
class AutopilotQuarantineStepTests(unittest.TestCase):
    """The "empty old quarantine" step counts only the sessions really deleted: one still waiting for the restart
    that moves its files in is kept (quarantine_delete returns False) and said so. Nothing is deleted: stand-ins."""

    class Job:
        def __init__(self):
            self.logs = []

        def log(self, line):
            self.logs.append(line)

        def check(self):
            pass

    def step(self, sessions, waiting):
        from stellarhub.engine import autopilot as A
        old = "2020-01-01T00:00:00"
        deleted = []

        def call(mod, fn, *args):
            if fn == "quarantine_list":
                return [{"id": sid, "created": old} for sid in sessions] + [{"id": "new", "created": __import__("time").time()}]
            if fn == "quarantine_delete":
                if args[0] in waiting:
                    return False
                deleted.append(args[0])
                return True
        job = self.Job()
        with mock.patch.object(A, "_call", call):
            kind, msg, _gb, _upd = A._act(job, {"k": "quar", "p": {"age": 14}}, {})
        return kind, A._en(msg), deleted, job.logs

    def test_kept_sessions_are_not_counted(self):
        kind, msg, deleted, logs = self.step(["a", "b", "c"], {"b"})
        self.assertEqual((kind, msg, deleted), ("ok", "2 quarantine entries removed", ["a", "c"]))
        self.assertEqual(logs, ["Restart the PC first: some files are still waiting to be moved to the quarantine"])

    def test_only_waiting_sessions(self):
        kind, msg, deleted, logs = self.step(["b"], {"b"})
        self.assertEqual((kind, deleted), ("ok", []))
        self.assertEqual(msg, "Restart the PC first: some files are still waiting to be moved to the quarantine")

    def test_nothing_waiting_reads_as_before(self):
        _k, msg, deleted, logs = self.step(["a"], set())
        self.assertEqual((msg, deleted, logs), ("1 quarantine entry removed", ["a"], []))


class DgpuPowerStateTests(unittest.TestCase):
    def test_the_state_of_a_card_named_differently_by_device_manager(self):
        from stellarhub.engine import telemetry as t
        states = {"Intel(R) UHD Graphics": 1, "NVIDIA GeForce RTX 5070 Laptop GPU": 4}
        self.assertEqual(t._power_state_of("NVIDIA GeForce RTX 5070 Laptop GPU", states), 4)
        self.assertEqual(t._power_state_of("NVIDIA GeForce RTX 5070 Laptop", states), 4)     # another spelling: same maker
        self.assertIsNone(t._power_state_of("Intel(R) RaptorLake-S Mobile Graphics Controller", states))
        two = {"NVIDIA GeForce RTX 3090": 1, "NVIDIA GeForce RTX 3080": 4}
        self.assertIsNone(t._power_state_of("NVIDIA GeForce RTX 3090 Ti", two))             # which one? not guessed
        amd = {"AMD Radeon(TM) Graphics": 1, "AMD Radeon RX 7600S": 4}
        self.assertEqual(t._power_state_of("AMD Radeon RX 7600S Graphics", amd), 4)          # the dedicated one
        self.assertIsNone(t._power_state_of("x", {}))


RU_LOG = "\r\n".join([
    "=== Ведение журнала начато: 28.11.2026  19:40:01 ===",
    "Информация 1603. Файл C:\\Program Files\\Foxit Software\\Foxit PDF Editor\\FoxitPDFEditor.exe используется "
    "следующим процессом: Имя: FoxitPDFEditor, Идентификатор: 5400, Заголовок окна: \"Foxit PDF Editor\". "
    "Закройте это приложение и повторите попытку.",
    "Ошибка 1920. Не удалось запустить службу \"Foxit PDF Editor Update Service\" (FoxitPDFEditorUpdateService).",
    "Действие завершено 19:41:07: InstallPDFPrinterWin8.0D75A8F9_7D69_45B2_8FCA_D8FCA48808A3. Возвращенное значение 3.",
    "Действие завершено 19:41:08: INSTALL. Возвращенное значение 3.",
    "MSI (s) (A4:B8) [19:41:09:120]: Продукт: Foxit PDF Editor -- Ошибка установки.",
])


class RussianMsiLogTests(unittest.TestCase):
    def test_a_russian_log_names_the_step_the_process_and_the_errors(self):
        from stellarhub.engine import wingetfail as w
        r = w.parse_msi_log(RU_LOG)
        self.assertEqual(r["held"], [{"name": "FoxitPDFEditor", "pid": 5400}])
        self.assertEqual(r["action"], "InstallPDFPrinterWin8")
        self.assertEqual(r["errors"], [1920])
        self.assertEqual(r["product"], "Foxit PDF Editor")
        self.assertTrue(r["failed"])

    def test_the_held_word_before_the_number_may_be_long(self):
        from stellarhub.engine import wingetfail as w
        for word in ("Id", "id.", "Kennung", "Идентификатор", "Ид."):
            line = f"Info 1603. The file C:\\A\\b.exe is being held in use by the following process: Name: Bee, {word}: 77, Window Title: 'x'."
            self.assertEqual(w.parse_msi_log(line)["held"], [{"name": "Bee", "pid": 77}], word)

    @windows_only   # Windows' ANSI code page
    def test_an_ansi_log_is_read_with_windows_code_page(self):
        from stellarhub.engine import wingetfail as w
        raw = RU_LOG.encode("cp1251")
        with mock.patch.object(w, "_ansi", return_value="cp1251"):
            self.assertEqual(w.decode(raw), RU_LOG)
        self.assertEqual(w.decode("Café".encode("cp1252")), "Café".encode("cp1252").decode(w._ansi(), "replace"))

    def test_utf8_cut_in_the_middle_of_a_character(self):
        from stellarhub.engine import wingetfail as w
        raw = ("Продукт: Ёлка -- Ошибка установки.\r\n" * 3).encode("utf-8")
        tail = w.decode(raw[1:], cut=True)                        # a tail that starts inside "П"
        self.assertTrue(tail.startswith("родукт: Ёлка"), tail[:20])
        head = w.decode(raw[:len(raw) - 40], cut=True)            # a head cut inside a Cyrillic letter
        self.assertTrue(head.startswith("Продукт: Ёлка") and "�" not in head and "Ð" not in head, head)
        self.assertEqual(w.decode(raw), raw.decode("utf-8"))      # a whole log is decoded strictly

    def test_a_huge_russian_utf8_log_keeps_its_summary(self):
        import os
        import shutil
        import tempfile
        from stellarhub.engine import wingetfail as w
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        p = os.path.join(d, "big.log")
        with open(p, "wb") as fh:
            fh.write(("Свойство: ЗНАЧЕНИЕ = 1\r\n" * 3000 + RU_LOG).encode("utf-8"))
        for limit in (40001, 40002, 40003):  # every cut position inside a two-byte letter
            r = w.parse_msi_log(w.read_log(p, limit=limit))
            self.assertEqual((r["product"], r["action"]), ("Foxit PDF Editor", "InstallPDFPrinterWin8"), limit)


if __name__ == "__main__":
    unittest.main()
