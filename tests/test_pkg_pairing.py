"""StellarHub.exe and StellarHub.pkg (the code it runs, beside it since 3.1.1) are always replaced together.

The installer rolled back a stopped copy by deleting the files it had added and leaving the ones it had overwritten
in their new version: in a sandbox, an update from 3.1.0 that failed at its last file left the new StellarHub.exe
without any StellarHub.pkg, and StellarHub no longer started. It now keeps copies of both and puts them back with the
runtime. The portable update copies the new files beside the old ones first and swaps them in by renames; a failure
puts the old files back and removes what the update added."""
import json
import os
import re
import shutil
import tempfile
import unittest
from unittest import mock

os.environ["STELLARHUB_NO_DIALOGS"] = "1"
os.environ["STELLARHUB_NO_SPLASH"] = "1"

from stellarhub.engine import selfupdate as su  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def iss():
    with open(os.path.join(ROOT, "packaging", "StellarHub.iss"), encoding="utf-8-sig") as fh:
        return fh.read()


def proc(text, name):
    m = re.search(r"(?ms)^procedure %s\b.*?^end;" % name, text)
    assert m, name
    return m.group(0)


class Installer(unittest.TestCase):
    def test_both_are_copied_aside_before_the_files_are_replaced(self):
        step = proc(iss(), "CurStepChanged")
        install = step[step.index("ssInstall"):step.index("ssPostInstall")]
        self.assertIn("BackUpProgramFile('{#AppExe}')", install)
        self.assertIn("BackUpProgramFile('StellarHub.pkg')", install)

    def test_a_copy_not_a_rename(self):
        """A StellarHub.exe still in use must stop Setup before anything is replaced, as it always did: renamed, the
        new files would go in beside a program still running the old ones."""
        f = re.search(r"(?ms)^function BackUpProgramFile\b.*?^end;", iss()).group(0)
        self.assertIn("FileCopy(F, F + '.bak', False)", f)
        self.assertNotIn("RenameFile", f)

    def test_put_back_when_the_installation_did_not_finish(self):
        d = proc(iss(), "DeinitializeSetup")
        block = d[d.index("if not RuntimeInstalled then"):]
        self.assertIn("PutBackProgramFile('{#AppExe}')", block)
        self.assertIn("PutBackProgramFile('StellarHub.pkg')", block)
        # before StellarHub is opened again after a failed update
        self.assertLess(d.index("PutBackProgramFile('StellarHub.pkg')"), d.index("ReopenAfterUpdate"))

    def test_an_unchanged_file_is_left_and_a_busy_one_retried(self):
        p = proc(iss(), "PutBackProgramFile")
        self.assertIn("GetSHA256OfFile(F) = GetSHA256OfFile(F + '.bak')", p)
        self.assertIn("Sleep(500)", p)

    def test_the_copies_go_once_installed_and_with_the_uninstaller(self):
        step = proc(iss(), "CurStepChanged")
        post = step[step.index("ssPostInstall"):]
        self.assertIn("DeleteFile(AppDirAtInstall + '\\{#AppExe}.bak')", post)
        self.assertIn("DeleteFile(AppDirAtInstall + '\\StellarHub.pkg.bak')", post)
        un = iss().split("[UninstallDelete]", 1)[1].split("[Code]", 1)[0]
        for name in ("{app}\\_internal.bak", "{app}\\{#AppExe}.bak", "{app}\\StellarHub.pkg.bak"):
            self.assertIn(f'Name: "{name}"', un)

    def test_the_archive_is_installed_and_uninstalled_with_the_program(self):
        """[Files] takes the whole build folder (StellarHub.pkg with it), so Inno's log removes it on uninstall."""
        self.assertIn('Source: "..\\build\\dist\\StellarHub\\*"; DestDir: "{app}"', iss())


