"""4.0.0 phase 2.1: the Program Updater on macOS and Linux (stellarhub/platform/{posix,macos,linux}/packages.py and
engine/updater.py handing its jobs to them).

- The parsers read what the tools print (tests/fixtures/platform/packages/: brew, mas, softwareupdate, pkcon, flatpak,
  snap, checkupdates) into rows with the keys of the winget rows the page already shows.
- A missing tool is an empty list and found=False, never an exception; nothing runs a command when an id does not
  have its manager's format; Arch updates only "*" with confirmed=True; privileges only through pkexec / osascript.
- engine/updater.py hands scan_apps / scan_windows / install(kind "pkg") to the layer where NATIVE is False, and
  keeps winget on Windows.
Pure: every command is mocked, so this runs on every system. The real tools are tested by test_packages_live.py in CI."""
import os
import unittest
from unittest import mock

from stellarhub.platform.linux import packages as lin
from stellarhub.platform.macos import packages as mac
from stellarhub.platform.posix import packages as P
from stellarhub.platform.windows import packages as win

FIX = os.path.join(os.path.dirname(__file__), "fixtures", "platform", "packages")
# the keys every row of engine/updater.scan_apps has (the page reads them all)
ROW_KEYS = {"id", "kind", "name", "pub", "from", "to", "source", "cat", "mb", "admin", "reboot", "notes", "optional",
            "unknownVersion", "pinned", "user"}


def fixture(name):
    with open(os.path.join(FIX, name), encoding="utf-8") as fh:
        return fh.read()


class Job:
    cancelled = False

    def __init__(self):
        self.lines, self.prog = [], []

    def log(self, line):
        self.lines.append(line)

    def progress(self, *a, **k):
        self.prog.append(a)

    def check(self):
        pass


def check_rows(tc, rows):
    ids = [r["id"] for r in rows]
    tc.assertEqual(len(ids), len(set(ids)), "row ids are unique")
    for r in rows:
        tc.assertTrue(ROW_KEYS <= set(r), (ROW_KEYS - set(r), r))
        tc.assertEqual(r["kind"], "pkg")
        tc.assertIn(r["cat"], ("apps", "system", "security"))
        tc.assertFalse(r["admin"])   # privileges are asked per action, never "admin mode"
        tc.assertIsInstance(r["notes"], list)
        tc.assertTrue(r["name"] and r["ref"])


