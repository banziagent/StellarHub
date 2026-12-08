"""4.0.0 (macOS and Linux): Live Monitor never ends what the system needs there (engine/monitor.py).

SYS_DIRS only knows Windows. On macOS / Linux end_process refuses, reading every process again (the page's button is
never trusted): PID 0 and 1, the kernel and its threads, launchd, kernel_task, WindowServer, loginwindow, init, systemd
and its services, kthreadd, the display server and the desktop's shell (Xorg, Xwayland, gnome-shell, kwin_*,
plasmashell, mutter), the session managers (gdm, sddm, lightdm), dbus-daemon, polkitd, StellarHub itself and what it
started, every process of another user (uid) and every program under /System, /usr/libexec, /sbin, /usr/sbin and
/lib/systemd. processes() marks those programs "sys", so the row shows no End task button.
The system is simulated (psutil's processes, this user's uid), so this runs on every system, Windows included."""
import unittest
from unittest import mock

from stellarhub.engine import monitor as M

ME = 1000
MINE = (ME, ME, ME)
ROOT = (0, 0, 0)


class FakeProc:
    def __init__(self, pid, name, exe, uids=MINE, ppid=500):
        self.info = {"pid": pid, "name": name, "exe": exe, "uids": uids, "ppid": ppid}
        self.pid = pid
        self.terminated = False

    def terminate(self):
        self.terminated = True


