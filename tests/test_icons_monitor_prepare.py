"""Live Monitor and icons, optimization round 2 (3.1.1).

- Icons are turned into PNG with GDI instead of System.Drawing: its load cost the first icon of a run and it put
  every icon behind one lock. The pixels are the ones .NET gave (compared on ~440 icons here); .NET is still the
  fallback for what GDI doesn't read.
- Live Monitor's process counters open when the pointer reaches its dock button (monitor.prepare), not at the click;
  an open query holds 6-8 MB, so not at start, and it is closed again if Live Monitor isn't opened."""
import io
import os
import time
import unittest
from unittest import mock

from stellarhub.engine import monitor
from stellarhub.engine.removal import icons

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SYS = os.environ.get("SystemRoot", r"C:\Windows")


def pixels(png):
    from PIL import Image
    im = Image.open(io.BytesIO(png)).convert("RGBA")
    px = im.tobytes()
    # a fully transparent pixel has no colour to compare
    return im.size, bytes(b for i in range(0, len(px), 4) for b in ((0, 0, 0, 0) if px[i + 3] == 0 else px[i:i + 4]))


def hicon(path, idx, size=48):
    from ctypes import byref, wintypes
    h = wintypes.HICON()
    if icons._shell32.SHDefExtractIconW(path, idx, 0, byref(h), None, (size & 0xFFFF) | (size << 16)) != 0:
        return None
    return h.value


@unittest.skipUnless(os.name == "nt", "Windows")
class IconsWithoutDotNet(unittest.TestCase):
    SAMPLES = [(os.path.join(SYS, "notepad.exe"), 0), (os.path.join(SYS, "explorer.exe"), 0),
               (os.path.join(SYS, "System32", "imageres.dll"), -5308), (os.path.join(SYS, "System32", "shell32.dll"), -16826),
               (os.path.join(SYS, "System32", "shell32.dll"), 3), (os.path.join(SYS, "System32", "moricons.dll"), 9),
               (os.path.join(SYS, "System32", "pifmgr.dll"), 6)]

    def test_the_same_pixels_as_system_drawing(self):
        net = icons._dotnet()
        if not net:
            self.skipTest("no pythonnet here")
        IntPtr, Icon, ImageFormat, MemoryStream = net
        seen = 0
        for path, idx in self.SAMPLES:
            if not os.path.isfile(path):
                continue
            for size in (16, 32, 48):
                h = hicon(path, idx, size)
                if not h:
                    continue
                try:
                    mine = icons._gdi_png(h)
                    bmp = Icon.FromHandle(IntPtr(h)).ToBitmap()
                    ms = MemoryStream()
                    bmp.Save(ms, ImageFormat.Png)
                    theirs = bytes(ms.ToArray())
                    bmp.Dispose()
                finally:
                    icons._user32.DestroyIcon(h)
                self.assertTrue(mine, (path, idx, size))
                self.assertEqual(pixels(mine), pixels(theirs), (path, idx, size))
                seen += 1
        self.assertGreater(seen, 10)

    def test_old_icons_without_alpha_take_their_mask(self):
        """moricons.dll and pifmgr.dll hold 4- and 8-bit icons (Windows hands them over as 32 bits with no alpha): their
        transparency comes from the mask."""
        from ctypes import byref, sizeof
        masked = 0
        for name in ("moricons.dll", "pifmgr.dll"):
            path = os.path.join(SYS, "System32", name)
            for idx in range(0, 40) if os.path.isfile(path) else ():
                h = hicon(path, idx, 32)
                if not h:
                    continue
                try:
                    ii = icons._ICONINFO()
                    icons._gu32.GetIconInfo(h, byref(ii))
                    bm = icons._BITMAP()
                    icons._gdi.GetObjectW(ii.hbmColor, sizeof(bm), byref(bm))
                    dc = icons._gu32.GetDC(None)
                    color = icons._dib32(dc, ii.hbmColor, bm.bmWidth, abs(bm.bmHeight))
                    icons._gu32.ReleaseDC(None, dc)
                    icons._gdi.DeleteObject(ii.hbmColor)
                    icons._gdi.DeleteObject(ii.hbmMask)
                    if bm.bmBitsPixel == 32 and any(color[3::4]):
                        continue  # has its own alpha channel
                    _size, px = pixels(icons._gdi_png(h))
                finally:
                    icons._user32.DestroyIcon(h)
                alphas = set(px[3::4])
                self.assertLessEqual(alphas, {0, 255}, (name, idx))
                masked += alphas == {0, 255}
        if not masked:
            self.skipTest("no low-colour icon with a transparent part here")

    def test_a_valid_png(self):
        png = icons._png(2, 1, bytearray([255, 0, 0, 255, 0, 0, 255, 0]))
        from PIL import Image
        im = Image.open(io.BytesIO(png))
        self.assertEqual((im.size, im.mode), ((2, 1), "RGBA"))
        self.assertEqual(list(im.getdata()), [(255, 0, 0, 255), (0, 0, 255, 0)])

    def test_dotnet_is_not_loaded_for_ordinary_icons(self):
        with mock.patch.object(icons, "_dotnet", side_effect=AssertionError("System.Drawing loaded")), \
                mock.patch.dict(icons._mem, {}, clear=True):
            self.assertTrue(icons._hicon_png(os.path.join(SYS, "notepad.exe"), 0))
            self.assertTrue(icons.type_icon(".txt"))
            self.assertTrue(icons.windows_icon())

    def test_what_gdi_cant_read_still_goes_to_dotnet(self):
        with mock.patch.object(icons, "_gdi_png", return_value=None), mock.patch.object(icons, "_dotnet", return_value=False) as net:
            self.assertIsNone(icons._hicon_bytes(12345))
        net.assert_called_once()
        with mock.patch.object(icons, "_gdi_png", side_effect=OSError), mock.patch.object(icons, "_dotnet", return_value=False) as net:
            self.assertIsNone(icons._hicon_bytes(12345))
        net.assert_called_once()
        self.assertIsNone(icons._hicon_bytes(0))

    def test_a_bad_handle_gives_nothing(self):
        self.assertIsNone(icons._gdi_png(0))
        self.assertIsNone(icons._gdi_png(0x7FFF0001))

    def test_monitor_warm_up_does_not_load_dotnet(self):
        with mock.patch.object(icons, "_dotnet", side_effect=AssertionError("System.Drawing loaded")), \
                mock.patch.object(monitor, "_services", return_value={}):
            monitor._warm_rows()


