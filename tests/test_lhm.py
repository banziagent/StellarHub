"""The processor's temperature through PawnIO + LibreHardwareMonitorLib (engine/lhm.py, pendientes #21).

Nothing here installs PawnIO or any driver: the driver's presence, administrator mode and winget are stand-ins. The
real library is loaded once (test_real_library_without_the_driver) the way the app loads it, with the driver
pretended running: without the driver it must answer "no temperature" cleanly."""
import hashlib
import os
import re
import subprocess
import sys
import time
import unittest
from unittest import mock

from stellarhub.engine import hangar, lhm, sensors

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VENDOR = os.path.join(ROOT, "stellarhub", "vendor", "lhm")
SHIPPED = {  # SHA-256, as NOTICE.txt lists them (nuget.org packages, checked when they were added)
    "LibreHardwareMonitorLib.dll": "6ebc194316536ba61af5be24508ad9fcbb2ecc685e716c12e787c79530f66bf0",
    "System.Memory.dll": "d5e8e4866f9cfa66f7765660f84b210198893e55335487afe5ebda342c0e913d",
    "System.Buffers.dll": "2d78d770c9cb997199154ae8c018b9f1d1efbc86729f7264dde6dbad2a12cac3",
    "System.Runtime.CompilerServices.Unsafe.dll": "08cbd7278b66f1e68425a82d4b97181a4130d93e3dd91831407aba7212ccdacf",
    "System.Numerics.Vectors.dll": "20c2fa81b8c70d651099d762954f285fd4f942e63b2d7217c145dab8d4b2f4c9",
}


