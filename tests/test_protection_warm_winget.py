"""Optimization round 2 (3.1.1): Privacy > Protection's Windows update list is refreshed a minute after the start
when Windows changed it, and winget calls about one winget package ask the winget source only (no Microsoft Store
network call)."""
import os
import threading
import unittest
from unittest import mock

from stellarhub.engine import secstatus
from stellarhub.engine import updater as U

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class ProtectionWarm(unittest.TestCase):
    def test_the_same_file_privacy_uses(self):
        from stellarhub.engine import privacy
        with mock.patch.object(privacy, "_migrate_legacy"), mock.patch.object(privacy.os, "makedirs"):
            self.assertEqual(os.path.normcase(secstatus.updates_cache_path()),
                             os.path.normcase(privacy._dpath(f"updates-{privacy._user_tag()}.json")))

    def test_only_for_a_user_who_checked_before(self):
        with mock.patch.object(secstatus, "updates_cache_path", return_value=os.path.join(ROOT, "no-such-file.json")), \
                mock.patch.object(secstatus, "updates") as upd:
            self.assertFalse(secstatus.warm_updates())
        upd.assert_not_called()

    def test_refreshes_through_the_stamp_check(self):
        with mock.patch.object(secstatus, "updates_cache_path", return_value=__file__), \
                mock.patch.object(secstatus, "updates") as upd:
            self.assertTrue(secstatus.warm_updates())
        upd.assert_called_once_with(cache=__file__)

    def test_never_raises(self):
        with mock.patch.object(secstatus, "updates_cache_path", return_value=__file__), \
                mock.patch.object(secstatus, "updates", side_effect=RuntimeError("WMI")):
            self.assertFalse(secstatus.warm_updates())

    def test_a_minute_after_the_window_shows_once_per_run(self):
        import stellarhub.api as api
        with mock.patch.object(api, "_updates_warm", []), mock.patch.object(api.threading, "Timer") as timer:
            api._warm_later()
            api._warm_later()
        timer.assert_called_once()
        self.assertEqual(timer.call_args[0], (60, api._warm_updates))
        with open(os.path.join(ROOT, "stellarhub", "api", "__init__.py"), encoding="utf-8") as fh:
            src = fh.read()
        ready = src[src.index("    def ui_ready(self):"):]
        ready = ready[:ready.index("\n    def ")]
        self.assertIn("_warm_later()", ready)
        self.assertNotIn("privacy", src[src.index("def _warm_updates"):src.index("def _warm_later")])  # ~5 MB, not imported

    def test_the_thread_gets_low_disk_priority(self):
        """Disk and memory priority only: background mode also lowered the CPU priority of a thread that holds the
        interpreter lock (test_warm_updates_priority, round 6 #41)."""
        seen = []
        with mock.patch.object(secstatus, "updates_cache_path", return_value=__file__), \
                mock.patch.object(secstatus, "updates", side_effect=lambda cache: seen.append(threading.current_thread())), \
                mock.patch.object(secstatus, "_low_io_priority") as low:
            secstatus.warm_updates()
        low.assert_called_once_with()
        self.assertEqual(len(seen), 1)


class WingetSource(unittest.TestCase):
    def run_one(self, wid, codes):
        calls = []
        it = iter(codes)

        def ex(args, timeout=180, job=None):
            calls.append(list(args))
            return next(it), "text"
        with mock.patch.object(U, "_winget_ex", side_effect=ex):
            out = U._winget_one(["show", "--id", wid, "--exact"], wid)
        return out, calls

    def test_a_winget_id_asks_the_winget_source_only(self):
        out, calls = self.run_one("VideoLAN.VLC", [0])
        self.assertEqual(calls, [["show", "--id", "VideoLAN.VLC", "--exact", "--source", "winget"]])
        self.assertEqual(out, "text")

    def test_not_found_there_every_source_as_before(self):
        out, calls = self.run_one("VideoLAN.VLC", [U._NO_MATCH, 0])
        self.assertEqual(calls[1], ["show", "--id", "VideoLAN.VLC", "--exact"])

    def test_a_store_id_every_source(self):
        out, calls = self.run_one("9NKSQGP7F2NH", [0])
        self.assertEqual(calls, [["show", "--id", "9NKSQGP7F2NH", "--exact"]])

    def test_a_failure_is_not_asked_twice(self):
        out, calls = self.run_one("A.B", [0x8A150001])
        self.assertEqual(len(calls), 1)

    def test_show_and_pins_use_it(self):
        # pin() reads winget's exit code (it says "stays on" only when winget pinned it), so it goes through
        # _winget_one_ex; show and unpin through _winget_one. Both ask the winget source first.
        with mock.patch.object(U, "_winget_ex", return_value=(0, "")) as ex:
            U.notes("A.B")
            U.pin("A.B")
            U.unpin("A.B")
        self.assertEqual([(c[0][0][:2], c[0][0][-2:]) for c in ex.call_args_list],
                         [(["show", "--id"], ["--source", "winget"]), (["pin", "add"], ["--source", "winget"]),
                          (["pin", "remove"], ["--source", "winget"])])

    def upgrade_cmd(self, it):
        class Job:
            cancelled = False

            def log(self, line):
                pass
        with mock.patch.object(U, "_exe", return_value="winget.exe"), \
                mock.patch.object(U, "_stream", return_value=(0, "")) as st:
            U._winget_upgrade(Job(), it, lambda *a, **k: None)
        return st.call_args[0][0]

    def test_an_update_asks_only_the_source_it_came_from(self):
        cmd = self.upgrade_cmd({"wid": "A.B", "source": "winget"})
        self.assertEqual(cmd[cmd.index("--source") + 1], "winget")
        cmd = self.upgrade_cmd({"wid": "9NKSQGP7F2NH", "source": "msstore"})
        self.assertEqual(cmd[cmd.index("--source") + 1], "msstore")
        self.assertNotIn("--source", self.upgrade_cmd({"wid": "A.B"}))


if __name__ == "__main__":
    unittest.main()
