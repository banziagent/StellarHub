"""4.0.0 (macOS and Linux): what the interface does with this system's paths and names. The functions run in Node, taken
from the real files.

- core.js SH.path: a path that starts with "/" is joined, split and trimmed with "/"; any other one exactly as before
  ("C:\\Users").
- Storage Checker (storage.js): the paths it sends to the engine (Show in Finder / the folder, Move to the Trash, from
  Largest, the Map, Duplicates and Compare) were joined with "\\" ("/home/me\\a.iso": neither found nor moved); a
  whole drive is a mount point, not only a letter; when the engine names no drive the system's is "/", not "C:\\".
- Benchmark (benchmark.js): the system drive's fallback is "/" and a mount point is not repeated as its own label
  ("/ /, 200 GB free").
- Device Tester: the system key reads ⌘ on a Mac, Super on Linux, Win on Windows.
- The texts that named Windows' pieces (Check everything, the sound and import notes, the tray, access denied...) are
  switched on the system, each sentence translated (test_i18n_keys)."""
import json
import os
import re
import shutil
import unittest

from tests.test_ui_caps import block, node, read

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def upto(src, start, end):
    i = src.index(start)
    return src[i:src.index(end, i)]


def line(src, start):
    i = src.index(start)
    return src[i:src.index("\n", i)]


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class PathKit(unittest.TestCase):
    def run_js(self, script):
        code = block(read("js", "core.js"), "const pathKit = {", "\n};")
        return node(code + "\nconst out = x => console.log(JSON.stringify(x));\n" + script)

    def test_windows_paths_as_before(self):
        got = self.run_js(r"""const P = pathKit; out([P.join('C:\\Users', 'me'), P.join('C:\\', 'a.iso'), P.join('C:', 'x'),
          P.base('C:\\Users\\me\\a.iso'), P.dir('C:\\Users\\me\\a.iso'), P.dir('C:\\a.iso'), P.trim('C:\\'), P.trim('D:\\Games\\'),
          P.isRoot('C:\\'), P.isRoot('C:'), P.isRoot('C:\\Users'), P.sep('C:\\x'), P.posix('\\\\server\\share')]);""")
        self.assertEqual(got, ["C:\\Users\\me", "C:\\a.iso", "C:\\x", "a.iso", "C:\\Users\\me", "C:", "C:", "D:\\Games",
                               True, True, False, "\\", False])

    def test_posix_paths(self):
        got = self.run_js(r"""const P = pathKit; out([P.join('/', 'home'), P.join('/home/me', 'a.iso'), P.join('/media/usb/', 'x'),
          P.base('/home/me/a.iso'), P.base('/'), P.base('/media/usb/'), P.dir('/home/me/a.iso'), P.dir('/a.iso'),
          P.trim('/'), P.trim('/media/usb/'), P.isRoot('/'), P.isRoot('/home'), P.sep('/x')]);""")
        self.assertEqual(got, ["/home", "/home/me/a.iso", "/media/usb/x", "a.iso", "/", "usb", "/home/me", "/", "/",
                               "/media/usb", True, False, "/"])


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class StorageChecker(unittest.TestCase):
    def run_js(self, os_name, script):
        src = read("js", "modules", "storage.js")
        code = "\n".join([
            block(read("js", "core.js"), "const pathKit = {", "\n};"),
            f"const SH = {{ caps: {{ os: {json.dumps(os_name)} }}, path: pathKit }};",
            "const T = (s, v) => s.replace(/\\{(\\w+)\\}/g, (m, k) => v && k in v ? v[k] : m); const esc = s => String(s);",
            "const ST = { real: true, drives: [], target: null, info: null };",
            line(src, "const P = SH.path;"), line(src, "const wp = "),
            upto(src, "const sysRoot = ", "const isAnc = "),
            line(src, "const fullPath = "), line(src, "const copyPath = "),
            "const out = x => console.log(JSON.stringify(x));",
            "const tree = (names, file) => { let p = null; for (const n of names) p = { name: n, parent: p }; return file ? { name: file, parent: p } : p; };",
        ])
        return node(code + "\n" + script)

    def test_linux_paths_sent_to_the_engine(self):
        got = self.run_js("linux", r"""
          ST.drives = [{ root: '/', letter: '/', system: true }, { root: '/media/me/USB', letter: 'USB', system: false }];
          const r = [];
          ST.info = { target: '/', disk: { root: '/' } };
          r.push(pathOf(tree(['/', 'home', 'me'], 'a.iso')), isWholeDrive(), targetShort(), targetName());
          ST.info = { target: '/home/me', disk: { root: '/' } };
          r.push(pathOf(tree(['/home/me', 'Videos'], 'clip.mkv')), pathOf(tree(['/home/me'])), isWholeDrive(), targetShort());
          ST.info = { target: '/media/me/USB', disk: { root: '/media/me/USB' } };
          r.push(isWholeDrive(), targetName());
          r.push(fullPath({ folder: '/home/me/Downloads', name: 'a.iso' }), fullPath({ folder: '/', name: 'swapfile' }),
                 copyPath({ name: 'b.zip' }, ['/home/me/x', '']), copyPath({ name: 'b.zip' }, ['/x', '', '/x/b.zip']));
          r.push(targetLabel('/'), targetLabel('/media/me/USB'), targetLabel('/home/me/Projects'), sysRoot(), wp('/home/me'));
          out(r);""")
        self.assertEqual(got, ["/home/me/a.iso", True, "/", "Drive /",
                               "/home/me/Videos/clip.mkv", "/home/me", False, "me",
                               True, "Drive USB",
                               "/home/me/Downloads/a.iso", "/swapfile", "/home/me/x/b.zip", "/x/b.zip",
                               "/", "USB", "Projects", "/", "/<wbr>home/<wbr>me"])

    def test_windows_unchanged(self):
        got = self.run_js("windows", r"""
          ST.drives = [{ root: 'C:\\', letter: 'C:', system: true }];
          const r = [];
          ST.info = { target: 'C:\\', disk: { root: 'C:\\' } };
          r.push(pathOf(tree(['C:', 'Users', 'me'], 'a.iso')), pathOf(tree(['C:'])), isWholeDrive(), targetShort(), targetName());
          ST.info = { target: 'D:\\Games', disk: { root: 'D:\\' } };
          r.push(pathOf(tree(['Games', 'Steam'], 'x.vpk')), isWholeDrive(), targetShort());
          r.push(fullPath({ folder: 'C:\\Users\\me', name: 'a.iso' }), fullPath({ folder: 'C:\\', name: 'pagefile.sys' }),
                 copyPath({ name: 'b.zip' }, ['C:\\x', '']), targetLabel('C:\\'), targetLabel('D:\\Games'), sysRoot(), wp('C:\\Users'));
          out(r);""")
        self.assertEqual(got, ["C:\\Users\\me\\a.iso", "C:\\", True, "C:", "Drive C:",
                               "D:\\Games\\Steam\\x.vpk", False, "Games",
                               "C:\\Users\\me\\a.iso", "C:\\pagefile.sys", "C:\\x\\b.zip", "C:", "Games", "C:\\",
                               "C:\\<wbr>Users"])

    def test_no_windows_path_is_built_anywhere_in_the_file(self):
        """Every join / split of a path goes through SH.path (P) or knows the drive letter's own form."""
        src = read("js", "modules", "storage.js")
        real = "\n".join(x for x in src.splitlines() if "U + " not in x and "Date.parse(t)" not in x)   # the sample data aside
        for bad in ("+ '\\\\' +", "split('\\\\').pop()", "'C:\\\\').replace", "|| 'C:\\\\'"):
            self.assertNotIn(bad, real, bad)


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class BenchmarkAndTester(unittest.TestCase):
    def test_drive_labels_and_fallback(self):
        src = read("js", "modules", "benchmark.js")
        code = "\n".join([block(read("js", "core.js"), "const pathKit = {", "\n};"),
                          "const SH = { caps: { os: 'linux' }, path: pathKit };",
                          line(src, "const sysDrive = "), line(src, "const driveLabel = "),
                          "const out = x => console.log(JSON.stringify(x));"])
        got = node(code + r"""
          const r = [sysDrive(), driveLabel({ letter: '/', label: '/' }), driveLabel({ letter: '/media/me/USB', label: 'USB' }),
            driveLabel({ letter: '/media/me/USB', label: 'Photos' }), driveLabel({ letter: '/', label: '' })];
          SH.caps.os = 'windows';
          r.push(sysDrive(), driveLabel({ letter: 'C:', label: 'Windows' }), driveLabel({ letter: 'D:', label: '' }));
          out(r);""")
        self.assertEqual(got, ["/", "", "", "Photos", "", "C:", "Windows", ""])

    def test_the_system_key(self):
        src = read("js", "modules", "tester.js")
        code = "\n".join(["const SH = { caps: { os: 'macos' } };", line(src, "const sysKeyLabel = "),
                          "const out = x => console.log(JSON.stringify(x));"])
        got = node(code + r"""const r = [sysKeyLabel('MetaLeft'), sysKeyLabel('KeyA')]; SH.caps.os = 'linux'; r.push(sysKeyLabel('MetaRight'));
          SH.caps.os = 'windows'; r.push(sysKeyLabel('MetaLeft') === undefined); out(r);""")
        self.assertEqual(got, ["⌘", None, "Super", True])


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class AccessDenied(unittest.TestCase):
    def test_a_posix_refusal_reads_as_a_sentence_and_windows_as_before(self):
        from tests.test_ui_dialogs import js_function, js_line
        shell = read("js", "shell.js")
        code = "\n".join([
            r"const SH = { caps: { os: 'linux' }, osFamily: () => 'Linux', t: (s, v) => s.replace(/\{(\w+)\}/g, (m, k) => v[k]) };",
            "const esc = s => s; const out = x => console.log(JSON.stringify(x));",
            js_line(shell, "const ACCESS_DENIED = "), js_line(shell, "const POSIX_DENIED = "), js_function(shell, "toastText")])
        got = node(code + r"""
          const r = [], span = {};
          toastText(span, "Couldn't move it: [Errno 13] Permission denied: '/etc/x'"); r.push(span.innerHTML);
          toastText(span, 'Nothing to clean'); r.push(span.innerHTML);
          SH.caps.os = 'windows';
          toastText(span, "Couldn't move it: [Errno 13] Permission denied: '/etc/x'"); r.push(span.innerHTML);
          toastText(span, 'Nothing was fixed: [WinError 5] Access is denied'); r.push(span.innerHTML);
          out(r);""")
        self.assertEqual(got, [
            "<span class=\"tm\">Couldn't move it. Linux denied access.</span><small class=\"tt\">[Errno 13] Permission denied: '/etc/x'</small>",
            "<span class=\"tm\">Nothing to clean</span>",
            "<span class=\"tm\">Couldn't move it: [Errno 13] Permission denied: '/etc/x'</span>",
            "<span class=\"tm\">Nothing was fixed. Windows denied access.</span><small class=\"tt\">[WinError 5] Access is denied</small>"])