def tree(root, files):
    for rel, content in files.items():
        p = os.path.join(root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as fh:
            fh.write(content)


def listing(root):
    out = {}
    for base, _dirs, files in os.walk(root):
        for f in files:
            p = os.path.join(base, f)
            with open(p) as fh:
                out[os.path.relpath(p, root).replace(os.sep, "/")] = fh.read()
    return out


class PortableSwap(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.dst = os.path.join(self.root, "StellarHub")
        self.src = os.path.join(self.dst, "update", "new", "StellarHub")
        # 3.1.0: the code inside the exe, no StellarHub.pkg
        tree(self.dst, {"StellarHub.exe": "old exe", "_internal/old.dll": "old", "Data/settings.json": "{}",
                        "StellarHub.portable": "m"})
        tree(self.src, {"StellarHub.exe": "new exe", "StellarHub.pkg": "new pkg", "_internal/new.dll": "new",
                        "StellarHub.portable": "m"})
        self.before = {k: v for k, v in listing(self.dst).items() if not k.startswith("update/")}

    def finish(self, replace=None):
        with mock.patch.object(su, "install_dir", lambda: self.src), mock.patch.object(su.subprocess, "Popen"), \
                mock.patch.object(su, "_replace", replace or su._replace):
            return su.finish_update(self.dst, "999999")

    def program(self):
        return {k: v for k, v in listing(self.dst).items() if not k.startswith("update/")}

    def test_the_new_files_go_in_together(self):
        self.assertEqual(self.finish(), 0)
        self.assertEqual(self.program(), {"StellarHub.exe": "new exe", "StellarHub.pkg": "new pkg",
                                          "_internal/new.dll": "new", "Data/settings.json": "{}",
                                          "StellarHub.portable": "m"})
        self.assertFalse([n for n in os.listdir(self.dst) if n.endswith((".old", ".new"))])

    def test_a_failure_at_the_runtime_puts_the_old_program_back(self):
        """The exe and the archive were already swapped when _internal could not be: all of it goes back, and the
        StellarHub.pkg the old version never had goes away."""
        real = su._replace

        def replace(a, b, seconds=10):
            if os.path.basename(a) == "_internal":
                raise PermissionError(5, "in use")
            return real(a, b, 0)
        self.assertEqual(self.finish(replace), 5)
        self.assertEqual(self.program(), self.before)
        self.assertFalse([n for n in os.listdir(self.dst) if n.endswith((".old", ".new"))])
        with open(os.path.join(self.dst, "update", "state.json")) as fh:
            self.assertEqual(json.load(fh)["st"], "failed")

    def test_a_failure_while_copying_changes_nothing(self):
        with mock.patch("shutil.copytree", side_effect=OSError(28, "disk full")):
            self.assertEqual(self.finish(), 5)
        self.assertEqual(self.program(), self.before)
        self.assertFalse([n for n in os.listdir(self.dst) if n.endswith((".old", ".new"))])

    def test_a_copy_that_fails_halfway_leaves_nothing_behind(self):
        """A full USB stick: _internal.new was made and half filled when the copy failed. It stayed in the program
        folder (hundreds of MB on a drive already full) until the next update."""
        def half(a, b, *k, **kw):
            os.makedirs(b)
            with open(os.path.join(b, "part.dll"), "w") as fh:
                fh.write("half")
            raise OSError(28, "No space left on device")
        with mock.patch("shutil.copytree", side_effect=half):
            self.assertEqual(self.finish(), 5)
        self.assertEqual(self.program(), self.before)
        self.assertFalse([n for n in os.listdir(self.dst) if n.endswith((".old", ".new"))])

    def test_the_old_program_comes_back_while_an_antivirus_reads_the_new_exe(self):
        """_internal can't be swapped, and the new StellarHub.exe just put in place is still read by an antivirus for
        a moment: it is moved away with the same patience as on the way in. Before, its delete failed quietly, the old
        exe could not take its place, and the new exe was started beside the old StellarHub.pkg."""
        real_replace, os_replace, os_remove = su._replace, os.replace, os.remove
        armed, busy = [False], [0]

        def is_new_exe(p):
            try:
                with open(p) as fh:
                    return fh.read() == "new exe" and os.path.basename(p) == "StellarHub.exe"
            except OSError:
                return False

        def replace(a, b, seconds=10):
            if os.path.basename(a) == "_internal":
                armed[0] = True
                raise PermissionError(5, "in use")
            return real_replace(a, b, seconds)

        def scanned(fn):
            def f(a, *rest):
                if armed[0] and busy[0] < 3 and (is_new_exe(a) or (rest and is_new_exe(rest[0]))):
                    busy[0] += 1
                    raise PermissionError(5, "being scanned")
                return fn(a, *rest)
            return f
        with mock.patch.object(su.os, "replace", scanned(os_replace)), mock.patch.object(su.os, "remove", scanned(os_remove)), \
                mock.patch.object(su.time, "sleep"), mock.patch.object(su.subprocess, "Popen") as popen, \
                mock.patch.object(su, "install_dir", lambda: self.src), mock.patch.object(su, "_replace", replace):
            self.assertEqual(su.finish_update(self.dst, "999999"), 5)
        self.assertEqual(self.program(), self.before)
        self.assertFalse([n for n in os.listdir(self.dst) if n.endswith((".old", ".new", ".failed"))])
        popen.assert_called_once()

    def test_a_rollback_that_cannot_finish_starts_nothing(self):
        real_replace = su._replace

        def replace(a, b, seconds=10):
            if os.path.basename(a) == "_internal" or os.path.basename(a) == "StellarHub.exe.old":
                raise PermissionError(5, "in use")
            return real_replace(a, b, 0)
        with mock.patch.object(su, "install_dir", lambda: self.src), \
                mock.patch.object(su.subprocess, "Popen") as popen, mock.patch.object(su, "_replace", replace):
            self.assertEqual(su.finish_update(self.dst, "999999"), 5)
        popen.assert_not_called()          # no new exe started beside the old StellarHub.pkg (or none at all)
        with open(os.path.join(self.dst, "update", "state.json")) as fh:
            self.assertEqual(json.load(fh)["why"], "rollback")

    def test_what_an_update_stopped_by_force_left_is_replaced(self):
        tree(self.dst, {"StellarHub.pkg.new": "half", "_internal.new/x.dll": "half"})
        self.assertEqual(self.finish(), 0)
        self.assertEqual(self.program()["StellarHub.pkg"], "new pkg")
        self.assertFalse([n for n in os.listdir(self.dst) if n.endswith((".old", ".new"))])

    def test_a_rename_is_tried_again_while_an_antivirus_reads_the_file(self):
        calls = []

        def flaky(a, b):
            calls.append(a)
            if len(calls) == 1:
                raise PermissionError(5, "scanning")
        with mock.patch.object(su.os, "replace", flaky), mock.patch.object(su.time, "sleep"):
            su._replace("a", "b", seconds=5)
        self.assertEqual(len(calls), 2)
        with mock.patch.object(su.os, "replace", side_effect=PermissionError(5, "x")), \
                mock.patch.object(su.time, "sleep"), self.assertRaises(PermissionError):
            su._replace("a", "b", seconds=0)


if __name__ == "__main__":
    unittest.main()
