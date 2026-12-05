"""Program Remover (3.1): an uninstaller that keeps StellarHub waiting.

- One that leaves something of its own open once the program is gone from Windows' list (a browser on a survey page,
  the program's helper) is not waited for: run_tracked returns with `lingering` (nothing is closed).
- One that shows no activity for a while is told to the UI (Watch.on_stall), which offers Show window, Retry with
  windows and Stop waiting; Stop waiting returns at once with `abandoned` and leaves the processes running.
- Batch: each program says its step (uninstall, then the leftover search), a program not waited for gets no leftover
  search, and the UI's answers reach the right Watch (remover.uninstall_wait).
Only harmless commands run here (ping, the test's own Python)."""
import os
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

from stellarhub.engine import remover
from stellarhub.engine.removal import uninstaller


def _kill(pids):
    for p in pids:
        subprocess.run(["taskkill", "/PID", str(p), "/F"], capture_output=True)


class Lingering(unittest.TestCase):
    def test_only_processes_that_are_not_an_uninstaller_count(self):
        tmp = os.environ.get("TEMP", r"C:\Temp")
        self.assertEqual(uninstaller.lingering([("brave.exe", r"C:\Apps\brave.exe"), ("conhost.exe", "")]), ["brave.exe"])
        for name in ("unins000.exe", "Au_.exe", "msiexec.exe", "setup.exe", "cmd.exe", "_iu14D2N.tmp", "Uninstall.exe"):
            self.assertIsNone(uninstaller.lingering([(name, r"C:\x\%s" % name), ("brave.exe", r"C:\b\brave.exe")]), name)
        # an uninstaller's copy of itself in the temp folder, whatever its name
        self.assertIsNone(uninstaller.lingering([("ns5F2.exe", os.path.join(tmp, "nsx1", "ns5F2.exe"))], temp=tmp))
        self.assertIsNone(uninstaller.lingering([("conhost.exe", "")]))
        self.assertIsNone(uninstaller.lingering([]))


class RunTracked(unittest.TestCase):
    def test_stop_waiting_returns_at_once_and_closes_nothing(self):
        w = uninstaller.Watch()
        w.LOOK_S = 0.2
        threading.Timer(0.8, w.stop_waiting).start()
        t = time.time()
        r = uninstaller.run_tracked(f'"{sys.executable}" -c "import time; time.sleep(6)"', watch=w)
        self.assertLess(time.time() - t, 4)
        self.assertTrue(r["abandoned"])
        self.assertFalse(r["cancelled"])
        alive = [p for p in w.pids if subprocess.run(["tasklist", "/FI", f"PID eq {p}", "/NH"], capture_output=True,
                                                       text=True).stdout.count(str(p))]
        self.assertTrue(alive, "the uninstaller is left running")
        _kill(w.pids)

    def test_a_process_left_open_after_the_program_is_gone_is_not_waited_for(self):
        w = uninstaller.Watch(gone=lambda: True)
        w.LOOK_S, w.LINGER_S = 0.2, 1
        t = time.time()
        r = uninstaller.run_tracked('cmd /c start "" /b ping -n 12 127.0.0.1 >nul', watch=w)
        self.assertLess(time.time() - t, 8)
        self.assertEqual([n.lower() for n in r["lingering"]], ["ping.exe"])
        self.assertFalse(r["abandoned"])
        _kill(w.pids)

    def test_while_the_program_is_still_listed_it_is_waited_for(self):
        w = uninstaller.Watch(gone=lambda: False)
        w.LOOK_S, w.LINGER_S = 0.2, 0.5
        r = uninstaller.run_tracked('cmd /c start "" /b ping -n 3 127.0.0.1 >nul', watch=w)
        self.assertEqual(r["lingering"], [])
        self.assertGreaterEqual(r["seconds"], 1.5)

    def test_no_activity_is_told_once_and_cleared_at_the_end(self):
        seen = []
        w = uninstaller.Watch(on_stall=seen.append)
        w.STALL_S, w.LOOK_S = 1.0, 0.2
        uninstaller.run_tracked(f'"{sys.executable}" -c "import time; time.sleep(4)"', watch=w)
        self.assertTrue(seen and seen[0] >= 1, seen)
        self.assertEqual(seen[-1], 0)
        self.assertEqual(len([s for s in seen if s]), 1)

    def test_show_windows_with_nothing_to_show(self):
        self.assertEqual(uninstaller.show_windows([]), 0)
        self.assertEqual(uninstaller.show_windows([4]), 0)  # the System process has no window