class WindowsSentencesAreSwitched(unittest.TestCase):
    """Each Windows sentence of the always-visible interface sits behind a check of the system, next to its macOS /
    Linux one (the strings themselves are checked for every language by test_i18n_keys)."""
    CASES = [
        ("home.js", "Looks for new drivers and program updates", "Looks for program updates. Nothing changes"),
        ("home.js", "Check everything: drivers, updates, cleanup, startup and privacy", "Check everything: program updates"),
        ("home.js", "t('No device errors')", "Disks, temperatures and free space over time"),
        ("shell.js", "Opening and quitting, administrator mode,", "Opening and quitting, updates, controllers"),
        ("shell.js", "(open when Windows starts, always open as administrator)", "(open at sign-in)"),
        ("shell.js", "The X hides the window; StellarHub keeps running in the tray.", "keeps running in the menu bar"),
        ("shell.js", "Storage Checker, Super Optimizer, Privacy & Security and Program Updater", "Storage Checker and Program Updater check"),
        ("shell.js", "Python, pywebview and WebView2;", "Python, pywebview and {engine};"),
        ("shell.js", "Windows did not allow changing automatic startup.", "{os} did not allow changing automatic startup."),
    ]

    def test_each_one_has_its_other_system_sentence_on_the_same_line(self):
        for f, win, other in self.CASES:
            src = read("js", f)
            i = src.index(win)
            ln = src[src.rindex("\n", 0, i) + 1:i + 700]   # the sentence and what follows it
            self.assertIn(other, ln, (f, win))
            self.assertRegex(ln, r"SH\.caps\.os|isWin\(\)|os: '(windows|posix)'|SH\.has\(", (f, win))

    def test_palette_profiles_and_live_monitor(self):
        prof = read("js", "profiles.js")
        self.assertEqual(len(re.findall(r"cap: 'profiles'", prof)), 3)        # no Profiles on macOS / Linux
        mon = read("js", "modules", "monitor.js")
        self.assertIn("_t('Not available')", mon)                                # a drive without SMART verdict
        self.assertIn("if (SH.caps.os === 'windows') S(el, 'oCt').title = why.cpuTemp();", mon)   # elsewhere: only while missing
        for f in ("health.js", "weekly.js", "home.js"):                          # Live Monitor's Health tab is Windows'
            self.assertNotIn("tab: 'health' }", read("js", f), f)


if __name__ == "__main__":
    unittest.main()
