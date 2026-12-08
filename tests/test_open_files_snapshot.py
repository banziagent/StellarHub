"""The cleaner's "which program has this file open" answer from one snapshot of the handle table (removal/handles.py):
a file another program holds open is found (and named after that program), folders are not files, a program blocked
on a pipe does not hold the answer up, a handle whose name never comes back is skipped without losing the others,
and anything that breaks makes the caller fall back to psutil instead of taking a half answer."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from stellarhub.engine.removal import cleaner, handles

# a child that holds `path` open (and the folder it is in, as a handle of its own) until its stdin closes: it sits
# in a blocking, synchronous read of a pipe the whole time (the case where asking a handle's name can hang)
HOLDER = r"""
import ctypes, sys
from ctypes import wintypes as wt
k = ctypes.WinDLL("kernel32", use_last_error=True)
k.CreateFileW.restype = wt.HANDLE
k.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE]
f = open(sys.argv[1], "rb")
d = k.CreateFileW(sys.argv[2], 1, 7, None, 3, 0x02000000, None)   # FILE_LIST_DIRECTORY, FILE_FLAG_BACKUP_SEMANTICS
print("ready", flush=True)
sys.stdin.read()
"""


def bounded(test, fn, secs=120):
    """fn()'s answer, asked on a thread of its own: a call that never returns (a handle whose name Windows never gives
    back, psutil's own helper thread killed halfway, #40) fails the test after `secs` instead of hanging the suite.
    The stuck thread is left behind (it is a daemon: the run still ends)."""
    box = {}

    def run():
        try:
            box["v"] = fn()
        except BaseException as e:  # noqa: BLE001  (handed to the test as is)
            box["e"] = e
    th = threading.Thread(target=run, daemon=True, name="bounded")
    th.start()
    th.join(secs)
    if th.is_alive():
        test.fail(f"{getattr(fn, '__name__', fn)} did not return in {secs} s")
    if "e" in box:
        raise box["e"]
    return box.get("v")


@unittest.skipUnless(os.name == "nt", "Windows handle table")
class OpenFilesSnapshot(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="sh-open-files-")
        self.sub = os.path.join(self.dir, "work")
        os.makedirs(self.sub)
        self.file = os.path.join(self.sub, "held.bin")
        with open(self.file, "wb") as fh:
            fh.write(b"x" * 100)
        self.child = subprocess.Popen([sys.executable, "-c", HOLDER, self.file, self.sub], stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE)
        self.addCleanup(self._end_child)
        self.assertEqual(bounded(self, self.child.stdout.readline, 60).strip(), b"ready")

    def _end_child(self):
        if self.child.poll() is None:
            self.child.kill()

    def tearDown(self):
        try:
            self.child.stdin.close()
            self.child.wait(10)
            self.child.stdout.close()
        finally:
            import shutil
            shutil.rmtree(self.dir, ignore_errors=True)

    def holder_pids(self):
        """The child and its descendants: in a venv (as on CI) python.exe is a launcher that runs the real interpreter
        as its own child, which is the process that holds the file."""
        import psutil
        try:
            return [self.child.pid] + [p.pid for p in psutil.Process(self.child.pid).children(recursive=True)]
        except psutil.Error:
            return [self.child.pid]

    def test_a_file_another_program_holds_is_found_but_not_its_folder(self):
        pids = self.holder_pids()
        t = time.monotonic()
        got = bounded(self, lambda: handles.open_files(pids))
        self.assertLess(time.monotonic() - t, 10)
        # a handle's name is the path as the program opened it, and TEMP may be an 8.3 path (CI): compare long forms,
        # as the cleaner does (cleaner._norm)
        mine = [os.path.normcase(os.path.realpath(p)) for pid in pids for p in got.get(pid, [])]
        self.assertIn(os.path.normcase(os.path.realpath(self.file)), mine)
        self.assertNotIn(os.path.normcase(os.path.realpath(self.sub)), mine)  # a folder handle is not an open file

    def test_the_cleaner_keeps_the_folder_of_a_held_file(self):
        for fn in (cleaner.in_use_paths, cleaner.in_use_isolated):
            got = bounded(self, fn, 180)
            self.assertIn(cleaner._norm(self.file), got, fn.__name__)
            self.assertIn("python", got[cleaner._norm(self.file)].lower())
            self.assertEqual(cleaner._user_for(self.sub, got), got[cleaner._norm(self.file)])

    def test_the_same_answer_as_psutil(self):
        """psutil's answer (the reference) is asked in a process of its own, given a minute. psutil gives up on a
        handle whose name is not back in 100 ms by killing its own helper thread (TerminateThread); on a loaded PC
        (4 busy processes on 2 cores) that happens to ordinary handles, and a process that did it can hang: asked in
        this test process, handles.open_files right after never returned (the suite hung for over 10 minutes, round
        6, #40); asked in a process of its own, psutil itself never returned in 2 of 4 runs. The app asks psutil only
        when the handle table can't be read, and then in helper processes that are ended after their time."""
        code = ("import json, sys, psutil\n"
                "try:\n    print(json.dumps([f.path for f in psutil.Process(int(sys.argv[1])).open_files()]))\n"
                "except psutil.Error:\n    print('null')\n")
        ref = subprocess.Popen([sys.executable, "-c", code, str(self.child.pid)], stdout=subprocess.PIPE, text=True)
        try:
            out, _ = ref.communicate(timeout=60)
        except subprocess.TimeoutExpired:
            ref.kill()
            try:
                ref.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                pass
            self.skipTest("psutil gave no answer in a minute (its own process hung: see above)")
        lines = (out or "").strip().splitlines()
        got = json.loads(lines[-1]) if ref.returncode == 0 and lines else None
        if got is None:
            self.skipTest("psutil can't read this process")
        old = {os.path.normcase(p) for p in got}
        new = {os.path.normcase(p) for p in bounded(self, lambda: handles.open_files([self.child.pid])).get(self.child.pid, [])}
        self.assertEqual(old, new)


class Watchdog(unittest.TestCase):
    def test_a_handle_that_never_answers_is_skipped_and_the_rest_are_named(self):
        release = threading.Event()
        work = {7: [1, 2, 3, 4]}

        def name_of(hp, hv, bufs):
            if hv == 2:
                release.wait(30)           # stuck: Windows never gives this handle's name back
            return (f"\\Device\\HarddiskVolume9\\f{hv}.bin", False)

        with mock.patch.object(handles, "file_handles", return_value=work), \
                mock.patch.object(handles, "_devices", return_value={"\\device\\harddiskvolume9": "Q:"}), \
                mock.patch.object(handles._Worker, "name_of", staticmethod(name_of)), \
                mock.patch.object(handles, "HANG_S", 0.3), \
                mock.patch.object(handles, "_open_process", return_value=1), \
                mock.patch.object(handles, "_close", return_value=True):
            t = time.monotonic()
            got = handles.open_files([7])
            took = time.monotonic() - t
        release.set()
        self.assertLess(took, 5)
        self.assertEqual(got, {7: [r"Q:\f1.bin", r"Q:\f3.bin", r"Q:\f4.bin"]})

    def test_a_worker_that_breaks_is_not_taken_for_an_answer(self):
        def boom(hp, hv, bufs):
            raise ValueError("broken")
        with mock.patch.object(handles, "file_handles", return_value={7: [1]}), \
                mock.patch.object(handles._Worker, "name_of", staticmethod(boom)), \
                mock.patch.object(handles, "_open_process", return_value=1), \
                mock.patch.object(handles, "_close", return_value=True):
            with self.assertRaises(OSError):
                handles.open_files([7])
        with mock.patch.object(handles, "open_files", side_effect=OSError("broken")):
            self.assertIsNone(cleaner._snapshot_files([(0, 7, "x.exe", None)], 1, None))


class DosPaths(unittest.TestCase):
    def test_paths(self):
        dev = {"\\device\\harddiskvolume3": "C:"}
        self.assertEqual(handles.dos_path(r"\Device\HarddiskVolume3\Users\a\f.txt", dev), r"C:\Users\a\f.txt")
        self.assertEqual(handles.dos_path(r"\Device\Mup\server\share\f.txt", dev), r"\\server\share\f.txt")
        self.assertEqual(handles.dos_path(r"\??\D:\x\y", dev), r"D:\x\y")
        self.assertIsNone(handles.dos_path(r"\Device\HarddiskVolume7\x", dev))   # no drive letter
        self.assertIsNone(handles.dos_path(r"\Device\NamedPipe", dev))


if __name__ == "__main__":
    unittest.main()