class Parsers(unittest.TestCase):
    def test_brew_outdated_with_names_and_pins(self):
        info = P.parse_brew_info(fixture("brew_info_casks.json"))
        rows, pins = P.parse_brew_outdated(fixture("brew_outdated.json"), info)
        check_rows(self, rows)
        by = {r["id"]: r for r in rows}
        self.assertEqual(sorted(by), ["brew:cask:firefox", "brew:cask:visual-studio-code", "brew:formula:node",
                                      "brew:formula:openssl@3"])
        ff = by["brew:cask:firefox"]
        self.assertEqual((ff["name"], ff["from"], ff["to"], ff["scope"], ff["pub"]),
                         ("Mozilla Firefox", "133.0", "133.0.3", "cask", "Homebrew Cask"))
        self.assertEqual(ff["notes"], ["Web browser"])
        self.assertEqual(by["brew:cask:visual-studio-code"]["from"], "1.95.3")   # older brew: a string, not a list
        self.assertEqual(by["brew:formula:openssl@3"]["name"], "openssl@3")
        self.assertTrue(by["brew:formula:node"]["pinned"])
        self.assertEqual(pins, {"brew:formula:node": "23.3.0"})
        self.assertEqual(P.parse_brew_outdated("not json"), ([], {}))

    def test_mas_outdated_both_formats(self):
        rows = P.parse_mas_outdated(fixture("mas_outdated.txt"))
        check_rows(self, rows)
        self.assertEqual([(r["ref"], r["name"], r["from"], r["to"]) for r in rows],
                         [("497799835", "Xcode", "16.1", "16.2"),
                          ("1295203466", "Microsoft Remote Desktop", "10.9.10", "11.0.0"),
                          ("409183694", "Keynote", "14.2", "14.3")])
        self.assertEqual(P.parse_mas_outdated("Warning: something\n"), [])

    def test_softwareupdate_is_listed_only(self):
        rows = P.parse_softwareupdate(fixture("softwareupdate.txt"))
        check_rows(self, rows)
        self.assertEqual(len(rows), 4)
        self.assertTrue(all(r["manual"] for r in rows))
        clt, macos, bsi, stp = rows
        self.assertEqual((clt["name"], clt["to"], clt["cat"]), ("Command Line Tools for Xcode", "16.2", "system"))
        self.assertAlmostEqual(clt["mb"], 901.2, places=1)
        self.assertTrue(macos["reboot"])
        self.assertFalse(clt["reboot"])
        self.assertEqual(bsi["cat"], "security")
        self.assertEqual(bsi["to"], "15.2 (a)")
        self.assertTrue(stp["optional"])
        self.assertEqual(P.parse_softwareupdate("Software Update Tool\n\nNo new software available.\n"), [])

    def test_pkcon_split_names_and_ids(self):
        self.assertEqual(P.split_printable("libgtk-3-0t64-3.24.41-4ubuntu1.3.amd64"),
                         ("libgtk-3-0t64", "3.24.41-4ubuntu1.3", "amd64"))
        self.assertEqual(P.split_printable("vim-common-2:9.1.0016-1ubuntu7.6.all"),
                         ("vim-common", "2:9.1.0016-1ubuntu7.6", "all"))
        self.assertEqual(P.split_printable("base-files-13ubuntu10.2.amd64"), ("base-files", "13ubuntu10.2", "amd64"))
        self.assertEqual(P.split_printable("kernel-core-6.12.5-200.fc41.x86_64"),
                         ("kernel-core", "6.12.5-200.fc41", "x86_64"))
        self.assertIsNone(P.split_printable("noversion"))

    def test_pkcon_get_updates(self):
        rows = P.parse_pkcon_updates(fixture("pkcon_get_updates.txt"))
        check_rows(self, rows)
        by = {r["name"]: r for r in rows}
        self.assertEqual(sorted(by), ["base-files", "libgtk-3-0t64", "linux-generic", "openssl", "tzdata", "vim-common"])
        self.assertEqual(by["openssl"]["cat"], "security")
        self.assertEqual(by["openssl"]["ref"], "openssl;3.0.13-0ubuntu3.5;amd64;ubuntu-noble-security")
        self.assertEqual(by["openssl"]["to"], "3.0.13-0ubuntu3.5")
        self.assertEqual(by["tzdata"]["cat"], "system")
        self.assertTrue(by["linux-generic"]["optional"])   # Blocked: held back by the system
        self.assertTrue(all(r["batch"] == "packagekit" for r in rows))
        fed = P.parse_pkcon_updates(fixture("pkcon_get_updates_fedora.txt"))
        self.assertEqual([(r["name"], r["to"], r["cat"]) for r in fed],
                         [("kernel-core", "6.12.5-200.fc41", "system"), ("firefox", "133.0.3-1.fc41", "security"),
                          ("python3-libdnf5", "5.2.8.1-1.fc41", "system")])
        self.assertEqual(P.parse_pkcon_updates("There are no updates available at this time.\n"), [])

    def test_pkgcli_list_updates(self):
        """PackageKit 1.3.4+ (Ubuntu 26.04): pkgcli's JSON lines."""
        rows = P.parse_pkgcli_updates(fixture("pkgcli_list_updates.jsonl"))
        check_rows(self, rows)
        by = {r["name"]: r for r in rows}
        self.assertEqual(list(by), ["openssl", "tzdata", "libglib2.0-0t64", "linux-generic", "stellarhub-ci-test", "bsdutils",
                                    "kubectl"])   # (the last two: as Ubuntu 26.04 prints them)
        self.assertEqual(by["bsdutils"]["ref"], "bsdutils;1:2.41.3-3ubuntu2.4;amd64;ubuntu-resolute-updates-main")
        self.assertEqual(by["tzdata"]["pub"], "resolute-updates")
        self.assertEqual(by["openssl"]["cat"], "security")
        self.assertEqual(by["openssl"]["ref"], "openssl;3.5.3-1ubuntu2;amd64;resolute-security")
        self.assertEqual(by["openssl"]["id"], "packagekit:openssl.amd64")
        self.assertEqual((by["tzdata"]["cat"], by["tzdata"]["to"]), ("system", "2026c-1ubuntu1"))
        self.assertTrue(by["linux-generic"]["optional"])
        self.assertEqual(by["stellarhub-ci-test"]["ref"], "stellarhub-ci-test")   # a repo with a space: by name
        self.assertTrue(all(r["batch"] == "packagekit" for r in rows))
        self.assertEqual(P.parse_pkgcli_updates('{"info":"No updates"}\n'), [])

    def test_flatpak_updates(self):
        rows = P.parse_flatpak_updates(fixture("flatpak_remote_ls_updates.txt"), fixture("flatpak_list.txt"), "user")
        check_rows(self, rows)
        by = {r["ref"]: r for r in rows}
        ff = by["org.mozilla.firefox//stable"]
        self.assertEqual((ff["name"], ff["from"], ff["to"], ff["scope"], ff["id"]),
                         ("Firefox", "133.0", "133.0.3", "user", "flatpak:user:org.mozilla.firefox//stable"))
        self.assertAlmostEqual(ff["mb"], 90.7, places=1)
        self.assertEqual(by["org.freedesktop.Platform.GL.default//24.08"]["from"], "24.2.8")   # that branch's version
        self.assertEqual(by["org.gimp.GIMP//stable"]["to"], "stable")   # no version published: the branch
        self.assertTrue(ff["user"])

    def test_snap_refresh_list(self):
        rows = P.parse_snap_refresh(fixture("snap_refresh_list.txt"), fixture("snap_list.txt"))
        check_rows(self, rows)
        self.assertEqual([(r["ref"], r["from"], r["to"], r["pub"]) for r in rows],
                         [("firefox", "133.0-2", "133.0.3-1", "Snap · mozilla"),
                          ("core22", "20241001", "20241119", "Snap · canonical")])
        self.assertAlmostEqual(rows[0]["mb"], 255.6, places=1)
        self.assertEqual(P.parse_snap_refresh("All snaps up to date.\n"), [])

    def test_checkupdates_are_whole(self):
        rows = P.parse_checkupdates(fixture("checkupdates.txt"))
        check_rows(self, rows)
        self.assertEqual([r["ref"] for r in rows], ["linux", "mesa", "python-requests"])   # [ignored] left out
        self.assertTrue(all(r["whole"] and r["cat"] == "system" for r in rows))
        self.assertTrue(rows[0]["reboot"])
        self.assertEqual(rows[1]["from"], "1:24.3.1-1")

    def test_sizes(self):
        for text, mb in (("77MB", 73.4), ("1.2 GB", 1144.4), ("64kB", 0.1), ("922880KiB", 901.2), ("102400K", 100.0),
                         ("5 MiB", 5.0), ("", None), ("big", None)):
            self.assertEqual(P.size_mb(text), mb, text)


