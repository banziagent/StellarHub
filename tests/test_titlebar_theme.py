"""winmgr.style_titlebar (round 6, #38): it painted Deep space's dark color (config.BG) with a dark title whatever the
theme and the mode; it follows the theme's --void in the mode in use now, as the windows do since #26."""
import unittest
from unittest import mock

from stellarhub import winmgr


class TitleBarFollowsTheTheme(unittest.TestCase):
    def test_the_themes_color_and_mode(self):
        calls = []

        class Dwm:
            @staticmethod
            def DwmSetWindowAttribute(hwnd, attr, ref, size):
                calls.append((attr, ref._obj.value))
        win = mock.Mock()
        win.native.Handle.ToInt32.return_value = 1
        with mock.patch.object(winmgr.ctypes, "windll", mock.Mock(dwmapi=Dwm)), \
                mock.patch.object(winmgr, "theme", return_value="dusk"), mock.patch.object(winmgr, "_light", [False]):
            winmgr.style_titlebar(win)
        got = dict(calls)
        self.assertEqual(got[20], 1)
        self.assertEqual(got[35], 0x2F1A11)                 # Dusk's #111A2F as 0x00BBGGRR
        calls.clear()
        with mock.patch.object(winmgr.ctypes, "windll", mock.Mock(dwmapi=Dwm)), \
                mock.patch.object(winmgr, "theme", return_value="eclipse"), mock.patch.object(winmgr, "_light", [True]):
            winmgr.style_titlebar(win)
        got = dict(calls)
        self.assertEqual(got[20], 0)
        self.assertEqual(got[35], 0xF5F1EE)                 # Zenith's #EEF1F5


if __name__ == "__main__":
    unittest.main()