class _FakePdh:
    made = []

    def __init__(self, paths):
        _FakePdh.made.append(self)
        self.collects = 0
        self.closed = False
        self.c = {"pid": 1}

    def healthy(self):
        return True

    def collect(self):
        self.collects += 1
        return True

    def close(self):
        self.closed = True


class MonitorPrepare(unittest.TestCase):
    DATA = ([("prog", 4242)], {"cpu": {4242: 1.0}, "ram": {4242: 2.0 * monitor.MB}, "io": {}}, {})

    def setUp(self):
        self._old = monitor._pdh, monitor._pdh_next, monitor._pdh_at, monitor._pdh_read, dict(monitor._prep)
        monitor._pdh, monitor._pdh_next, monitor._pdh_read = None, 0, False
        monitor._prep.update(thread=None, warm=None)
        _FakePdh.made.clear()
        self.patches = [mock.patch.object(monitor, "_PdhArray", _FakePdh), mock.patch.object(monitor, "_warm_rows"),
                        mock.patch.object(monitor, "_proc_icon", return_value=None),
                        mock.patch.object(monitor.psutil, "net_connections", return_value=[]),
                        mock.patch.object(monitor, "_find_exe", return_value=""),
                        mock.patch.object(monitor.threading, "Timer")]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        monitor._pdh, monitor._pdh_next, monitor._pdh_at, monitor._pdh_read, prep = self._old
        monitor._prep.clear()
        monitor._prep.update(prep)

    def prepared(self):
        self.assertTrue(monitor.prepare())
        monitor._prep["thread"].join(5)
        self.assertEqual(len(_FakePdh.made), 1)
        return _FakePdh.made[0]

    def read(self):
        with mock.patch.object(monitor, "_read_pdh", return_value=self.DATA):
            return monitor.processes()

    def test_the_visit_reads_the_query_prepare_opened(self):
        p = self.prepared()
        t0 = time.monotonic()
        r = self.read()
        self.assertEqual([g["key"] for g in r["list"]], ["prog.exe"])
        self.assertEqual(len(_FakePdh.made), 1)             # not opened again
        self.assertLess(time.monotonic() - t0, 0.5)         # no 0.5 s setup: only what is left of the 0.25 s first wait
        self.assertEqual(p.collects, 0)                     # the reading prepare took is the one compared with
        self.assertIs(monitor._pdh, p)
        self.assertTrue(monitor._pdh_read)

    def test_the_first_reading_still_spans_at_least_a_quarter_second(self):
        self.prepared()
        t0 = time.monotonic()
        self.read()
        self.assertGreaterEqual(time.monotonic() - monitor._pdh_at + (monitor._pdh_at - t0), 0.2)

    def test_a_reading_taken_long_ago_is_taken_again(self):
        p = self.prepared()
        monitor._pdh_at -= 30
        with mock.patch.object(monitor.time, "sleep") as sleep:
            self.read()
        self.assertEqual(p.collects, 1)
        sleep.assert_called_with(0.25)

    def test_once(self):
        self.prepared()
        self.assertFalse(monitor.prepare())
        self.read()
        self.assertFalse(monitor.prepare())
        self.assertEqual(len(_FakePdh.made), 1)

    def test_closed_again_when_live_monitor_is_not_opened(self):
        p = self.prepared()
        timer = monitor.threading.Timer
        self.assertEqual(timer.call_args[0][0], monitor.PREP_KEEP)
        monitor._drop_unread(p)
        self.assertTrue(p.closed)
        self.assertIsNone(monitor._pdh)

    def test_never_closed_once_read(self):
        p = self.prepared()
        self.read()
        monitor._drop_unread(p)
        self.assertFalse(p.closed)
        self.assertIs(monitor._pdh, p)

    def test_not_while_a_failed_setup_waits(self):
        monitor._pdh_next = time.monotonic() + 60
        self.assertFalse(monitor.prepare())
        self.assertEqual(_FakePdh.made, [])

    def test_never_raises(self):
        with mock.patch.object(monitor, "_PdhArray", side_effect=OSError):
            self.assertTrue(monitor.prepare())
            monitor._prep["thread"].join(5)
        self.assertIsNone(monitor._pdh)

    def test_exported_and_asked_from_the_dock(self):
        self.assertIn("prepare", monitor.EXPORTS)
        with open(os.path.join(ROOT, "stellarhub", "ui", "js", "shell.js"), encoding="utf-8") as fh:
            shell = fh.read()
        self.assertIn("e.target.closest('[data-go=\"monitor\"]')", shell)
        self.assertIn("SH.engine('monitor', 'prepare')", shell)
        self.assertIn("dock.addEventListener('pointerover', dockPrep); dock.addEventListener('focusin', dockPrep);", shell)  # round 3: monPrep is shared


if __name__ == "__main__":
    unittest.main()