def no_tools(name):
    return None


class MissingTools(unittest.TestCase):
    """Nothing installed: empty lists with found=False, never an exception, and no program started."""

    def setUp(self):
        p = mock.patch.object(P, "which", side_effect=no_tools)
        p.start()
        self.addCleanup(p.stop)
        r = mock.patch.object(P.subprocess, "Popen", side_effect=AssertionError("nothing may run"))
        r.start()
        self.addCleanup(r.stop)

    def test_linux(self):
        o = lin.outdated(Job())
        self.assertEqual((o["items"], o["errors"]), ([], {}))
        self.assertFalse(any(m["found"] for m in o["managers"]))
        self.assertEqual({m["id"]: m["install"] for m in o["managers"]},
                         {"flatpak": "flatpak", "snap": "snapd", "packagekit": "packagekit"})
        s = lin.system_updates(Job())
        self.assertEqual((s["tool"], s["items"], s["error"], s["missing"]), (None, [], None, "packagekit"))
        self.assertFalse(lin.open_system_updates())

    def test_macos(self):
        o = mac.outdated(Job())
        self.assertEqual((o["items"], o["errors"]), ([], {}))
        self.assertEqual([m["id"] for m in o["managers"] if not m["found"]], ["brew", "mas"])
        s = mac.system_updates(Job())
        self.assertEqual((s["items"], s["error"]), ([], None))
        self.assertTrue(s["manual"])

    def test_upgrades_say_why(self):
        for mod, it in ((mac, {"mgr": "brew", "scope": "cask", "ref": "firefox"}), (mac, {"mgr": "mas", "ref": "497799835"}),
                        (lin, {"mgr": "packagekit", "ref": "tzdata"}), (lin, {"mgr": "flatpak", "scope": "user", "ref": "org.a.B"}),
                        (lin, {"mgr": "snap", "ref": "vlc"}), (lin, {"mgr": "pacman", "ref": "*", "confirmed": True})):
            st, msg, reboot = mod.upgrade(Job(), it)
            self.assertEqual(st, "fail", it)
            self.assertTrue(msg, it)
            self.assertFalse(reboot)


