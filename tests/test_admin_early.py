"""Always open as administrator, decided before the start screen (3.1): an all-users install runs its administrator
task right after the log and the language, before the start screen and the heavy imports, and exits once the elevated
copy holds the lock. A slow elevated copy gets the start screen and the usual wait (the task is never run twice); no
usable task goes straight to Windows' prompt after the start screen. Nothing here runs a task, shows a window or asks
Windows: the task, the lock and the prompt are fakes."""
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

os.environ["STELLARHUB_NO_DIALOGS"] = "1"

from stellarhub import app, elevation, startup  # noqa: E402


class Early(unittest.TestCase):
    def setUp(self):
        elevation._early.clear()
        self.addCleanup(elevation._early.clear)
        self.calls = []

    def patches(self, wants=True, running=False, task=True, runs=True, started=(True,), argv=None):
        """the decision's inputs; started: what each elevated_copy_started() call answers, in order"""
        answers = list(started)

        def copy_started(seconds=8):
            self.calls.append(("wait", seconds))
            return answers.pop(0) if answers else False

        def run_task(name):
            self.calls.append(("run", name))
            return runs
        ps = [mock.patch.object(elevation, "wants_elevation", return_value=wants),
              mock.patch.object(elevation.instance, "mutex_exists", return_value=running),
              mock.patch.object(elevation, "uses_admin_task", return_value=True),
              mock.patch.object(elevation, "task_opens_this_copy",
                                side_effect=lambda n: (self.calls.append(("query", n)), task)[1]),
              mock.patch.object(elevation, "_run_task", side_effect=run_task),
              mock.patch.object(elevation, "elevated_copy_started", side_effect=copy_started),
              mock.patch.object(elevation, "_copy_started_since", return_value=True),
              mock.patch.object(elevation, "_hand_over_splash", return_value=None),
              mock.patch.object(sys, "argv", argv or ["StellarHub.exe"])]
        for p in ps:
            p.start()
            self.addCleanup(p.stop)

    def test_the_task_runs_before_the_start_screen_and_this_copy_leaves(self):
        self.patches()
        with mock.patch.object(elevation, "_hand_over_splash", side_effect=AssertionError("no start screen yet")):
            self.assertTrue(elevation.elevate_early())
        self.assertEqual(self.calls, [("query", elevation.ADMIN_TASK), ("run", elevation.ADMIN_TASK),
                                      ("wait", elevation.EARLY_WAIT)])

    def test_not_wanted_or_already_running_does_nothing(self):
        for kw in ({"wants": False}, {"running": True}, {"argv": ["StellarHub.exe", "--wait-pid", "1"]}):
            self.calls.clear()
            with self.subTest(**{k: str(v) for k, v in kw.items()}):
                self.patches(**kw)
                self.assertFalse(elevation.elevate_early())
                self.assertEqual(self.calls, [])
                self.assertEqual(elevation._early, {})

    def test_a_slow_elevated_copy_gets_the_start_screen_and_the_task_is_not_run_again(self):
        self.patches(started=(False, False, True))
        self.assertFalse(elevation.elevate_early())        # 2 s without the lock: the start screen comes up
        self.assertTrue(elevation.elevate_on_start())      # and that copy is waited for
        self.assertEqual([c for c in self.calls if c[0] == "run"], [("run", elevation.ADMIN_TASK)])
        self.assertEqual([c for c in self.calls if c[0] == "query"], [("query", elevation.ADMIN_TASK)])
        self.assertEqual([c[1] for c in self.calls if c[0] == "wait"], [elevation.EARLY_WAIT, 8, 52])

    def test_the_early_run_time_counts_for_the_slow_copy(self):
        """_copy_started_since must look back to when the task ran early, not to the later elevate_on_start"""
        self.patches(started=(False, False, True))
        since = []
        with mock.patch.object(elevation, "_copy_started_since", side_effect=lambda t: (since.append(t), True)[1]):
            t0 = time.time()
            elevation.elevate_early()
            time.sleep(0.05)
            elevation.elevate_on_start()
        self.assertLessEqual(since[0], t0 + 0.04)

    def test_no_usable_task_goes_to_the_prompt_after_the_start_screen(self):
        self.patches(task=False)
        self.assertFalse(elevation.elevate_early())
        self.assertEqual(elevation._early, {"route": "prompt"})
        with mock.patch.object(elevation.ctypes.windll.shell32, "ShellExecuteW", return_value=42) as uac:
            self.assertTrue(elevation.elevate_on_start())
        uac.assert_called_once()
        self.assertEqual(uac.call_args[0][1], "runas")
        self.assertEqual([c for c in self.calls if c[0] in ("query", "run")], [("query", elevation.ADMIN_TASK)])

    def test_a_refused_task_goes_to_the_prompt(self):
        self.patches(runs=False)
        self.assertFalse(elevation.elevate_early())
        with mock.patch.object(elevation.ctypes.windll.shell32, "ShellExecuteW", return_value=42) as uac:
            self.assertTrue(elevation.elevate_on_start())
        uac.assert_called_once()
        self.assertEqual([c for c in self.calls if c[0] == "run"], [("run", elevation.ADMIN_TASK)])

    def test_the_decision_is_used_once(self):
        self.patches(task=False)
        elevation.elevate_early()
        with mock.patch.object(elevation.ctypes.windll.shell32, "ShellExecuteW", return_value=42):
            elevation.elevate_on_start()
        self.assertEqual(elevation._early, {})

    def test_hidden_in_the_tray_leaves_the_note_before_the_task_runs(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        note = os.path.join(d, "sub", "start-hidden")
        self.patches(argv=["StellarHub.exe", "--tray"])
        seen = []
        with mock.patch.object(elevation, "START_HIDDEN", note), \
                mock.patch.object(elevation, "_run_task", side_effect=lambda n: (seen.append(os.path.exists(note)), True)[1]):
            self.assertTrue(elevation.elevate_early())
        self.assertEqual(seen, [True])

    def test_the_task_runs_through_the_task_schedulers_interface(self):
        """no schtasks.exe (nor any other process) for the run"""
        with mock.patch("stellarhub.schtask.run", return_value=True) as run, \
                mock.patch("subprocess.run", side_effect=AssertionError("no process")), \
                mock.patch("subprocess.Popen", side_effect=AssertionError("no process")):
            self.assertTrue(elevation._run_task(elevation.ADMIN_TASK))
        run.assert_called_once_with(elevation.ADMIN_TASK, timeout=15)


class StartOrder(unittest.TestCase):
    def setUp(self):
        elevation._early.clear()
        self.addCleanup(elevation._early.clear)

    def test_main_decides_before_the_prefetch_and_the_start_screen(self):
        order = []
        launch = startup.Launch(["StellarHub.exe"])
        with mock.patch.object(startup, "run_command", return_value=False), \
                mock.patch.object(startup, "prepare", side_effect=lambda: (order.append("prepare"), launch)[1]), \
                mock.patch.object(startup, "elevate_early", side_effect=lambda l: (order.append("early"), True)[1]), \
                mock.patch.object(startup, "start_prefetch", side_effect=lambda: order.append("prefetch")), \
                mock.patch.object(startup, "show_splash", side_effect=lambda l: order.append("splash")), \
                mock.patch.object(app, "_leave", side_effect=SystemExit):
            with self.assertRaises(SystemExit):
                app.main()
        self.assertEqual(order, ["prepare", "early"])

    def test_a_handed_over_copy_never_decides_early(self):
        with mock.patch.object(elevation, "elevate_early") as early:
            self.assertFalse(startup.elevate_early(startup.Launch(["StellarHub.exe", "--from-task"])))
            self.assertFalse(startup.elevate_early(startup.Launch(["StellarHub.exe", "--wait-pid", "4"])))
        early.assert_not_called()

    def test_an_error_leaves_the_decision_to_the_usual_path(self):
        elevation._early["route"] = "task"
        with mock.patch.object(elevation, "elevate_early", side_effect=OSError("boom")):
            self.assertFalse(startup.elevate_early(startup.Launch(["StellarHub.exe"])))
        self.assertEqual(elevation._early, {})

    def test_the_decision_imports_nothing_heavy(self):
        """what elevate_early reaches must not pull in the start screen, pywebview or the engine"""
        import subprocess
        code = ("import sys; from unittest import mock; from stellarhub import elevation;"
                "before = set(sys.modules);"
                "p = [mock.patch.object(elevation, 'wants_elevation', return_value=True),"
                "     mock.patch.object(elevation.instance, 'mutex_exists', return_value=False),"
                "     mock.patch.object(elevation, 'uses_admin_task', return_value=True),"
                "     mock.patch.object(elevation, 'task_opens_this_copy', return_value=True),"
                "     mock.patch.object(elevation, '_run_task', return_value=True),"
                "     mock.patch.object(elevation, 'elevated_copy_started', return_value=True)];"
                "[x.start() for x in p];"
                "assert elevation.elevate_early();"
                "new = set(sys.modules) - before;"
                "bad = sorted(m for m in new if m.split('.')[0] in ('webview', 'PIL', 'tkinter', 'clr', 'pythonnet') "
                "or m in ('stellarhub.splash', 'stellarhub.app', 'stellarhub.api') or m.startswith('stellarhub.engine'));"
                "print(bad)")
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=root, timeout=60,
                           env=dict(os.environ, STELLARHUB_NO_SPLASH="1"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip().splitlines()[-1], "[]")


if __name__ == "__main__":
    unittest.main()
