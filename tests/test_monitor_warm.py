"""Live Monitor's first processes() call, optimization round 1 (3.1.1): while the performance counters open and take
their first reading, .NET (for the icons) and the services list load on another thread; the rows wait for it, so
they are built exactly as before (1.28 s -> 0.95 s median for the first call here)."""
import os
import threading
import time
import unittest
from unittest import mock

from stellarhub.engine import monitor
from tests import windows_only


class _FakePdh:
    made = []

    def __init__(self, paths):
        _FakePdh.made.append(time.monotonic())
        time.sleep(0.1)
        self.c = {"pid": 1}

    def healthy(self):
        return True

    def close(self):
        pass


@windows_only
class FirstCall(unittest.TestCase):
    def setUp(self):
        self._old = monitor._pdh, monitor._pdh_next
        monitor._pdh, monitor._pdh_next = None, 0

    def tearDown(self):
        monitor._pdh, monitor._pdh_next = self._old

    def run_first(self):
        events = []
        done = threading.Event()

        def warm():
            events.append(("warm-start", time.monotonic()))
            time.sleep(0.15)
            events.append(("warm-end", time.monotonic()))
            done.set()

        def icon(name, exe, system):
            events.append(("icon", done.is_set()))
            return None
        data = ([("prog", 4242)], {"cpu": {4242: 1.0}, "ram": {4242: 2.0 * monitor.MB}, "io": {}}, {})
        with mock.patch.object(monitor, "_PdhArray", _FakePdh), mock.patch.object(monitor, "_warm_rows", side_effect=warm), \
                mock.patch.object(monitor, "_read_pdh", return_value=data), mock.patch.object(monitor, "_proc_icon", side_effect=icon), \
                mock.patch.object(monitor.psutil, "net_connections", return_value=[]), \
                mock.patch.object(monitor, "_find_exe", return_value=""), mock.patch.object(monitor.time, "sleep", wraps=time.sleep):
            r = monitor.processes()
        return r, events

    def test_rows_wait_for_the_warm_up(self):
        _FakePdh.made.clear()
        r, events = self.run_first()
        self.assertEqual([g["key"] for g in r["list"]], ["prog.exe"])
        start = next(t for k, t in events if k == "warm-start")
        self.assertLess(start, _FakePdh.made[0] + 0.05)       # began with the counters, not after them
        self.assertIn(("icon", True), events)                  # the icons only once it ended
        self.assertNotIn(("icon", False), events)

    def test_later_calls_do_not_warm_again(self):
        self.run_first()
        with mock.patch.object(monitor, "_warm_rows", side_effect=AssertionError), \
                mock.patch.object(monitor, "_read_pdh", return_value=([], {"cpu": {}, "ram": {}, "io": {}}, {})), \
                mock.patch.object(monitor.psutil, "net_connections", return_value=[]):
            self.assertEqual(monitor.processes()["list"], [])

    @unittest.skipUnless(os.name == "nt", "Windows")
    def test_warm_rows_never_raises(self):
        with mock.patch.object(monitor, "_services", return_value={}):
            monitor._warm_rows()


if __name__ == "__main__":
    unittest.main()
