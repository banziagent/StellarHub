"""Protection's update list, read a minute after the start (secstatus.warm_updates), on a thread with low disk and memory
priority and its CPU priority as it was (round 6, #41).

Before: SetThreadPriority(GetCurrentThread(), THREAD_MODE_BACKGROUND_BEGIN) with ctypes' default int arguments: the
pseudo-handle -2 went as a 32-bit int, Windows answered "invalid handle" (error 6) and nothing was lowered. Had it
worked, background mode drops the thread's CPU priority to 4: on a busy PC (4 busy processes on 2 cores) a Python
thread in it that holds the interpreter lock left another thread of the same process waiting 4.7 s (twice, against
under 0.11 s without it, measured with 5 ms ticks)."""
import ctypes
import os
import threading
import unittest
from unittest import mock

from stellarhub.engine import secstatus

k32 = ctypes.WinDLL("kernel32")
k32.GetCurrentThread.restype = ctypes.c_void_p
k32.GetThreadPriority.argtypes = [ctypes.c_void_p]
nt = ctypes.WinDLL("ntdll")
nt.NtQueryInformationThread.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p]


def io_priority():
    v = ctypes.c_ulong(99)
    assert nt.NtQueryInformationThread(k32.GetCurrentThread(), 22, ctypes.byref(v), 4, None) == 0  # ThreadIoPriority
    return v.value


class WarmUpdatesPriority(unittest.TestCase):
    def on_a_thread(self, fn):
        seen = {}

        def run():
            seen["cpu0"], seen["io0"] = k32.GetThreadPriority(k32.GetCurrentThread()), io_priority()
            seen["r"] = fn()
            seen["cpu"], seen["io"] = k32.GetThreadPriority(k32.GetCurrentThread()), io_priority()
        t = threading.Thread(target=run)
        t.start()
        t.join(30)
        return seen

    def test_disk_priority_down_cpu_priority_as_it_was(self):
        with mock.patch.object(secstatus, "updates_cache_path", return_value=os.path.join(os.devnull, "none.json")):
            s = self.on_a_thread(secstatus.warm_updates)
        self.assertFalse(s["r"])                           # no file: nothing read
        self.assertGreater(s["io0"], 0)                    # a new thread: normal (2), or low (1) on a runner that starts the tests low
        self.assertEqual(s["io"], 0)                       # very low
        self.assertEqual(s["cpu"], s["cpu0"])              # never below the other threads that wait for the lock

    def test_it_never_raises(self):
        with mock.patch.object(secstatus, "_low_io_priority", side_effect=OSError("no")), \
                mock.patch.object(secstatus, "updates_cache_path", return_value=os.path.join(os.devnull, "none.json")):
            self.assertFalse(self.on_a_thread(secstatus.warm_updates)["r"])


if __name__ == "__main__":
    unittest.main()
