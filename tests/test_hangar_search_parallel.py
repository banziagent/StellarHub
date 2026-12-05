"""App Hangar's search (optimization round 3): the winget source's rows go to the page before the Microsoft Store
answers (two searches at once), and the answer is the search of every source, as before."""
import os
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

from stellarhub.engine import hangar as H
from stellarhub.engine import jobs
from stellarhub.engine import updater as U

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(*p):
    with open(os.path.join(ROOT, *p), encoding="utf-8") as fh:
        return fh.read()


WINGET_ONLY = """Name                 Id                    Version  Match
------------------------------------------------------------
VLC media player     VideoLAN.VLC          3.0.24   Moniker: vlc
pympress             Cimbali.pympress      1.8.6    Tag: vlc
VLC media player (N) VideoLAN.VLC.Nightly  4.0.0
"""
EVERY_SOURCE = """Name                 Id                    Version  Match        Source
--------------------------------------------------------------------------
VLC for Windows      9NBLGGH4VVNH          Unknown               msstore
VLC media player     VideoLAN.VLC          3.0.24   Moniker: vlc winget
pympress             Cimbali.pympress      1.8.6    Tag: vlc     winget
VLC media player (N) VideoLAN.VLC.Nightly  4.0.0                 winget
"""


class FakeJob:
    def __init__(self):
        self.cancelled = False
        self.data = {}
        self.sent = []
        self.pct = 0

    def progress(self, pct=None, text=None, force=False, **data):
        self.data.update(data)
        self.sent.append(dict(self.data))

    def check(self):
        if self.cancelled:
            raise jobs.Cancelled()


WAIT = 10  # the most a gate waits: only reached when the order it waits for never comes (a failure)


def until(cond, timeout=WAIT):
    end = time.monotonic() + timeout
    while not cond() and time.monotonic() < end:
        time.sleep(0.005)
    return cond()


def fake_winget(winget_s=0.02, every_s=0.15, every=EVERY_SOURCE, win=WINGET_ONLY, calls=None, gate_win=None, gate_all=None):
    """gate_win / gate_all: what the winget-source / every-source search waits for before it answers, so the order of
    the two answers is decided by the test, not by how fast a loaded PC starts and runs two threads."""
    def run(args, timeout=180, job=None):
        if calls is not None:
            calls.append((list(args), time.monotonic()))
        only = "--source" in args
        time.sleep(winget_s if only else every_s)
        gate = gate_win if only else gate_all
        if gate:
            gate()
        r = win if only else every
        if isinstance(r, Exception):
            raise r
        return r
    return run