class Job:
    cancelled = False

    def __init__(self):
        self.sent = []

    def progress(self, pct=None, text=None, force=False, **data):
        self.sent.append(data)


class Batch(unittest.TestCase):
    def run_batch(self, results):
        progs = {k: {"id": k, "name": k.title()} for k in results}
        job = Job()
        with mock.patch.object(remover, "_get", lambda pid: progs[pid]), \
                mock.patch.object(remover.uninstaller, "close_processes"), \
                mock.patch.object(remover.uninstaller, "uninstall", side_effect=lambda p, **k: dict(results[p["id"]])), \
                mock.patch.object(remover.uninstaller, "still_registered", return_value=False), \
                mock.patch.object(remover.scanner, "scan", return_value={"items": []}) as scan, \
                mock.patch.object(remover.settings, "log"), mock.patch.object(remover, "_all", return_value=[]):
            r = remover.batch_uninstall(job, list(results), {"restore_point": False})
        return r, job, scan

    def test_each_program_says_its_step(self):
        r, job, scan = self.run_batch({"a": {"ok": True}, "b": {"ok": True}})
        steps = [(d.get("pid"), d.get("stage"), d.get("status")) for d in job.sent]
        self.assertEqual(steps, [("a", "uninstall", "running"), ("a", "scan", "running"), ("a", "end", "done"),
                                 ("b", "uninstall", "running"), ("b", "scan", "running"), ("b", "end", "done")])
        self.assertEqual(scan.call_count, 2)
        self.assertTrue(all(d.get("stalled") == 0 for d in job.sent))

    def test_a_program_not_waited_for_gets_no_leftover_search(self):
        r, job, scan = self.run_batch({"a": {"ok": False, "abandoned": True, "still_registered": True}, "b": {"ok": True}})
        self.assertTrue(r["results"][0]["abandoned"])
        self.assertNotIn("scan", r["results"][0])
        self.assertIn("scan", r["results"][1])
        self.assertEqual(scan.call_count, 1)
        self.assertEqual([d["status"] for d in job.sent if d.get("stage") == "end"], ["warn", "done"])

    def test_the_answer_reaches_the_running_uninstaller(self):
        self.assertFalse(remover.uninstall_wait("nobody", "stop"))
        self.assertEqual(remover.uninstall_wait("nobody", "show"), 0)
        job = Job()
        w = remover._watch(job, {"id": "x"}, stage="uninstall", pid="x")
        try:
            w.on_stall(200)                       # a run with its windows already: no "Retry with windows"
            self.assertEqual(job.sent[-1], {"stalled": 200, "retry": False, "stage": "uninstall", "pid": "x"})
            self.assertFalse(remover.uninstall_wait("x", "windows"))
            self.assertFalse(w.abandon.is_set())
            w.can_retry = True                    # a silent run (uninstaller.uninstall sets it)
            w.on_stall(200)
            self.assertEqual(job.sent[-1], {"stalled": 200, "retry": True, "stage": "uninstall", "pid": "x"})
            self.assertTrue(remover.uninstall_wait("x", "windows"))
            self.assertTrue(w.abandon.is_set() and w.interactive)
        finally:
            remover._watches.pop("x", None)
        self.assertIn("uninstall_wait", remover.EXPORTS)

    def test_a_run_ending_never_drops_another_runs_watch(self):
        # the same program uninstalled from the batch and from its own flow at once: the first to end dropped the
        # other's Watch, whose Stop waiting then reached nothing (and the UI hid the question anyway)
        first = remover._watch(Job(), {"id": "y"})
        second = remover._watch(Job(), {"id": "y"})
        try:
            remover._unwatch("y", first)
            self.assertIs(remover._watches.get("y"), second)
            self.assertTrue(remover.uninstall_wait("y", "stop"))
            self.assertTrue(second.abandon.is_set())
            remover._unwatch("y", second)
            self.assertNotIn("y", remover._watches)
        finally:
            remover._watches.pop("y", None)