class KeepTable(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(M, "_my_uid", return_value=ME)
        p.start()
        self.addCleanup(p.stop)

    def keep(self, exe, name=None, uids=MINE, pid=4242, ppid=500):
        import os
        return M._posix_keep(pid, (name if name is not None else os.path.basename(exe),), exe, uids, ppid)

    def test_the_kernel_init_and_their_threads(self):
        self.assertTrue(M._posix_keep(0, ("kernel_task",), "", ROOT, 0))
        self.assertTrue(M._posix_keep(1, ("launchd",), "/sbin/launchd", ROOT, 0))
        self.assertTrue(M._posix_keep(1, ("systemd",), "/usr/lib/systemd/systemd", ROOT, 0))
        self.assertTrue(M._posix_keep(2, ("kthreadd",), "", ROOT, 0))
        self.assertTrue(M._posix_keep(77, ("kworker/0:1",), "", ROOT, 2))           # a kernel thread
        self.assertTrue(M._posix_keep(78, ("rcu_sched",), "/whatever", MINE, 2))     # child of kthreadd, whatever it says
        self.assertTrue(M._posix_keep(79, ("ghost",), "", MINE, 500))               # no program file to judge

    def test_the_named_system_processes(self):
        for exe in ("/usr/bin/launchd", "/opt/x/kernel_task", "/usr/local/WindowServer", "/opt/loginwindow",
                    "/usr/bin/init", "/usr/bin/systemd", "/usr/bin/systemd-journald", "/usr/bin/systemd-logind",
                    "/usr/bin/kthreadd", "/usr/lib/xorg/Xorg", "/usr/bin/Xwayland", "/usr/bin/gnome-shell",
                    "/usr/bin/kwin_wayland", "/usr/bin/kwin_x11", "/usr/bin/plasmashell", "/usr/bin/mutter",
                    "/usr/bin/gdm", "/usr/bin/gdm3", "/usr/lib/gdm-session-worker", "/usr/bin/sddm", "/usr/lib/sddm-helper",
                    "/usr/bin/lightdm", "/usr/bin/dbus-daemon", "/usr/bin/dbus-broker", "/usr/lib/polkit-1/polkitd",
                    "/usr/bin/gnome-session-binary", "/opt/stellarhub/StellarHub",
                    "/Applications/StellarHub.app/Contents/MacOS/StellarHub"):
            self.assertTrue(self.keep(exe), exe)       # even this user's own copy of the name

    def test_the_system_folders(self):
        for exe in ("/System/Library/CoreServices/Finder.app/Contents/MacOS/Finder", "/usr/libexec/trustd",
                    "/sbin/mount_apfs", "/usr/sbin/cupsd", "/lib/systemd/systemd-udevd",
                    "/usr/lib/systemd/systemd-resolved", "/usr/lib/systemd/user-thing"):
            self.assertTrue(self.keep(exe), exe)

    def test_other_users_and_set_uid_programs(self):
        self.assertTrue(self.keep("/usr/bin/python3", uids=ROOT))
        self.assertTrue(self.keep("/usr/bin/python3", uids=(1001, 1001, 1001)))
        self.assertTrue(self.keep("/usr/bin/passwd", uids=(ME, 0, 0)))              # set-uid: runs as root
        self.assertTrue(self.keep("/usr/bin/python3", uids=None))                   # the system does not say
        with mock.patch.object(M, "_my_uid", return_value=None):
            self.assertTrue(self.keep("/usr/bin/firefox"))

    def test_the_users_own_programs_can_be_ended(self):
        for exe in ("/usr/bin/firefox", "/usr/bin/python3", "/home/u/.local/bin/tool",
                    "/Applications/Firefox.app/Contents/MacOS/firefox", "/opt/google/chrome/chrome",
                    "/usr/bin/systemdish-not", "/usr/bin/xorgish"):
            self.assertFalse(self.keep(exe), exe)
        self.assertFalse(self.keep("/usr/bin/firefox", uids=(ME, ME, 0)))           # the saved uid alone does not count

    def test_stellarhub_itself(self):
        self.assertTrue(M._posix_keep(M.OWN, ("python3",), "/usr/bin/python3", MINE, 500))
        tree = M._own_tree({M.OWN: 1, 9001: M.OWN, 9002: 9001, 9003: 1})
        self.assertEqual(tree, {M.OWN, 9001, 9002})


class EndProcess(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.object(M, "_POSIX", True), mock.patch.object(M, "_my_uid", return_value=ME)):
            p.start()
            self.addCleanup(p.stop)

    def run_end(self, key, procs):
        with mock.patch.object(M.psutil, "process_iter", return_value=procs):
            return M.end_process(key)

    def test_refuses_whatever_the_page_asks(self):
        for name, exe, uids, pid, ppid in (
                ("systemd", "/usr/lib/systemd/systemd", ROOT, 1, 0), ("launchd", "/sbin/launchd", ROOT, 1, 0),
                ("kernel_task", "", ROOT, 0, 0), ("WindowServer", "/System/Library/PrivateFrameworks/SkyLight.framework/Resources/WindowServer", (88, 88, 88), 400, 1),
                ("loginwindow", "/System/Library/CoreServices/loginwindow.app/Contents/MacOS/loginwindow", MINE, 401, 1),
                ("gnome-shell", "/usr/bin/gnome-shell", MINE, 402, 300), ("Xwayland", "/usr/bin/Xwayland", MINE, 403, 402),
                ("plasmashell", "/usr/bin/plasmashell", MINE, 404, 300), ("kwin_wayland", "/usr/bin/kwin_wayland", MINE, 405, 300),
                ("dbus-daemon", "/usr/bin/dbus-daemon", MINE, 406, 300), ("polkitd", "/usr/lib/polkit-1/polkitd", (998, 998, 998), 407, 1),
                ("gdm", "/usr/sbin/gdm3", ROOT, 408, 1), ("sddm", "/usr/bin/sddm", ROOT, 409, 1), ("lightdm", "/usr/sbin/lightdm", ROOT, 410, 1),
                ("cupsd", "/usr/sbin/cupsd", ROOT, 411, 1), ("trustd", "/usr/libexec/trustd", MINE, 412, 1),
                ("kworker/0:1", "", ROOT, 413, 2), ("python3", "/usr/bin/python3", ROOT, 414, 1)):
            p = FakeProc(pid, name, exe, uids, ppid)
            r = self.run_end(name, [p])
            self.assertEqual(r, {"killed": 0, "denied": 1}, name)
            self.assertFalse(p.terminated, name)

    def test_ends_only_this_users_processes_of_that_program(self):
        mine1, mine2 = FakeProc(600, "python3", "/usr/bin/python3"), FakeProc(601, "python3", "/usr/bin/python3")
        roots = FakeProc(602, "python3", "/usr/bin/python3", ROOT, 1)
        other = FakeProc(603, "firefox", "/usr/bin/firefox")
        r = self.run_end("python3", [mine1, roots, mine2, other])
        self.assertEqual(r, {"killed": 2, "denied": 1})
        self.assertEqual([p.terminated for p in (mine1, mine2, roots, other)], [True, True, False, False])

    def test_never_stellarhub_nor_what_it_started(self):
        me = FakeProc(M.OWN, "python3", "/usr/bin/python3", MINE, 1)
        view = FakeProc(9001, "QtWebEngineProcess", "/usr/lib/qt6/libexec/QtWebEngineProcess2", MINE, M.OWN)
        helper = FakeProc(9002, "QtWebEngineProcess", "/opt/qt/QtWebEngineProcess", MINE, 9001)
        stranger = FakeProc(9003, "QtWebEngineProcess", "/opt/qt/QtWebEngineProcess", MINE, 1)
        r = self.run_end("qtwebengineprocess", [me, view, helper, stranger])
        self.assertEqual(r, {"killed": 1, "denied": 2})
        self.assertEqual([p.terminated for p in (view, helper, stranger)], [False, False, True])
        r = self.run_end("python3", [me])
        self.assertEqual(r, {"killed": 0, "denied": 1})
        self.assertFalse(me.terminated)

    def test_matches_the_program_files_name_too(self):
        # processes() keys a program by its file's name; the system's own name may be cut short (Linux: 15 letters)
        p = FakeProc(700, "gnome-text-edit", "/usr/bin/gnome-text-editor")
        self.assertEqual(self.run_end("gnome-text-editor", [p]), {"killed": 1, "denied": 0})
        self.assertEqual(self.run_end("", [p]), {"killed": 0, "denied": 0})

    def test_windows_keeps_its_own_rule(self):
        with mock.patch.object(M, "_POSIX", False), mock.patch.object(M, "_end_process_posix") as posix:
            with mock.patch.object(M.psutil, "process_iter", return_value=[]):
                self.assertEqual(M.end_process("x.exe"), {"killed": 0, "denied": 0})
        posix.assert_not_called()


class ProcessesMarksThem(unittest.TestCase):
    """processes()' "sys" on macOS / Linux: no End task button where end_process would refuse every process."""

    def setUp(self):
        self.procs = {
            1: ("systemd", "/usr/lib/systemd/systemd", ROOT, 0),
            300: ("gnome-shell", "/usr/bin/gnome-shell", MINE, 1),
            301: ("firefox", "/usr/bin/firefox", MINE, 300),
            302: ("python3", "/usr/bin/python3", MINE, 300),
            303: ("python3", "/usr/bin/python3", ROOT, 1),
            304: ("cupsd", "/usr/sbin/cupsd", ROOT, 1),
            305: ("sshd", "/usr/bin/sshd", ROOT, 1),
            M.OWN: ("stellarhub-dev", "/home/u/venv/bin/stellarhub-dev", MINE, 300),
            9001: ("QtWebEngineProcess", "/home/u/venv/qt/QtWebEngineProcess", MINE, M.OWN),
        }
        inst = [(v[0], pid) for pid, v in self.procs.items()]
        zero = {pid: 0.0 for pid in self.procs}
        data = (inst, {"cpu": zero, "ram": zero, "io": zero}, {})
        procs = self.procs

        class P:
            def __init__(self, pid):
                self.pid = pid

            def exe(self):
                return procs[self.pid][1]

        def facts(pid):
            return procs[pid][3], procs[pid][2]

        for p in (mock.patch.object(M, "_POSIX", True), mock.patch.object(M, "_my_uid", return_value=ME),
                  mock.patch.object(M, "_read_psutil", return_value=data), mock.patch.object(M, "_pdh", None),
                  mock.patch.object(M.psutil, "Process", P), mock.patch.object(M, "_posix_facts", side_effect=facts),
                  mock.patch.object(M.psutil, "net_connections", return_value=[]),
                  mock.patch.object(M, "_proc_icon", return_value=None), mock.patch.object(M, "_file_desc", return_value=None),
                  mock.patch.object(M, "_static", {}), mock.patch.object(M, "_pstat", {})):
            p.start()
            self.addCleanup(p.stop)

    def test_sys_follows_end_process(self):
        r = M.processes()
        g = {x["key"]: x for x in r["list"]}
        self.assertTrue(g["systemd"]["sys"])
        self.assertTrue(g["gnome-shell"]["sys"])
        self.assertTrue(g["cupsd"]["sys"])
        self.assertTrue(g["sshd"]["sys"])                     # root's: not this user's to end
        self.assertTrue(g["qtwebengineprocess"]["sys"])       # StellarHub's own web view
        self.assertTrue(g["stellarhub-dev"]["sys"] and g["stellarhub-dev"].get("own"))
        self.assertFalse(g["firefox"]["sys"])
        self.assertFalse(g["python3"]["sys"])                 # this user's python3 can be ended (root's is refused)

    def test_a_process_gone_is_forgotten(self):
        M.processes()
        self.assertIn(301, M._pstat)
        del self.procs[301]
        inst = [(v[0], pid) for pid, v in self.procs.items()]
        zero = {pid: 0.0 for pid in self.procs}
        with mock.patch.object(M, "_read_psutil", return_value=(inst, {"cpu": zero, "ram": zero, "io": zero}, {})):
            M.processes()
        self.assertNotIn(301, M._pstat)


if __name__ == "__main__":
    unittest.main()