class Upgrades(unittest.TestCase):
    """What reaches the command line: exactly the tool and the checked id, no shell; anything else is refused before."""

    def setUp(self):
        p = mock.patch.object(P, "which", side_effect=lambda n: f"/usr/bin/{n}")
        p.start()
        self.addCleanup(p.stop)
        self.calls = []

        def stream(cmd, job=None, on_line=None, timeout=0, env=None):
            self.calls.append(cmd)
            return self.code, self.out
        s = mock.patch.object(P, "stream", side_effect=stream)
        s.start()
        self.addCleanup(s.stop)
        self.code, self.out = 0, ""

    def test_commands(self):
        cases = [
            (mac, {"mgr": "brew", "scope": "cask", "ref": "firefox"},
             ["/usr/bin/brew", "upgrade", "--cask", "--greedy-auto-updates", "firefox"]),
            (mac, {"mgr": "brew", "scope": "formula", "ref": "openssl@3"}, ["/usr/bin/brew", "upgrade", "--formula", "openssl@3"]),
            (mac, {"mgr": "mas", "ref": "497799835"}, ["/usr/bin/mas", "upgrade", "497799835"]),
            (lin, {"mgr": "packagekit", "refs": ["openssl;3.0.13-0ubuntu3.5;amd64;ubuntu-noble-security", "tzdata"]},
             ["/usr/bin/pkgcli", "--yes", "--no-color", "update", "openssl", "tzdata"]),
            (lin, {"mgr": "flatpak", "scope": "system", "ref": "org.gimp.GIMP//stable"},
             ["/usr/bin/flatpak", "update", "-y", "--noninteractive", "--system", "org.gimp.GIMP//stable"]),
            (lin, {"mgr": "snap", "refs": ["firefox", "core22"]}, ["/usr/bin/pkexec", "/usr/bin/snap", "refresh", "firefox", "core22"]),
            (lin, {"mgr": "pacman", "ref": "*", "confirmed": True}, ["/usr/bin/pkexec", "/usr/bin/pacman", "-Syu", "--noconfirm"]),
        ]
        for mod, it, cmd in cases:
            self.calls.clear()
            with mock.patch.object(P, "reboot_required", return_value=False):
                self.assertEqual(mod.upgrade(Job(), it)[0], "done", it)
            self.assertEqual(self.calls, [cmd])

    def test_pkcon_before_packagekit_1_3_4(self):
        with mock.patch.object(P, "which", side_effect=lambda n: None if n == "pkgcli" else f"/usr/bin/{n}"), \
                mock.patch.object(P, "reboot_required", return_value=False):
            self.assertEqual(lin.upgrade(Job(), {"mgr": "packagekit", "refs": ["openssl;3.0.13-0ubuntu3.5;amd64;x", "tzdata"]})[0],
                             "done")
        self.assertEqual(self.calls, [["/usr/bin/pkcon", "--plain", "--noninteractive", "update",
                                       "openssl;3.0.13-0ubuntu3.5;amd64;x", "tzdata"]])

    def test_bad_ids_never_reach_a_command(self):
        bad = [(mac, {"mgr": "brew", "scope": "cask", "ref": "--force"}), (mac, {"mgr": "brew", "scope": "tap", "ref": "x"}),
               (mac, {"mgr": "brew", "scope": "cask", "ref": "a b"}), (mac, {"mgr": "mas", "ref": "12; rm -rf /"}),
               (mac, {"mgr": "softwareupdate", "ref": "macOS Sequoia 15.2-24C101"}),
               (lin, {"mgr": "packagekit", "refs": ["-y"]}), (lin, {"mgr": "packagekit", "refs": ["a b"]}),
               (lin, {"mgr": "flatpak", "scope": "user", "ref": "--from=x"}), (lin, {"mgr": "flatpak", "scope": "root", "ref": "org.a.B"}),
               (lin, {"mgr": "snap", "ref": "Firefox"}), (lin, {"mgr": "snap", "refs": ["ok", "--classic"]}),
               (lin, {"mgr": "pacman", "ref": "*"}), (lin, {"mgr": "pacman", "ref": "*", "confirmed": "yes"}),
               (lin, {"mgr": "pacman", "ref": "linux", "confirmed": True}), (lin, {"mgr": "brew", "scope": "cask", "ref": "x"}),
               (mac, {"mgr": "snap", "ref": "vlc"})]
        for mod, it in bad:
            st, msg, _ = mod.upgrade(Job(), it)
            self.assertEqual(st, "fail", it)
            self.assertTrue(msg)
        self.assertEqual(self.calls, [])

    def test_failures(self):
        self.code, self.out = 126, "Error executing command as another user: Request dismissed"
        st, msg, _ = lin.upgrade(Job(), {"mgr": "snap", "ref": "vlc"})
        self.assertEqual(st, "fail")
        self.assertIn("permission", msg)
        self.code, self.out = 1, "==> Upgrading firefox\nsudo: a terminal is required to read the password"
        st, msg, _ = mac.upgrade(Job(), {"mgr": "brew", "scope": "cask", "ref": "firefox"})
        self.assertIn("brew upgrade --cask firefox", msg)
        self.code, self.out = 4, "Fatal error: Not authorized"
        st, msg, _ = lin.upgrade(Job(), {"mgr": "packagekit", "ref": "tzdata"})
        self.assertIn("permission", msg)
        self.code, self.out = 1, "error: something broke"
        self.assertEqual(lin.upgrade(Job(), {"mgr": "flatpak", "scope": "user", "ref": "org.a.B"})[1], "error: something broke")

    def test_pkcon_nothing_to_do_is_done_and_says_restart(self):
        self.code = 5
        with mock.patch.object(P, "reboot_required", return_value=True), \
                mock.patch.object(P, "which", side_effect=lambda n: None if n == "pkgcli" else f"/usr/bin/{n}"):
            self.assertEqual(lin.upgrade(Job(), {"mgr": "packagekit", "ref": "tzdata"}), ("done", None, True))

    def test_mas_as_root_through_macos_password_prompt(self):
        outs = iter([(1, "Error: This command requires root privileges"), (0, "")])
        with mock.patch.object(P, "stream", side_effect=lambda cmd, *a, **k: (self.calls.append(cmd), next(outs))[1]):
            self.assertEqual(mac.upgrade(Job(), {"mgr": "mas", "ref": "497799835"})[0], "done")
        self.assertEqual(self.calls[1][:2], ["/usr/bin/osascript", "-e"])
        self.assertIn("'/usr/bin/mas' 'upgrade' '497799835'", self.calls[1][2])
        self.assertTrue(self.calls[1][2].endswith("with administrator privileges"))

    def test_arch_reboot_after_a_kernel(self):
        self.out = "(1/2) upgrading linux...\n(2/2) upgrading mesa..."
        self.assertEqual(lin.upgrade(Job(), {"mgr": "pacman", "ref": "*", "confirmed": True}), ("done", None, True))


