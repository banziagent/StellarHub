"""The engine at rest (round 4, light on modest PCs): nothing wakes up or writes to the disk on a timer to find that
nothing changed, and one telemetry sample asks Windows for its memory figures once. Everything lives in temp folders;
nothing runs for real."""
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from unittest import mock

from stellarhub import winmgr
from stellarhub.engine import autopilot, telemetry


class AutopilotWorkerSleeps(unittest.TestCase):
    """The worker sleeps until a run is queued (it looked at an empty queue every second, all day)."""

    def test_a_queued_run_starts_at_once_and_stop_ends_the_worker(self):
        stop = threading.Event()
        started = threading.Event()

        def fake_start(name, fn, *a, **k):
            started.set()
            fn(None)  # go(job): run() is mocked, done is set
            return "j1"
        with mock.patch.object(autopilot, "WORKER_IDLE", 3600), \
                mock.patch.object(autopilot, "_queue", []), \
                mock.patch.object(autopilot, "_wakes", set()), \
                mock.patch.object(autopilot, "_stop", stop), \
                mock.patch.object(autopilot, "_emit"), \
                mock.patch.object(autopilot, "run", return_value=None), \
                mock.patch.object(autopilot.jobs, "start", side_effect=fake_start):
            t = threading.Thread(target=autopilot._worker, args=(stop,), daemon=True)
            t.start()
            time.sleep(0.2)  # asleep on an empty queue
            self.assertFalse(started.is_set())
            self.assertTrue(autopilot._enqueue("r1", {"id": "r1"}, True, "test"))
            self.assertTrue(started.wait(2), "the queued run waited for the safety net instead of starting")
            autopilot.stop()
            t.join(2)
            self.assertFalse(t.is_alive(), "stop() did not wake the sleeping worker")


