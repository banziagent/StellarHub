"""Shutting down and restarting (3.4.0; issue #35, Discussion #39): engine/powerctl.py and the paths that used to restart
the PC by themselves. Nothing here touches this PC's power: shutdown.exe, sleep and AbortSystemShutdown are replaced
(and tests/__init__.py sets STELLARHUB_NO_POWER=1 for the whole run on top of that)."""
import os
import re
import shutil
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from unittest import mock

from stellarhub.engine import powerctl as P

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="powerctl_")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.runs, self.sleeps, self.aborts, self.events, self.notes, self.sheets = [], [], [], [], [], []
        self.abort_answers = []
        patches = [
            mock.patch.object(P, "_data_dir", lambda: self.dir),
            mock.patch.object(P, "_shutdown_exe", lambda args: self.runs.append(list(args)) or True),
            mock.patch.object(P, "_suspend", lambda: self.sleeps.append(1) or True),
            mock.patch.object(P, "_abort_api", self._abort),
            mock.patch.object(P, "_kick", lambda: None),   # the timer is stepped by hand (P._step)
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        P._plan = P._count = P._needed = P._notice = None
        P._installs.clear()
        P._guard_until = 0.0
        P._own = False
        P._loaded = True
        P._hooks.clear()
        P.attach(emit=lambda ev, d: self.events.append((ev, d)), notify=lambda text, title="", on_click=None: self.notes.append(text),
                 open_sheet=lambda k: self.sheets.append(k))
        self.addCleanup(P._hooks.clear)

    def _abort(self):
        self.aborts.append(time.monotonic())
        return self.abort_answers.pop(0) if self.abort_answers else False

    def kinds(self):
        return [d["kind"] for ev, d in self.events if ev == "powerctl"]


class Countdown(Base):
    def test_a_routine_restart_counts_down_on_screen_then_restarts_without_forcing(self):
        at = P.request("restart", 0, source="routine", name="Night")
        self.assertGreaterEqual(at - time.time(), P.MIN_COUNT - 1)   # never less than a minute's warning
        self.assertEqual(self.runs, [])                              # nothing runs yet
        self.assertIn("count", self.kinds())
        self.assertEqual(self.sheets, ["power"])                     # the window shows the countdown
        self.assertTrue(self.notes and "restart" in self.notes[0])
        with mock.patch.object(P.time, "time", return_value=at + 1):
            P._step()
        self.assertEqual(self.runs, [["/r", "/t", "0"]])             # /t 0: shutdown.exe implies /f above 0
        self.assertIsNone(P._count)

    def test_cancel_and_postpone(self):
        at = P.request("off", 60)
        P.postpone(10)
        self.assertGreaterEqual(P._count["at"] - time.time(), 599)
        self.assertFalse(P._count["shown"])                          # it shows again 5 minutes before the new time
        with mock.patch.object(P.time, "time", return_value=P._count["at"] - P.WARN + 1):
            P._step()
        self.assertTrue(P._count["shown"])
        P.cancel("count")
        self.assertIsNone(P._count)
        with mock.patch.object(P.time, "time", return_value=at + 3600):
            P._step()
        self.assertEqual(self.runs, [])

    def test_a_restart_waits_while_stellarhub_installs(self):
        at = P.request("restart", 60)
        P._installs.append("App")
        with mock.patch.object(P.time, "time", return_value=at + 1):
            P._step()
        self.assertEqual(self.runs, [])
        self.assertTrue(P._count["busy"])
        self.assertGreater(P._count["at"], at)
        P._installs.clear()
        with mock.patch.object(P.time, "time", return_value=P._count["at"] + 1):
            P._step()
        self.assertEqual(self.runs, [["/r", "/t", "0"]])

    def test_do_it_now_and_sleep(self):
        P.request("sleep", 60)
        with mock.patch.object(P.threading, "Thread") as th:
            self.assertTrue(P.act_now())
        th.assert_called_once()
        self.assertIs(th.call_args.kwargs["target"], P._suspend)
        self.assertEqual(self.runs, [])

    def test_never_runs_late(self):
        at = P.request("off", 60)
        with mock.patch.object(P.time, "time", return_value=at + 3 * 3600):   # the PC slept through it
            P._step()
        self.assertEqual(self.runs, [])
        self.assertIsNone(P._count)
        self.assertIn("missed", self.kinds())

    def test_restart_now_is_the_users_click(self):
        P.restart_needed("updater")
        self.assertIn("needed", self.kinds())
        self.assertEqual(self.runs, [])                              # asking is all it does
        P.restart_now()
        self.assertEqual(self.runs, [["/r", "/t", "0"]])
        self.assertIsNone(P._needed)


class Plan(Base):
    def test_at_a_time_once(self):
        st = P.schedule("off", "at", "23:30")
        p = st["plan"]
        self.assertEqual((p["what"], p["repeat"], p["time"]), ("off", "once", "23:30"))
        self.assertEqual(datetime.fromtimestamp(p["at"]).strftime("%H:%M"), "23:30")
        self.assertGreater(p["at"], time.time())
        # 5 minutes before: the countdown starts
        with mock.patch.object(P.time, "time", return_value=p["at"] - P.WARN + 2):
            P._step()
        self.assertTrue(P._count and P._count["plan"])
        self.assertEqual(self.sheets, ["power"])
        with mock.patch.object(P.time, "time", return_value=p["at"] + 1):
            P._step()
        self.assertEqual(self.runs, [["/s", "/t", "0"]])
        self.assertIsNone(P._plan)                                  # once: gone

    def test_in_minutes_and_bad_values(self):
        st = P.schedule("restart", "in", 30)
        self.assertAlmostEqual(st["plan"]["at"] - time.time(), 1800, delta=3)
        for args in (("nap", "in", 5), ("off", "in", 0), ("off", "in", 2000), ("off", "at", "25:00"), ("off", "at", "7"),
                     ("off", "soon", 1)):
            with self.assertRaises(ValueError, msg=args):
                P.schedule(*args)

    def test_daily_moves_to_the_next_day_after_running_cancelling_or_missing(self):
        p = P.schedule("off", "at", "22:00", "daily")["plan"]
        first = p["at"]
        with mock.patch.object(P.time, "time", return_value=first - 60):
            P._step()                                               # countdown on
        P.cancel("count")                                           # Cancel in the countdown: only today
        self.assertIsNotNone(P._plan)
        self.assertAlmostEqual(P._plan["at"] - first, 86400, delta=3700)   # (a DST change moves it an hour)
        self.assertEqual(datetime.fromtimestamp(P._plan["at"]).strftime("%H:%M"), "22:00")
        second = P._plan["at"]
        with mock.patch.object(P.time, "time", return_value=second + 4 * 3600):
            P._step()                                               # the PC was off: not run, moved on
        self.assertEqual(self.runs, [])
        self.assertGreater(P._plan["at"], second)
        P.cancel("plan")
        self.assertIsNone(P._plan)

    def test_postponing_a_plan_moves_its_time(self):
        p = P.schedule("restart", "in", 4)["plan"]
        with mock.patch.object(P.time, "time", return_value=time.time()):
            P._step()
        self.assertTrue(P._count)
        P.postpone(10)
        self.assertAlmostEqual(P._plan["at"], P._count["at"], delta=1)
        self.assertGreater(P._plan["at"], p["at"])

    def test_saved_and_read_back(self):
        P.schedule("off", "at", "23:00", "daily")
        P._plan = None
        P._loaded = False
        P._load()
        self.assertEqual((P._plan["what"], P._plan["repeat"]), ("off", "daily"))


class HandOver(Base):
    def test_quitting_hands_the_shutdown_to_windows_and_the_next_start_takes_it_back(self):
        p = P.schedule("off", "in", 60)["plan"]
        secs = P.quit_hand_over()
        self.assertAlmostEqual(secs, 3600, delta=5)
        self.assertEqual(self.runs[0][:2], ["/s", "/t"])
        self.assertAlmostEqual(int(self.runs[0][2]), 3600, delta=5)
        self.assertEqual(self.runs[0][3], "/c")
        self.assertTrue(P._own)                                     # the guard leaves Windows' countdown alone now
        P._plan = None
        P._loaded = False
        P.start()                                                   # StellarHub opens again
        self.assertEqual(len(self.aborts), 1)                       # Windows' countdown stopped: StellarHub's own again
        self.assertEqual(P._plan["at"], p["at"])
        self.assertNotIn("handed", P._plan)
        self.assertFalse(P._own)

    def test_sleep_and_nothing_are_not_handed_over(self):
        self.assertIsNone(P.quit_hand_over())
        P.schedule("sleep", "in", 10)
        self.assertIsNone(P.quit_hand_over())
        self.assertEqual(self.runs, [])


class Guard(Base):
    def test_a_restart_started_during_an_install_is_stopped_and_told(self):
        self.abort_answers = [False, True]
        with mock.patch.object(P, "POLL", .01), mock.patch.object(P, "GRACE", .2):
            with P.guard("Some App"):
                self.assertTrue(P.installing())
                deadline = time.monotonic() + 5
                while len(self.aborts) < 3 and time.monotonic() < deadline:
                    time.sleep(.01)
            self.assertFalse(P.installing())
            time.sleep(.4)
        self.assertIn("stopped", self.kinds())
        self.assertEqual(len(self.notes), 1)
        self.assertIn("installer tried to restart", self.notes[0])
        self.assertEqual(P._needed["source"], "stopped")
        n = len(self.aborts)
        time.sleep(.2)
        self.assertEqual(len(self.aborts), n)                       # the watcher ended after the grace time
        self.assertEqual(self.runs, [])

    def test_its_own_handed_countdown_is_left_alone(self):
        P._own = True
        with mock.patch.object(P, "POLL", .01), mock.patch.object(P, "GRACE", 0):
            with P.guard("x"):
                time.sleep(.1)
        self.assertEqual(self.aborts, [])


class NeverForReal(unittest.TestCase):
    def test_the_real_calls_do_nothing_in_tests_and_test_copies(self):
        self.assertEqual(os.environ.get("STELLARHUB_NO_POWER"), "1")
        with mock.patch.object(P.subprocess, "run") as run:
            self.assertTrue(P._shutdown_exe(["/s", "/t", "0"]))
            self.assertFalse(P._abort_api())
        run.assert_not_called()
        with mock.patch.dict(os.environ, {"STELLARHUB_NO_POWER": ""}), mock.patch.object(P.config, "ISOLATED", True), \
                mock.patch.object(P.subprocess, "run") as run:
            P._shutdown_exe(["/r", "/t", "0"])
        run.assert_not_called()

    def test_only_powerctl_starts_shutdown_exe(self):
        """No other engine file starts shutdown.exe (it used to be started with a countdown, which forces programs
        closed, from Driver Updater and two places in Scheduled Tasks)."""
        bad = []
        for base, _dirs, files in os.walk(os.path.join(ROOT, "stellarhub")):
            for f in files:
                if f.endswith(".py") and f != "powerctl.py":
                    with open(os.path.join(base, f), encoding="utf-8") as fh:
                        src = fh.read()
                    if re.search(r"""\[\s*["']shutdown(\.exe)?["']\s*,""", src):
                        bad.append(f)
        self.assertEqual(bad, [])


class Callers(Base):
    def test_drivers_restart_is_a_countdown(self):
        from stellarhub.engine import drivers
        with mock.patch.object(drivers.subprocess, "run") as run:
            drivers.restart(60)
            run.assert_not_called()
        self.assertEqual((P._count["what"], P._count["source"]), ("restart", "drivers"))
        drivers.cancel_restart()
        self.assertIsNone(P._count)

    def test_routine_power_step_and_when_it_finishes(self):
        from stellarhub.engine import autopilot as A
        job = mock.Mock(cancelled=False)
        with mock.patch.object(A.subprocess, "run") as run:
            st, msg, _gb, _n = A._act(job, {"k": "power", "p": {"what": "off", "count": 10}}, {"name": "Night"})
            run.assert_not_called()
        self.assertEqual(st, "ok")
        self.assertEqual((P._count["what"], P._count["name"]), ("off", "Night"))
        self.assertGreaterEqual(P._count["at"] - time.time(), P.MIN_COUNT - 1)
        self.assertIn("countdown", msg["t"])
        P.cancel("count")
        A._after_power("off", {"name": "Night"})
        self.assertEqual(P._count["what"], "off")
        self.assertEqual(self.runs, [])


class WingetNoRestart(unittest.TestCase):
    def test_switch_per_installer_family(self):
        from stellarhub.engine import updater as U
        self.assertEqual(U.no_restart_args({"itype": "msi", "source": "winget"}), ["--custom", "REBOOT=ReallySuppress"])
        self.assertEqual(U.no_restart_args({"itype": "inno", "source": "winget"}), ["--custom", "/NORESTART"])
        self.assertEqual(U.no_restart_args({"itype": "burn"}), ["--custom", "/norestart"])
        for it in ({"itype": "nsis"}, {"itype": "other"}, {}, {"itype": "msi", "source": "msstore"},
                   {"itype": "msi", "interactive": True}, {"itype": "rm -rf"}):
            self.assertEqual(U.no_restart_args(it), [], it)

    def test_family_only_from_the_same_programs_entry(self):
        from stellarhub.engine import updater as U
        self.assertEqual(U.installer_family({"kind": "msi", "name": "7-Zip 24.08 (x64 edition)"}, "7-Zip 24.08 (x64 edition)"), "msi")
        self.assertIsNone(U.installer_family({"kind": "msi", "name": "Notepad"}, "Notepad++ (64-bit x64)"))
        self.assertIsNone(U.installer_family({"kind": "nsis", "name": "App"}, "App"))
        self.assertIsNone(U.installer_family(None, "App"))

    def test_upgrade_passes_it_and_retries_without_on_an_old_winget(self):
        from stellarhub.engine import updater as U
        calls = []

        def stream(cmd, on_text=None, job=None, timeout=None, **kw):
            calls.append(cmd)
            if "--custom" in cmd:
                return U._BAD_ARGS - (1 << 32), "Argument name was not recognized"
            return 0, "Successfully installed"
        job = mock.Mock(cancelled=False)
        with mock.patch.object(U, "_stream", stream), mock.patch.object(U, "_exe", lambda n: "winget.exe"):
            r = U._winget_upgrade(job, {"wid": "Igor.7zip", "name": "7-Zip", "source": "winget", "itype": "msi"}, lambda *a, **k: None)
        self.assertEqual(r[0], "done")
        self.assertEqual(calls[0][-2:], ["--custom", "REBOOT=ReallySuppress"])
        self.assertNotIn("--custom", calls[1])
        self.assertNotIn("--override", " ".join(calls[0]))           # never replaces the manifest's switches


if __name__ == "__main__":
    unittest.main()