class HangarSearch(unittest.TestCase):
    def setUp(self):
        p = [mock.patch.object(U, "_exe", return_value="winget.exe"), mock.patch.object(H, "_read", return_value={"ids": ["videolan.vlc"]})]
        for x in p:
            x.start()
            self.addCleanup(x.stop)

    def futures(self):
        """H.search's two futures, in the order it submits them (every source, then the winget source)."""
        made = []

        class Pool(ThreadPoolExecutor):
            def submit(self, *a, **k):
                f = super().submit(*a, **k)
                made.append(f)
                return f
        p = mock.patch.object(H, "ThreadPoolExecutor", Pool)
        p.start()
        self.addCleanup(p.stop)
        return made

    def test_both_searches_start_together(self):
        """At once, not one after the other: each search waits to see the other one running before it answers (one
        after the other, the first would wait alone until WAIT)."""
        calls, running, saw = [], [], []
        lock = threading.Lock()

        def run(args, timeout=180, job=None):
            with lock:
                calls.append(list(args))
                running.append(1)
            saw.append(until(lambda: len(running) == 2))
            return WINGET_ONLY if "--source" in args else EVERY_SOURCE
        with mock.patch.object(U, "_winget", side_effect=run):
            H.search(FakeJob(), "vlc")
        self.assertEqual(sorted(calls), [["search", "--query", "vlc"], ["search", "--query", "vlc", "--source", "winget"]])
        self.assertEqual(saw, [True, True])

    def test_the_answer_is_the_search_of_every_source_as_before(self):
        job = FakeJob()
        with mock.patch.object(U, "_winget", side_effect=fake_winget()):
            r = H.search(job, "vlc")
        old = H._search_items("vlc", EVERY_SOURCE, 40)  # what search() answered before: one search of every source
        self.assertEqual(r, old)
        self.assertEqual([x["id"] for x in r["items"]], ["9NBLGGH4VVNH", "VideoLAN.VLC", "Cimbali.pympress", "VideoLAN.VLC.Nightly"])
        self.assertEqual(r["items"][0]["source"], "msstore")
        self.assertTrue(r["items"][1]["installed"])

    def test_the_winget_rows_go_to_the_page_first(self):
        job = FakeJob()
        # the Store answers late: once the page has had the early rows (or never, the failure)
        gate = lambda: until(lambda: any("partial" in s for s in job.sent))  # noqa: E731
        with mock.patch.object(U, "_winget", side_effect=fake_winget(gate_all=gate)):
            r = H.search(job, "vlc")
        parts = [s["partial"] for s in job.sent if "partial" in s]
        self.assertTrue(parts)
        part = parts[0]
        self.assertEqual([x["id"] for x in part["items"]], ["VideoLAN.VLC", "Cimbali.pympress", "VideoLAN.VLC.Nightly"])
        self.assertTrue(all(x["source"] == "winget" for x in part["items"]))
        # the rows already shown keep their order in the answer, and none comes twice
        final = [x["id"] for x in r["items"]]
        self.assertEqual([i for i in final if i in {x["id"] for x in part["items"]}], [x["id"] for x in part["items"]])
        self.assertEqual(len(final), len(set(i.lower() for i in final)))
        self.assertNotIn("partial", job.data)  # the end message carries the answer only

    def test_nothing_early_when_the_winget_source_has_nothing_or_the_whole_search_came_first(self):
        job = FakeJob()
        with mock.patch.object(U, "_winget", side_effect=fake_winget(win="No package found matching input criteria.\n")):
            H.search(job, "netflix")
        self.assertFalse([s for s in job.sent if "partial" in s])
        job = FakeJob()
        made = self.futures()                        # the winget source answers once the whole search is done
        with mock.patch.object(U, "_winget", side_effect=fake_winget(winget_s=0.2, every_s=0.01, gate_win=lambda: until(lambda: made and made[0].done()))):
            r = H.search(job, "vlc")
        self.assertFalse([s for s in job.sent if "partial" in s])
        self.assertEqual(len(r["items"]), 4)

    def test_a_store_that_takes_too_long_leaves_the_winget_rows(self):
        job = FakeJob()
        with mock.patch.object(U, "_winget", side_effect=fake_winget(every=U.ToolError("Windows took too long to answer."))):
            r = H.search(job, "vlc")
        self.assertEqual([x["id"] for x in r["items"]], ["VideoLAN.VLC", "Cimbali.pympress", "VideoLAN.VLC.Nightly"])

    def test_both_failing_still_says_so(self):
        with mock.patch.object(U, "_winget", side_effect=fake_winget(win=U.ToolError("slow"), every=U.ToolError("slow"))):
            with self.assertRaises(U.ToolError):
                H.search(FakeJob(), "vlc")
        with mock.patch.object(U, "_winget", side_effect=fake_winget(win="", every=U.ToolError("slow"))):
            with self.assertRaises(U.ToolError):
                H.search(FakeJob(), "vlc")

    def test_a_failed_winget_source_search_still_answers(self):
        with mock.patch.object(U, "_winget", side_effect=fake_winget(win=OSError("broken"))):
            r = H.search(FakeJob(), "vlc")
        self.assertEqual(len(r["items"]), 4)

    def test_cancel(self):
        job = FakeJob()
        job.cancelled = True
        with mock.patch.object(U, "_winget", side_effect=fake_winget()):
            with self.assertRaises(jobs.Cancelled):
                H.search(job, "vlc")

    def test_the_limit_and_the_rest(self):
        rows = "\n".join(f"App {i:<16} Pub.App{i:<14} 1.0      winget" for i in range(50))
        text = "Name                 Id                    Version  Source\n" + "-" * 60 + "\n" + rows + "\n"
        with mock.patch.object(U, "_winget", side_effect=fake_winget(every=text, win=text)):
            r = H.search(FakeJob(), "app")
        self.assertEqual((len(r["items"]), r["more"]), (40, 10))

    def test_the_page_shows_them_and_animates_only_the_new_rows(self):
        js = read("stellarhub", "ui", "js", "modules", "hangar.js")
        ws = js[js.index("async function wingetSearch"):js.index("function wingetSecHTML")]
        self.assertIn("SH.job(ID, 'search', [q], { onProgress })", ws)
        self.assertIn("m.data.partial", ws)
        self.assertIn("S.ws.busy && !S.ws.items", ws)  # the early rows once, and never after the answer
        self.assertIn("updWs(true, shown)", ws)
        upd = js[js.index("function updWs(animate, shown)"):]
        upd = upd[:upd.index("\n}\n")]
        self.assertIn("!shown || !shown.has(r.dataset.w)", upd)
        self.assertIn("S.ws.busy || S.ws.part", upd)  # still searching the Store: the spinner stays
        self.assertIn("f.focus({ preventScroll: true })", upd)  # the focused row keeps the focus


if __name__ == "__main__":
    unittest.main()
