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
                mock.patch.object(autopilot, "_wake", threading.Event()), \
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


if __name__ == "__main__":
    unittest.main()