class Retry(unittest.TestCase):
    def test_retry_with_windows_runs_the_interactive_command(self):
        calls = []

        def tracked(cmd, cancel=None, on_tick=None, watch=None, **k):
            calls.append(cmd)
            if len(calls) == 1:
                watch.stop_waiting(interactive=True)
                return {"exit_code": None, "processes": 1, "seconds": 1, "cancelled": False, "timeout": False,
                        "abandoned": True, "lingering": []}
            return {"exit_code": 0, "processes": 1, "seconds": 1, "cancelled": False, "timeout": False,
                    "abandoned": False, "lingering": []}
        p = {"id": "p", "name": "P", "kind": "inno"}
        cmds = {True: ("quiet.exe /S", True), False: ("ui.exe", False)}
        with mock.patch.object(uninstaller, "run_tracked", tracked), \
                mock.patch.object(uninstaller.progmod, "uninstall_command", lambda p, q: cmds[bool(q)]), \
                mock.patch.object(uninstaller, "still_registered", return_value=False), \
                mock.patch.object(uninstaller.index, "invalidate"), mock.patch.object(uninstaller.time, "sleep"):
            r = uninstaller.uninstall(p, quiet=True, watch=uninstaller.Watch())
        self.assertEqual(calls, ["quiet.exe /S", "ui.exe"])
        self.assertTrue(r["ok"] and r["retried"])
        self.assertFalse(r["quiet"])


    def run_uninstall(self, p, quiet, cmds, tracked, registered=False):
        with mock.patch.object(uninstaller, "run_tracked", tracked), \
                mock.patch.object(uninstaller.progmod, "uninstall_command", lambda p, q: cmds[bool(q)]), \
                mock.patch.object(uninstaller, "still_registered", return_value=registered), \
                mock.patch.object(uninstaller.index, "invalidate"), mock.patch.object(uninstaller.time, "sleep") as sleep:
            return uninstaller.uninstall(p, quiet=quiet, watch=uninstaller.Watch()), sleep

    @staticmethod
    def _answer(calls, interactive):
        """A run_tracked whose every run stalls and gets the user's answer (Retry with windows, or Stop waiting)."""
        def tracked(cmd, cancel=None, on_tick=None, watch=None, **k):
            calls.append(cmd)
            if watch.stop_waiting(interactive=interactive) is False:
                watch.stop_waiting()        # refused (the UI offers no retry here): the user can only stop waiting
            return {"exit_code": None, "processes": 1, "seconds": 1, "cancelled": False, "timeout": False,
                    "abandoned": True, "lingering": []}
        return tracked

    def test_no_retry_for_an_uninstaller_that_already_shows_its_windows(self):
        # the batch in "With windows" mode, or silent mode for a program with no silent switch: the uninstaller is
        # already interactive; a retry ran a second copy of it next to the first (MSI: error 1618)
        calls = []
        cmds = {True: ("ui.exe", False), False: ("ui.exe", False)}
        r, _ = self.run_uninstall({"id": "p", "name": "P", "kind": "inno"}, True, cmds, self._answer(calls, True), True)
        self.assertEqual(calls, ["ui.exe"])
        self.assertTrue(r["abandoned"])
        self.assertFalse(r["retried"])

    def test_a_second_retry_is_refused(self):
        # the retried run (with windows) stalls too: "Retry with windows" can't open anything more, so it is not
        # offered and not taken (it used to say "opens again" and end the wait)
        calls, seen = [], []

        def tracked(cmd, cancel=None, on_tick=None, watch=None, **k):
            calls.append(cmd)
            seen.append(watch.can_retry)
            if watch.stop_waiting(interactive=True) is False:
                watch.stop_waiting()
            return {"exit_code": None, "processes": 1, "seconds": 1, "cancelled": False, "timeout": False,
                    "abandoned": True, "lingering": []}
        cmds = {True: ("quiet.exe /S", True), False: ("ui.exe", False)}
        r, _ = self.run_uninstall({"id": "p", "name": "P", "kind": "inno"}, True, cmds, tracked, True)
        self.assertEqual(calls, ["quiet.exe /S", "ui.exe"])
        self.assertEqual(seen, [True, False])
        self.assertTrue(r["abandoned"] and r["retried"])

    def test_stop_waiting_on_a_steam_game_waits_no_more(self):
        calls = []
        cmds = {True: ("steam://uninstall/1", False), False: ("steam://uninstall/1", False)}
        r, sleep = self.run_uninstall({"id": "p", "name": "Game", "kind": "steam"}, False, cmds,
                                      self._answer(calls, False), registered=True)
        self.assertTrue(r["abandoned"])
        self.assertNotIn(mock.call(1), sleep.call_args_list)   # the 5-minute wait for Steam's entry did not start


if __name__ == "__main__":
    unittest.main()