class AutopilotStateWrittenOnChange(unittest.TestCase):
    """The scheduler's check (every 10 s) saves state.json only when it changed something."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="sh_test_")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.sp = os.path.join(self.dir, "settings.json")
        self.write_settings([])
        for p in (mock.patch.object(autopilot, "_settings_path", return_value=self.sp),
                  mock.patch.object(autopilot, "fullscreen_state", return_value=0),
                  mock.patch.object(autopilot, "_TICK_HOOKS", []),
                  mock.patch.object(autopilot, "_enqueue", return_value=True)):
            p.start()
            self.addCleanup(p.stop)

    def write_settings(self, routines):
        with open(self.sp, "w", encoding="utf-8") as fh:
            json.dump({"autopilotRoutines": routines, "autopilotNotify": {"weekly": False, "noGame": False}}, fh)

    def ticks(self, n=3):
        real = autopilot._save_state
        with mock.patch.object(autopilot, "_save_state", side_effect=real) as save:
            for _ in range(n):
                autopilot._tick()
        return save.call_count

    def test_the_first_check_makes_the_file_and_the_quiet_ones_leave_it(self):
        self.assertEqual(self.ticks(3), 1)  # the file did not exist: made once, then nothing to save
        self.assertTrue(os.path.exists(autopilot._state_file()))
        self.assertEqual(self.ticks(3), 0)

    def test_a_check_that_changes_the_state_saves_it(self):
        self.ticks(1)
        st = autopilot._state()
        st["ev"]["gone:0:daily"] = 1  # a trigger that no longer exists: the check forgets it
        autopilot._save_state(st)
        self.assertEqual(self.ticks(1), 1)
        self.assertNotIn("gone:0:daily", autopilot._state()["ev"])

    def test_a_routine_that_fires_saves_what_it_saw(self):
        self.ticks(1)
        self.write_settings([{"id": "r1", "name": "R", "acts": [{"k": "wait"}], "triggers": [{"k": "boot"}]}])

        def fire(r, st, now, ctx):
            st["fired"]["r1:0:boot"] = 1
            return autopilot._m("it's time")
        with mock.patch.object(autopilot, "_check_triggers", side_effect=fire):
            self.assertEqual(self.ticks(1), 1)
        self.assertEqual(autopilot._state()["fired"].get("r1:0:boot"), 1)


class FreezeDetectorRests(unittest.TestCase):
    def test_slower_while_nothing_is_on_screen(self):
        self.assertEqual(winmgr._watch_pause(2.0, None, 10.0), 2.0)
        self.assertEqual(winmgr._watch_pause(2.0, lambda: False, 10.0), 2.0)
        self.assertEqual(winmgr._watch_pause(2.0, lambda: True, 10.0), 10.0)
        self.assertEqual(winmgr._watch_pause(2.0, lambda: 1 / 0, 10.0), 2.0)  # never stops watching

    def test_on_screen_is_any_window_of_stellarhub(self):
        from stellarhub.api import Api
        a = Api()
        self.assertTrue(a._on_screen())
        a._visible = False
        self.assertFalse(a._on_screen())                     # hidden in the tray
        a._visible, a._minimized = True, True
        self.assertFalse(a._on_screen())                     # minimized
        a._panel_shown = True
        self.assertTrue(a._on_screen())                      # the tray panel is open
        a._panel_shown, a._widget = False, object()
        self.assertTrue(a._on_screen())                      # the widget is open


class OneMemoryQueryPerSample(unittest.TestCase):
    """ram and ramTotal come from the sample's own GetPerformanceInfo, with psutil.virtual_memory()'s own formula."""

    def pi(self):
        p = telemetry._PerfInfo()
        p.PageSize, p.PhysicalTotal, p.PhysicalAvailable = 4096, 4_000_000, 1_500_000
        p.CommitTotal, p.CommitLimit, p.SystemCache, p.ProcessCount, p.ThreadCount = 2_000_000, 5_000_000, 300_000, 250, 3000
        return p

    def sample(self, pi):
        s = telemetry.Sampler.__new__(telemetry.Sampler)
        s._pdh = mock.Mock(value=mock.Mock(return_value=None), array=mock.Mock(return_value=[]))
        s._base_mhz, s._last_io, s._slow = None, None, {"ping": None, "wifiSignal": None}
        with mock.patch.object(telemetry, "_perf_info", return_value=pi), \
                mock.patch.object(telemetry.psutil, "virtual_memory",
                                  return_value=mock.Mock(total=16 * 2**30, available=4 * 2**30)) as vm, \
                mock.patch.object(s, "_battery", return_value={}), mock.patch.object(s, "_gpu", return_value={}), \
                mock.patch.object(s, "_cpu_temp", return_value={}), mock.patch.object(s, "_cpu_power", return_value=None), \
                mock.patch.object(s, "_cpu_fan", return_value=None):
            return s.sample(), vm.call_count

    def test_from_the_performance_info(self):
        out, calls = self.sample(self.pi())
        self.assertEqual(calls, 0)
        total, avail = 4_000_000 * 4096, 1_500_000 * 4096
        self.assertEqual(out["ram"], round((total - avail) / telemetry.GB, 2))
        self.assertEqual(out["ramTotal"], round(total / telemetry.GB, 1))
        self.assertEqual(out["ramCommit"], round(2_000_000 * 4096 / telemetry.GB, 2))

    def test_psutil_when_windows_did_not_answer(self):
        out, calls = self.sample(None)
        self.assertEqual(calls, 1)
        self.assertEqual(out["ram"], 12.0)
        self.assertEqual(out["ramTotal"], 16.0)


class SamplerSleepsWhileHidden(unittest.TestCase):
    def test_no_sample_while_nobody_looks_and_stop_ends_both_loops(self):
        s = telemetry.Sampler.__new__(telemetry.Sampler)
        s.active, s.rate, s.lite, s.ping_on = False, 0.25, False, False
        s._stop, s._wake, s._wake_slow = threading.Event(), threading.Event(), threading.Event()
        s._slow, s._acpi_missing = {"ping": None, "wifiSignal": None}, False
        s._wifi_probe = (time.monotonic(), False)   # (as __init__ leaves it, said "no Wi-Fi": the real one is not asked)
        s.sample = mock.Mock(return_value={})
        s.push = mock.Mock()
        s._release_gpu = mock.Mock()
        loops = [threading.Thread(target=s._loop, daemon=True), threading.Thread(target=s._slow_loop, daemon=True)]
        for t in loops:
            t.start()
        time.sleep(0.4)
        s.sample.assert_not_called()
        s.set_active(True)
        deadline = time.monotonic() + 3
        while not s.sample.called and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertTrue(s.sample.called, "set_active(True) did not wake the sampler")
        s.set_active(False)
        with mock.patch.dict("sys.modules", {"stellarhub.engine.sensors": mock.Mock()}):
            s.stop()
        for t in loops:
            t.join(3)
            self.assertFalse(t.is_alive(), "stop() did not end a sleeping loop")

class RememberedHashesAreLetGo(unittest.TestCase):
    """Storage's duplicate search remembers file hashes (about 1 KB each, up to 200,000) so a search run again is quick;
    HASHES_KEEP after the last search they are let go instead of staying for as long as the app runs."""

    def setUp(self):
        from stellarhub.engine import storage
        self.st = storage
        storage._HASHES.clear()
        self.addCleanup(storage._HASHES.clear)
        p = mock.patch.object(storage, "HASHES_KEEP", 0.15)
        p.start()
        self.addCleanup(p.stop)

    def search(self, during=None):
        def fake(job, min_mb, s):
            self.st._HASHES["c:\a.bin"] = ((1,), {"full": "x"})
            if during:
                during()
            return {"groups": []}
        with mock.patch.object(self.st, "_duplicates", side_effect=fake), mock.patch.object(self.st, "_get", return_value=None):
            self.st.duplicates(None)

    def test_kept_for_a_while_then_let_go(self):
        self.search()
        self.assertTrue(self.st._HASHES)               # a search again right away finds them
        time.sleep(0.5)
        self.assertFalse(self.st._HASHES)

    def test_never_while_a_search_runs_and_a_new_search_starts_the_wait_again(self):
        self.search(during=lambda: time.sleep(0.4))   # longer than HASHES_KEEP: nothing is let go meanwhile
        self.assertTrue(self.st._HASHES)
        time.sleep(0.08)
        self.search()                                  # the wait starts over
        time.sleep(0.1)
        self.assertTrue(self.st._HASHES)
        time.sleep(0.4)
        self.assertFalse(self.st._HASHES)



if __name__ == "__main__":
    unittest.main()