def _text(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _bytes(path):
    with open(path, "rb") as fh:
        return fh.read()


class FakeSensor:
    def __init__(self, kind, name, value):
        self.SensorType, self.Name, self.Value = kind, name, value


class FakeHw:
    def __init__(self, sensors=(), sub=(), boom=False):
        self.Sensors, self.SubHardware, self.boom, self.updates = list(sensors), list(sub), boom, 0

    def Update(self):
        self.updates += 1
        if self.boom:
            raise RuntimeError("the library threw")


class FakePc:
    closed = 0

    def Close(self):
        FakePc.closed += 1


class Types:
    Temperature, Fan, Load = "Temperature", "Fan", "Load"


def fake_open(cpus, boards=()):
    """Stands in for lhm._open: a 'loaded' library with these hardware items."""
    calls = []

    def _open():
        calls.append(1)
        lhm._st.update(pc=FakePc(), cpus=list(cpus), boards=list(boards), types=Types, opened=True, error=None)
        return True
    return _open, calls


class Base(unittest.TestCase):
    def setUp(self):
        lhm.close()
        lhm.forget()
        lhm._st.update(error=None, last=None)
        sensors._last.update(at=-1e9, val=(None, None))
        self.addCleanup(lhm.close)
        self.addCleanup(lhm.forget)

    def driver(self, installed=True, running=True, admin=True):
        p = mock.patch.object(lhm, "pawnio", lambda fresh=False: {"installed": installed, "running": running, "version": "2.2.0" if installed else None})
        a = mock.patch.object(lhm, "elevated", lambda: admin)
        p.start(), a.start()
        self.addCleanup(p.stop), self.addCleanup(a.stop)


class ShippedLibrary(unittest.TestCase):
    def test_the_files_are_the_verified_ones(self):
        for name, digest in SHIPPED.items():
            self.assertEqual(hashlib.sha256(_bytes(os.path.join(VENDOR, name))).hexdigest(), digest, name)
        notice = _text(os.path.join(VENDOR, "NOTICE.txt"))
        for name, digest in SHIPPED.items():
            self.assertIn(f"{digest}  {name}", notice)
        for lic in ("LICENSE-MPL-2.0.txt", "LICENSE-MIT-dotnet.txt", "LICENSE-LGPL-2.1-PawnIO-modules.txt"):
            self.assertTrue(os.path.getsize(os.path.join(VENDOR, lic)) > 1000, lic)
        self.assertIn("Mozilla Public License Version 2.0", _text(os.path.join(VENDOR, "LICENSE-MPL-2.0.txt")))

    def test_no_winring0_only_pawnio(self):
        """The library carries no WinRing0 (or any .sys driver) and only PawnIO's device and signed modules."""
        b = _bytes(os.path.join(VENDOR, "LibreHardwareMonitorLib.dll"))
        for s in ("WinRing0", "Ring0", "OpenLibSys", "inpout", ".sys"):
            self.assertNotIn(s.encode(), b, s)
            self.assertNotIn(s.encode("utf-16-le"), b, s)
        self.assertIn("\\\\?\\GLOBALROOT\\Device\\PawnIO".encode("utf-16-le"), b)
        self.assertIn(b"LibreHardwareMonitor.Resources.PawnIo.IntelMSR.bin", b)
        self.assertIn(b"LibreHardwareMonitor.Resources.PawnIo.AMDFamily17.bin", b)
        for dep in ("HidSharp", "DiskInfoToolkit", "RAMSPDToolkit", "BlackSharp"):  # not shipped: never opened groups
            self.assertFalse([f for f in os.listdir(VENDOR) if f.startswith(dep)], dep)

    def test_packaged_and_credited(self):
        spec = _text(os.path.join(ROOT, "packaging", "StellarHub.spec"))
        self.assertIn('os.path.join(ROOT, "stellarhub", "vendor", "lhm")', spec)
        readme = _text(os.path.join(ROOT, "README.md"))
        self.assertIn("LibreHardwareMonitorLib", readme)
        self.assertIn("stellarhub/vendor/lhm/NOTICE.txt", readme)
        self.assertTrue(os.path.isfile(os.path.join(lhm.vendor_dir(), lhm.DLL)))


class Picking(unittest.TestCase):
    def test_intel(self):
        r = [("Core Max", 71.0), ("Core Average", 60.0), ("P-Core #1", 66.0), ("CPU Package", 69.4),
             ("P-Core #1 Distance to TjMax", 34.0)]
        self.assertEqual(lhm.pick_cpu(r), 69)
        self.assertEqual(lhm.pick_cpu([x for x in r if x[0] != "CPU Package"]), 71)
        self.assertIsNone(lhm.pick_cpu([("P-Core #1 Distance to TjMax", 34.0)]))

    def test_amd(self):
        r = [("CCD1 (Tdie)", 58.0), ("CCDs Max (Tdie)", 61.0), ("Core (Tctl/Tdie)", 63.2), ("CCDs Average (Tdie)", 55.0)]
        self.assertEqual(lhm.pick_cpu(r), 63)
        self.assertEqual(lhm.pick_cpu(r[:2]), 61)

    def test_implausible_or_missing_values(self):
        self.assertIsNone(lhm.pick_cpu([("CPU Package", None), ("Core Max", 0.0), ("Core Average", 255.0)]))
        self.assertEqual(lhm.pick_cpu([("CPU Package", None), ("Core Max", 52.0)]), 52)
        self.assertEqual(lhm.pick_cpu([("CPU Package", 50.0), ("CPU Package", 57.0)]), 57)  # two sockets: the hotter

    def test_fan_only_when_the_board_names_it(self):
        self.assertIsNone(lhm.pick_fan([("Fan #1", 1200.0), ("Fan #2", 900.0)]))
        self.assertEqual(lhm.pick_fan([("Fan #1", 1200.0), ("CPU Fan", 1480.4)]), 1480)
        self.assertIsNone(lhm.pick_fan([("CPU OPT", 1000.0), ("CPU Fan", 0.0), ("CPU Fan", None)]))


class Reading(Base):
    def test_not_elevated_never_loads_anything(self):
        self.driver(admin=False)
        op, calls = fake_open([])
        with mock.patch.object(lhm, "_open", op), mock.patch.object(lhm, "pawnio", side_effect=AssertionError("asked")):
            self.assertEqual(lhm.read(), (None, None))
        self.assertEqual(calls, [])

    def test_without_pawnio_nothing_is_loaded(self):
        for installed in (False, True):  # not installed / installed but not running (a restart to finish)
            self.driver(installed=installed, running=False)
            op, calls = fake_open([])
            with mock.patch.object(lhm, "_open", op):
                self.assertEqual(lhm.read(), (None, None))
            self.assertEqual(calls, [])

    def test_reads_once_loaded_and_reuses_the_computer(self):
        self.driver()
        cpu = FakeHw([FakeSensor("Temperature", "CPU Package", 64.6), FakeSensor("Load", "CPU Total", 9.0)])
        board = FakeHw(sub=[FakeHw([FakeSensor("Fan", "CPU Fan", 1320.0), FakeSensor("Temperature", "System", 40.0)])])
        op, calls = fake_open([cpu], [board])
        with mock.patch.object(lhm, "_open", op):
            self.assertEqual(lhm.read(), (65, 1320))
            cpu.Sensors[0].Value = 70.0
            self.assertEqual(lhm.read(), (70, 1320))
        self.assertEqual(len(calls), 1)
        self.assertEqual(cpu.updates, 2)
        self.assertEqual(lhm.status()["state"], "reading")

    def test_the_library_throwing_is_caught_and_retried_later(self):
        self.driver()
        op, calls = fake_open([FakeHw([FakeSensor("Temperature", "CPU Package", 60.0)], boom=True)])
        closed = FakePc.closed
        with mock.patch.object(lhm, "_open", op), mock.patch("builtins.print"):
            self.assertEqual(lhm.read(), (None, None))
            self.assertIsNone(lhm._st["pc"])
            self.assertEqual(FakePc.closed, closed + 1)
            self.assertIn("the library threw", lhm._st["error"])
            self.assertEqual(lhm.read(), (None, None))  # not again right away
            self.assertEqual(len(calls), 1)
            self.assertEqual(lhm.status()["state"], "error")
            lhm._st["failed"] -= lhm.RETRY_S + 1  # ten minutes later
            lhm.read()
            self.assertEqual(len(calls), 2)

    def test_a_computer_that_fails_after_it_was_made_is_closed(self):
        """Open() failing halfway, or the hardware list throwing: the Computer (and PawnIO's handles it holds) is
        closed. It was a local until the end of _open, so _fail closed nothing and every retry, ten minutes apart,
        left one more open for the rest of the session."""
        import types
        closed = []

        class PC:
            IsCpuEnabled = IsMotherboardEnabled = False

            def __init__(self, where):
                self.where = where

            def Open(self):
                if self.where == "open":
                    raise RuntimeError("Open failed halfway")

            @property
            def Hardware(self):
                raise RuntimeError("enumeration failed")

            def Close(self):
                closed.append(self.where)
        hw = types.ModuleType("LibreHardwareMonitor.Hardware")
        hw.HardwareType, hw.SensorType = types.SimpleNamespace(Cpu=1, Motherboard=2), None
        fake_clr = types.SimpleNamespace(AddReference=lambda p: None)
        for where in ("open", "hardware"):
            hw.Computer = lambda w=where: PC(w)
            with mock.patch.dict(sys.modules, {"LibreHardwareMonitor": types.ModuleType("LibreHardwareMonitor"),
                                               "LibreHardwareMonitor.Hardware": hw}),                     mock.patch("stellarhub.dotnet.load", lambda: fake_clr),                     mock.patch.object(lhm.os.path, "isfile", return_value=True), mock.patch("builtins.print"):
                self.assertFalse(lhm._open())
            self.assertIsNone(lhm._st["pc"])
        self.assertEqual(closed, ["open", "hardware"])

    def test_open_failing_is_caught(self):
        self.driver()
        with mock.patch.object(lhm, "vendor_dir", lambda: os.path.join(ROOT, "no-such-folder")), mock.patch("builtins.print"):
            self.assertEqual(lhm.read(), (None, None))
        self.assertIn("FileNotFoundError", lhm._st["error"])

    def test_a_processor_without_sensors_is_not_asked_again(self):
        self.driver()
        cpu = FakeHw([FakeSensor("Load", "CPU Total", 9.0)])
        op, calls = fake_open([cpu])
        with mock.patch.object(lhm, "_open", op), mock.patch("builtins.print"):
            self.assertEqual(lhm.read(), (None, None))
            self.assertEqual(lhm.read(), (None, None))
        self.assertEqual(len(calls), 1)
        self.assertIsNone(lhm._st["pc"])
        self.assertEqual(lhm.status()["state"], "unsupported")
        lhm.forget()  # after an install it is tried again
        self.assertFalse(lhm._st["unsupported"])

    def test_driver_gone_closes_the_computer(self):
        self.driver()
        op, _ = fake_open([FakeHw([FakeSensor("Temperature", "CPU Package", 60.0)])])
        with mock.patch.object(lhm, "_open", op):
            lhm.read()
        self.assertIsNotNone(lhm._st["pc"])
        with mock.patch.object(lhm, "pawnio", lambda fresh=False: {"installed": False, "running": False, "version": None}):
            self.assertEqual(lhm.read(), (None, None))
        self.assertIsNone(lhm._st["pc"])

    def test_close_is_safe_any_time(self):
        lhm.close()
        lhm.close()
        sensors.close()


class Order(Base):
    """engine/sensors.py asks PawnIO last, and only when nothing cheaper answered."""

    def nothing_else(self):
        ps = [mock.patch.object(sensors, "hwinfo", lambda: None), mock.patch.object(sensors, "coretemp", lambda: None),
              mock.patch.object(sensors, "wmi_monitor", lambda: None), mock.patch.object(sensors, "amd_apu", lambda: None)]
        for p in ps:
            p.start()
            self.addCleanup(p.stop)

    def test_pawnio_last(self):
        self.nothing_else()
        with mock.patch.object(lhm, "read", lambda: (58, 1100)):
            self.assertEqual(sensors.cpu_temp(max_age=0), (58, "PawnIO"))
            self.assertEqual(sensors.peek_fan(), 1100)

    def test_a_cheaper_source_wins_and_the_library_is_not_asked(self):
        self.nothing_else()
        with mock.patch.object(sensors, "coretemp", lambda: 49), mock.patch.object(lhm, "read", side_effect=AssertionError("asked")):
            self.assertEqual(sensors.cpu_temp(max_age=0), (49, "Core Temp"))

    def test_lhm_raising_never_reaches_the_telemetry(self):
        self.nothing_else()
        with mock.patch.object(lhm, "read", side_effect=RuntimeError("boom")), mock.patch("builtins.print"):
            self.assertEqual(sensors.cpu_temp(max_age=0), (None, None))
            self.assertIsNone(sensors.peek_fan())

    def test_the_telemetry_closes_it_when_it_stops(self):
        src = _text(os.path.join(ROOT, "stellarhub", "engine", "telemetry.py"))
        stop = src[src.index("    def stop(self):"):src.index("    def _release_gpu")]
        self.assertIn("sensors.close()", stop)
        self.assertIn('"fanCpu": self._cpu_fan()', src)


class Status(Base):
    def test_states(self):
        cases = [((False, False, False), "not_installed"), ((False, False, True), "not_installed"),
                 ((True, False, True), "restart"), ((True, True, False), "need_admin"), ((True, True, True), "ready")]
        for (inst, run, admin), want in cases:
            with mock.patch.object(lhm, "pawnio", lambda fresh=False, i=inst, r=run: {"installed": i, "running": r, "version": None}), \
                    mock.patch.object(lhm, "elevated", lambda a=admin: a):
                s = lhm.status()
            self.assertEqual(s["state"], want, (inst, run, admin))
            self.assertEqual(s["elevated"], admin)
            self.assertEqual(s["page"], "https://pawnio.eu/")
        with mock.patch.object(lhm, "vendor_dir", lambda: os.path.join(ROOT, "no-such-folder")):
            self.assertEqual(lhm.status()["state"], "unavailable")

    def test_the_real_probe_is_read_only_and_quick(self):
        t0 = time.perf_counter()
        p = lhm.pawnio(fresh=True)
        self.assertLess(time.perf_counter() - t0, 1.0)
        self.assertEqual(set(p), {"installed", "running", "version"})
        self.assertIsNone(lhm._service_state("StellarHubNoSuchService"))
        self.assertIsNotNone(lhm._service_state("EventLog"))  # a service every Windows runs

    def test_exported_to_the_interface(self):
        self.assertEqual(lhm.EXPORTS, {"status"})
        self.assertEqual(lhm.JOBS, {"install"})


class Job:
    def __init__(self):
        self.cancelled, self.data, self.logs = False, {}, []

    def progress(self, *a, **k):
        pass

    def log(self, s):
        self.logs.append(s)


class Install(Base):
    def setUp(self):
        super().setUp()
        d = os.path.join(os.environ.get("TEMP", "."), f"sh_lhm_hangar_{os.getpid()}")
        p = mock.patch.dict(os.environ, {"STELLARHUB_HANGAR_DATA": d})
        p.start()
        self.addCleanup(p.stop)
        import shutil
        self.addCleanup(shutil.rmtree, d, True)

    def runner(self, code, out):
        cmds = []

        def run(cmd, on_text=None, job=None, timeout=None, **kw):
            cmds.append(cmd)
            for line in out.splitlines():
                on_text and on_text(line)
            return code, out
        p = mock.patch.object(hangar, "RUNNER", run)
        p.start()
        self.addCleanup(p.stop)
        return cmds

    def test_not_elevated_asks_for_administrator_mode_and_runs_nothing(self):
        with mock.patch.object(lhm, "elevated", lambda: False), mock.patch.object(hangar, "_dry", lambda opts=None: False), \
                mock.patch.object(hangar, "install", side_effect=AssertionError("installed")):
            self.assertEqual(lhm.install(Job()), {"ok": False, "needAdmin": True})

    def test_success_uses_the_hangar_command_and_looks_again(self):
        cmds = self.runner(0, "Found PawnIO [namazso.PawnIO] Version 2.2.0\nSuccessfully installed")
        lhm._st["unsupported"] = True
        with mock.patch.object(lhm, "elevated", lambda: True), \
                mock.patch.object(lhm, "pawnio", lambda fresh=False: {"installed": True, "running": True, "version": "2.2.0"}):
            r = lhm.install(Job())
        self.assertTrue(r["ok"])
        self.assertEqual(r["st"], "done")
        self.assertFalse(r["reboot"])
        self.assertEqual(r["status"]["state"], "ready")
        self.assertFalse(lhm._st["unsupported"])  # forget(): the driver is probed and the library tried again
        cmd = cmds[0]
        for a in ("install", "--id", "namazso.PawnIO", "--exact", "--source", "winget", "--silent",
                  "--accept-package-agreements", "--accept-source-agreements", "--disable-interactivity"):
            self.assertIn(a, cmd)
        self.assertEqual(cmd[cmd.index("--id") + 1], "namazso.PawnIO")
        self.assertEqual(cmd[cmd.index("--source") + 1], "winget")
        self.assertNotIn("--scope", cmd)

    def test_reboot_required(self):
        self.runner(0x8A150109, "Found PawnIO [namazso.PawnIO]\nRestart your PC to finish installation.")
        with mock.patch.object(lhm, "elevated", lambda: True), \
                mock.patch.object(lhm, "pawnio", lambda fresh=False: {"installed": True, "running": False, "version": "2.2.0"}):
            r = lhm.install(Job())
        self.assertTrue(r["ok"])
        self.assertTrue(r["reboot"])
        self.assertEqual(r["status"]["state"], "restart")

    def test_failure_is_explained(self):
        self.runner(0x8A150006, "Found PawnIO [namazso.PawnIO]\nInstaller failed with exit code: 1603")
        with mock.patch.object(lhm, "elevated", lambda: True), \
                mock.patch.object(lhm, "pawnio", lambda fresh=False: {"installed": False, "running": False, "version": None}):
            r = lhm.install(Job())
        self.assertFalse(r["ok"])
        self.assertEqual(r["st"], "fail")
        self.assertTrue(r["msg"])
        self.assertEqual(r["status"]["state"], "not_installed")


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class RealLibrary(unittest.TestCase):
    def test_real_library_without_the_driver(self):
        """The real load path in a fresh interpreter, the driver pretended running: LibreHardwareMonitorLib loads from
        stellarhub/vendor/lhm, opens the CPU and motherboard groups, and (with no PawnIO device to talk to) reports no
        temperature, cleanly; then closes. With PawnIO really installed and elevated, a plausible value is fine too."""
        code = r"""
import time
from stellarhub.engine import lhm
lhm.elevated = lambda: True
lhm.pawnio = lambda fresh=False: {"installed": True, "running": True, "version": "test"}
t0 = time.perf_counter(); r1 = lhm.read(); t1 = time.perf_counter(); r2 = lhm.read(); t2 = time.perf_counter()
print("RESULT", repr(r1), repr(r2), lhm._st["opened"], repr(lhm._st["error"]), round(t1 - t0, 3), round(t2 - t1, 4))
lhm.close(); print("CLOSED", lhm._st["pc"] is None)
"""
        r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        m = re.search(r"RESULT \((\S+), (\S+)\) \((\S+), (\S+)\) (\w+) (\S+) ([\d.]+) ([\d.]+)", r.stdout)
        self.assertTrue(m, r.stdout + r.stderr)
        t1 = None if m.group(1) == "None" else int(m.group(1))
        self.assertTrue(t1 is None or 15 < t1 < 125, m.group(0))
        self.assertEqual(m.group(5), "True", r.stdout)  # opened
        self.assertEqual(m.group(6), "None", r.stdout)  # no error
        self.assertLess(float(m.group(8)), 0.5)  # a reading once open: milliseconds
        self.assertIn("CLOSED True", r.stdout)


if __name__ == "__main__":
    unittest.main()