class Reading(unittest.TestCase):
    """The managers read with the outputs of the fixtures (run() mocked): what each system's outdated() and
    system_updates() return."""

    def run_map(self, table):
        def run(cmd, timeout=120, env=None):
            key = " ".join(os.path.basename(c) if i == 0 else c for i, c in enumerate(cmd))
            for k, v in table.items():
                if key.startswith(k):
                    return v
            return 0, "", ""
        return mock.patch.object(P, "run", side_effect=run)

    def test_macos(self):
        table = {"brew outdated": (0, fixture("brew_outdated.json"), ""),
                 "brew info --json=v2 --cask": (0, fixture("brew_info_casks.json"), ""),
                 "mas outdated": (0, fixture("mas_outdated.txt"), ""),
                 "softwareupdate -l": (0, fixture("softwareupdate.txt"), "")}
        with mock.patch.object(P, "which", side_effect=lambda n: f"/opt/homebrew/bin/{n}"), self.run_map(table):
            o = mac.outdated(Job())
            s = mac.system_updates(Job())
        check_rows(self, o["items"] + s["items"])
        self.assertEqual(len(o["items"]), 7)
        self.assertEqual(o["pins"], {"brew:formula:node": "23.3.0"})
        self.assertEqual(len(s["items"]), 4)

    def test_linux(self):
        table = {"flatpak remote-ls --updates --user": (0, fixture("flatpak_remote_ls_updates.txt"), ""),
                 "flatpak list --user": (0, fixture("flatpak_list.txt"), ""),
                 "snap refresh --list": (0, fixture("snap_refresh_list.txt"), ""),
                 "snap list": (0, fixture("snap_list.txt"), ""),
                 "pkcon --plain get-updates": (0, fixture("pkcon_get_updates.txt"), "")}
        tools = {"flatpak", "snap", "pkcon", "pkexec"}
        with mock.patch.object(P, "which", side_effect=lambda n: f"/usr/bin/{n}" if n in tools else None), self.run_map(table):
            o = lin.outdated(Job())
            s = lin.system_updates(Job())
        check_rows(self, o["items"] + s["items"])
        self.assertEqual(len(o["items"]), 5)
        self.assertEqual((s["tool"], len(s["items"]), s["whole"]), ("packagekit", 6, False))

    def test_linux_with_pkgcli(self):
        tools = {"pkgcli", "pkexec"}
        with mock.patch.object(P, "which", side_effect=lambda n: f"/usr/bin/{n}" if n in tools else None), \
                self.run_map({"pkgcli --json --no-color list-updates": (0, fixture("pkgcli_list_updates.jsonl"), "")}):
            s = lin.system_updates(Job())
            self.assertTrue([m for m in lin.managers() if m["id"] == "packagekit"][0]["found"])
        self.assertEqual((s["tool"], len(s["items"]), s["error"]), ("packagekit", 7, None))
        with mock.patch.object(P, "which", side_effect=lambda n: f"/usr/bin/{n}" if n in tools else None), \
                self.run_map({"pkgcli --json --no-color list-updates": (1, '{"error":"Cannot connect to PackageKit"}\n', "")}):
            self.assertEqual(lin.system_updates(Job())["error"], "Cannot connect to PackageKit")

    def test_arch(self):
        tools = {"pacman", "checkupdates", "pkexec"}
        with mock.patch.object(P, "which", side_effect=lambda n: f"/usr/bin/{n}" if n in tools else None), \
                self.run_map({"checkupdates": (0, fixture("checkupdates.txt"), "")}):
            s = lin.system_updates(Job())
            self.assertEqual([m["id"] for m in lin.managers() if m["scope"] == "system"], ["pacman"])
        self.assertEqual((s["tool"], len(s["items"]), s["whole"]), ("pacman", 3, True))
        with mock.patch.object(P, "which", side_effect=lambda n: "/usr/bin/pacman" if n == "pacman" else None):
            s = lin.system_updates(Job())
        self.assertEqual((s["tool"], s["missing"], s["items"]), (None, "pacman-contrib", []))
        with mock.patch.object(P, "which", side_effect=lambda n: f"/usr/bin/{n}" if n in tools else None), \
                self.run_map({"checkupdates": (2, "", "")}):
            self.assertEqual(lin.system_updates(Job())["items"], [])   # 2: nothing to update

    def test_a_failing_tool_is_an_error_not_up_to_date(self):
        with mock.patch.object(P, "which", side_effect=lambda n: f"/usr/bin/{n}" if n == "pkcon" else None), \
                self.run_map({"pkcon --plain get-updates": (1, "", "Fatal error: Cannot connect to the daemon")}):
            s = lin.system_updates(Job())
        self.assertEqual(s["error"], "Fatal error: Cannot connect to the daemon")
        with mock.patch.object(P, "which", side_effect=lambda n: f"/usr/bin/{n}" if n == "snap" else None), \
                self.run_map({"snap refresh --list": (1, "", "error: cannot refresh: no network")}):
            o = lin.outdated(Job())
        self.assertEqual(o["errors"], {"snap": "error: cannot refresh: no network"})


class Engine(unittest.TestCase):
    """engine/updater.py: on Windows its own winget code (NATIVE); with a non-native layer every job goes there."""

    def setUp(self):
        from stellarhub.engine import updater
        self.u = updater
        self.addCleanup(lambda: updater._pk.clear())

    def test_windows_layer_is_native(self):
        self.assertTrue(win.NATIVE)
        self.assertFalse(mac.NATIVE or lin.NATIVE)
        self.assertEqual(win.outdated()["items"], [])
        from stellarhub import platform
        with self.assertRaises(platform.NotAvailable):
            win.upgrade(Job(), {})

    def use(self, layer):
        self.u._pk.clear()
        self.u._pk.append(layer)

    def test_scan_apps_in_the_pages_shape(self):
        layer = mock.Mock(NATIVE=False)
        rows = P.parse_mas_outdated(fixture("mas_outdated.txt"))
        layer.outdated.return_value = {"items": rows, "pins": {}, "errors": {},
                                       "managers": [{"id": "mas", "name": "mas", "found": True, "scope": "apps"}]}
        self.use(layer)
        r = self.u.scan_apps(Job())
        self.assertEqual(r["items"], rows)
        self.assertTrue(r["tool"])
        self.assertFalse(r["none"])
        self.assertIsNone(r["failed"])
        for k in ("unknown", "storeOk", "runtimesOk", "devOk", "pins", "ts"):
            self.assertIn(k, r)
        layer.outdated.return_value = {"items": [], "pins": {}, "errors": {"mas": "offline"},
                                       "managers": [{"id": "mas", "name": "mas", "found": True, "scope": "apps"}]}
        self.assertIn("offline", self.u.scan_apps(Job())["failed"])   # every manager failed: never "up to date"
        layer.outdated.return_value = {"items": [], "pins": {}, "errors": {},
                                       "managers": [{"id": "mas", "name": "mas", "found": False, "scope": "apps"}]}
        self.assertTrue(self.u.scan_apps(Job())["none"])

    def test_scan_windows_is_the_system(self):
        layer = mock.Mock(NATIVE=False)
        layer.system_updates.return_value = {"tool": "softwareupdate", "items": P.parse_softwareupdate(fixture("softwareupdate.txt")),
                                             "error": None, "missing": None, "manual": True, "whole": False, "reboot": False}
        self.use(layer)
        r = self.u.scan_windows(Job())
        self.assertEqual(len(r["updates"]), 4)
        self.assertEqual((r["history"], r["pause"], r["defender"], r["manual"]), ([], None, None, True))
        layer.system_updates.return_value = dict(layer.system_updates.return_value, error="no network")
        with self.assertRaises(self.u.ToolError):
            self.u.scan_windows(Job())

    def test_install_hands_pkg_rows_to_the_layer(self):
        layer = mock.Mock(NATIVE=False)
        layer.upgrade.return_value = ("done", None, True)
        self.use(layer)
        with mock.patch.object(self.u.powerctl, "restart_needed") as rn, mock.patch.object(self.u.powerctl, "guard") as g:
            j = Job()
            j.data = {}
            r = self.u.install(j, [{"kind": "pkg", "mgr": "snap", "ref": "vlc", "name": "vlc"}])
        self.assertEqual(r["items"][0]["st"], "done")
        self.assertTrue(r["reboot"])
        self.assertEqual(layer.upgrade.call_args[0][1]["ref"], "vlc")
        rn.assert_not_called()   # powerctl's restart prompt is Windows'
        g.assert_not_called()

    def test_open_system_updates(self):
        layer = mock.Mock(NATIVE=False)
        layer.open_system_updates.return_value = True
        self.use(layer)
        self.assertTrue(self.u.open_system_updates())
        self.assertIn("open_system_updates", self.u.EXPORTS)
        self.u._pk.clear()
        self.u._pk.append(None)   # Windows: nothing to open
        self.assertFalse(self.u.open_system_updates())


if __name__ == "__main__":
    unittest.main()
