"""StellarHub's own updates on each system (4.0.0, phase 3; engine/selfupdate.py + platform/<os>/selfupdate.py).

Portable: it runs on Windows, macOS and Linux alike, with the system's part of the update simulated where needed.
- Each kind of copy takes only its own release file (Windows: Setup / Portable; macOS: the .zip, never the .dmg;
  Linux: the AppImage or the .deb) and nothing when the release has only other systems' files.
- The macOS / Linux updater (run against a local web server playing GitHub) refuses a file whose signature was made
  for another file name, another version or other bytes, and never hands such a file to the platform.
- --finish-update of the .deb checks the package's signature once more right before it is installed.
- The AppImage is replaced through a verified copy beside it; the commands that reopen StellarHub."""
import functools
import hashlib
import http.server
import json
import os
import shutil
import sys
import tempfile
import threading
import types
import unittest
from unittest import mock

os.environ["STELLARHUB_NO_DIALOGS"] = "1"
os.environ["STELLARHUB_NO_SPLASH"] = "1"

from stellarhub import VERSION, ed25519  # noqa: E402
from stellarhub import platform as P  # noqa: E402
from stellarhub.engine import selfupdate as su  # noqa: E402
from stellarhub.platform.linux import selfupdate as lx  # noqa: E402
from stellarhub.platform.macos import selfupdate as mac  # noqa: E402
from stellarhub.platform.windows import selfupdate as win  # noqa: E402

SEED = bytes(range(32))  # a throwaway key for these tests; the real one never leaves the owner's PC
PUB = ed25519.public_key(SEED).hex()
NEW = "99.0.0"
FILES = {"setup": f"StellarHub-Setup-{NEW}.exe", "portable": f"StellarHub-Portable-{NEW}.zip",
         "macos": f"StellarHub-{NEW}-macos-arm64.zip", "dmg": f"StellarHub-{NEW}-macos-arm64.dmg",
         "appimage": f"StellarHub-{NEW}-x86_64.AppImage", "deb": f"stellarhub_{NEW}_amd64.deb"}


def sig_of(name, ver, data, seed=SEED):
    return ed25519.sign(seed, su.manifest(name, ver, hashlib.sha256(data).hexdigest()))


def release(base, names, ver=NEW):
    assets = []
    for n in names:
        assets += [{"name": n, "size": 10, "browser_download_url": f"{base}/{n}"},
                   {"name": n + ".sig", "size": 64, "browser_download_url": f"{base}/{n}.sig"}]
    return {"tag_name": "v" + ver, "draft": False, "prerelease": False, "body": "notes", "html_url": base,
            "published_at": "2026-12-08T00:00:00Z", "assets": assets}


def fake_plat(kind, mode=None, **kw):
    """A macOS / Linux selfupdate module whose system steps only record what they were asked."""
    calls = []
    m = types.SimpleNamespace(
        NATIVE=False, asset_kind=lambda portable=False: kind, mode=lambda: mode or kind_mode(kind),
        update_dir=lambda: kw["update_dir"], updater_cmd=lambda: ["prog", "--self-update"],
        install=lambda path, ver: calls.append(("install", path, ver)) or {"new": "x"},
        reopen_cmd=lambda st, pid: ["reopen", st.get("file") or "", str(pid)],
        apply=lambda dst, st: calls.append(("apply", dst)) or "new-program",
        program=lambda dst: "old-program", spawn=lambda argv: calls.append(("spawn", list(argv))) or True,
        wait_pid=lambda pid, seconds: True, lock=lambda folder, wait, cancelled: True)
    m.calls = calls
    return m


def kind_mode(kind):
    return {"macos": "app", "appimage": "appimage", "deb": "deb"}[kind]


class EachSystemTakesOnlyItsOwnFile(unittest.TestCase):
    BASE = "https://github.com/x/y/releases/download/v" + NEW

    def picked(self, plat, names, portable=None):
        with mock.patch.object(su, "_plat", return_value=plat):
            info = su.pick(release(self.BASE, names), portable)
        return info and info["setup"]["name"]

    def test_every_kind_finds_its_file_among_all_six(self):
        everything = list(FILES.values())
        self.assertEqual(self.picked(win, everything, portable=False), FILES["setup"])
        self.assertEqual(self.picked(win, everything, portable=True), FILES["portable"])
        for kind in ("macos", "appimage", "deb"):
            self.assertEqual(self.picked(fake_plat(kind, update_dir=""), everything), FILES[kind], kind)

    def test_the_real_platform_modules_say_their_kind(self):
        self.assertEqual(win.asset_kind(False), "setup")
        self.assertEqual(win.asset_kind(True), "portable")
        self.assertTrue(win.NATIVE)
        self.assertEqual(mac.asset_kind(), "macos")
        self.assertFalse(mac.NATIVE or lx.NATIVE)
        with mock.patch.object(lx, "deb", return_value=False):
            self.assertEqual(lx.asset_kind(), "appimage")
        with mock.patch.object(lx, "deb", return_value=True):
            self.assertEqual(lx.asset_kind(), "deb")
        if P.OS == "windows":  # nothing changes on Windows
            self.assertIs(su.asset_re(False), su.ASSET_RE)
            self.assertIs(su.asset_re(True), su.PORTABLE_RE)

    def test_another_systems_file_is_never_taken(self):
        for kind, own in (("macos", ("macos",)), ("appimage", ("appimage",)), ("deb", ("deb",))):
            others = [n for k, n in FILES.items() if k not in own]
            self.assertIsNone(self.picked(fake_plat(kind, update_dir=""), others), kind)
        posix_only = [FILES[k] for k in ("macos", "dmg", "appimage", "deb")]
        self.assertIsNone(self.picked(win, posix_only, portable=False))
        self.assertIsNone(self.picked(win, posix_only, portable=True))
        # the .dmg is for a first install from a browser: a Mac copy updates from the .zip only
        self.assertIsNone(self.picked(fake_plat("macos", update_dir=""), [FILES["dmg"]]))

    def test_a_file_for_another_version_than_the_tag_is_not_taken(self):
        rel = release(self.BASE, [FILES["appimage"].replace(NEW, "98.0.0")])
        with mock.patch.object(su, "_plat", return_value=fake_plat("appimage", update_dir="")):
            self.assertIsNone(su.pick(rel))

    def test_every_release_file_name_is_known(self):
        for k, n in FILES.items():
            self.assertTrue(any(rx.match(n) for rx in su.RELEASE_FILES), k)
        self.assertEqual(set(su.ASSETS), {"setup", "portable", "macos", "appimage", "deb"})


class Serve:
    def __init__(self, files):
        self.dir = tempfile.mkdtemp()
        for n, data in files.items():
            with open(os.path.join(self.dir, n), "wb") as fh:
                fh.write(data)

        class Q(http.server.SimpleHTTPRequestHandler):
            def log_message(self, *a):
                pass
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Q, directory=self.dir))
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()
        shutil.rmtree(self.dir, ignore_errors=True)


def _get_slow(real, url, limit, timeout=15):
    return real(url, limit, timeout=max(timeout, 120))


class PosixUpdater(unittest.TestCase):
    """_run_updater_posix against a local server; the platform's steps are recorded, not run."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.upd = os.path.join(self.tmp, "update")
        self.payload = b"the new AppImage"
        saved, su._LOCK = su._LOCK, None
        self.addCleanup(setattr, su, "_LOCK", saved)

    def serve(self, kind="appimage", sig_name=None, sig_ver=NEW, payload=None, names=None, mode=None):
        name = FILES[kind]
        files = {name: self.payload if payload is None else payload,
                 name + ".sig": sig_of(sig_name or name, sig_ver, self.payload)}
        s = Serve(files)
        self.addCleanup(s.close)
        with open(os.path.join(s.dir, "latest.json"), "w", encoding="utf-8") as fh:
            json.dump(release(s.base, names or [name]), fh)
        self.plat = fake_plat(kind, mode=mode, update_dir=self.upd)
        flags = {k: os.path.join(self.tmp, k) for k in ("cancel", "prefetch", "now")}
        for p in (mock.patch.dict(os.environ, {"STELLARHUB_UPDATE_URL": s.base + "/latest.json",
                                               "STELLARHUB_UPDATE_DIR": ""}),
                  mock.patch.object(su, "_plat", return_value=self.plat), mock.patch.object(su, "TRUSTED_KEYS", [PUB]),
                  mock.patch.object(su, "_cancel_flag", lambda: flags["cancel"]),
                  mock.patch.object(su, "_prefetch_flag", lambda: flags["prefetch"]),
                  mock.patch.object(su, "_now_flag", lambda: flags["now"]),
                  mock.patch.object(su, "_get", functools.partial(_get_slow, su._get))):
            p.start()
            self.addCleanup(p.stop)
        return name

    def test_a_signed_file_is_downloaded_verified_and_handed_to_the_platform(self):
        name = self.serve()
        self.assertEqual(su.update_dir(), self.upd)  # (the program's folder is read-only on macOS and Linux)
        self.assertEqual(su.run_updater(), 0)
        st = su.state()
        self.assertEqual((st["st"], st["ver"]), ("ready", NEW), st)
        path = os.path.join(self.upd, name)
        self.assertEqual(self.plat.calls, [("install", path, NEW)])
        self.assertEqual(st["file"], path)
        self.assertEqual(bytes.fromhex(st["sig"]), sig_of(name, NEW, self.payload))
        with open(path, "rb") as fh:
            self.assertEqual(fh.read(), self.payload)

    def test_a_signature_made_for_another_file_name_is_refused(self):
        for other in ("deb", "macos", "setup"):
            with self.subTest(other=other):
                self.setUp()
                self.serve(sig_name=FILES[other])
                self.assertEqual(su.run_updater(), 4)
                self.assertEqual((su.state()["st"], su.state()["why"]), ("failed", "signature"))
                self.assertEqual(self.plat.calls, [])  # never handed to the platform
                self.assertEqual([f for f in os.listdir(self.upd) if not f.endswith((".json", ".lock"))], [])

    def test_another_version_or_other_bytes_are_refused(self):
        self.serve(sig_ver="98.0.0")
        self.assertEqual(su.run_updater(), 4)
        self.assertEqual(self.plat.calls, [])
        self.setUp()
        self.serve(payload=b"tampered bytes!!")
        self.assertEqual(su.run_updater(), 4)
        self.assertEqual(self.plat.calls, [])

    def test_a_release_with_only_other_systems_files_is_up_to_date(self):
        self.serve(kind="appimage", names=[FILES["macos"], FILES["deb"], FILES["setup"]])
        self.assertEqual(su.run_updater(), 0)
        self.assertEqual(su.state()["st"], "uptodate")
        self.assertEqual(self.plat.calls, [])

    def test_a_copy_that_cannot_update_itself_does_nothing(self):
        self.serve(mode="page")
        self.assertEqual(su.run_updater(), 3)
        self.assertEqual((su.state()["st"], su.state()["why"]), ("failed", "page"))
        self.assertEqual(su.start()["ok"], False)
        self.assertEqual(self.plat.calls, [])

    def test_check_and_start(self):
        self.serve()
        r = su.check()
        self.assertTrue(r["ok"] and r["newer"], r)
        self.assertEqual((r["latest"], r["mode"]), (NEW, "appimage"))
        r = su.start()
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.plat.calls, [("spawn", ["prog", "--self-update"])])
        # never a background download on macOS / Linux: the dialog asks first
        self.assertFalse(su.prefetch()["ok"])


class FinishDeb(unittest.TestCase):
    """--finish-update of the .deb: once the app is gone, the package's signature is checked again, then installed."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.upd = os.path.join(self.tmp, "update")
        os.makedirs(self.upd)
        self.name = FILES["deb"]
        self.deb = os.path.join(self.upd, self.name)
        self.data = b"a debian package"
        with open(self.deb, "wb") as fh:
            fh.write(self.data)
        self.plat = fake_plat("deb", update_dir=self.upd)
        for p in (mock.patch.dict(os.environ, {"STELLARHUB_UPDATE_DIR": ""}),
                  mock.patch.object(su, "_plat", return_value=self.plat), mock.patch.object(su, "TRUSTED_KEYS", [PUB])):
            p.start()
            self.addCleanup(p.stop)

    def ready(self, ver=NEW, sig=None):
        su._write_state(st="ready", ver=ver, file=self.deb, sig=(sig or sig_of(self.name, ver, self.data)).hex())

    def test_verified_package_is_installed_and_the_new_version_opened(self):
        self.ready()
        self.assertEqual(su.finish_update(self.deb, "123"), 0)
        self.assertEqual(self.plat.calls, [("apply", self.deb), ("spawn", ["new-program"])])
        self.assertEqual(su.state()["st"], "done")
        self.assertFalse(os.path.exists(self.deb))

    def test_a_package_changed_after_the_download_is_not_installed(self):
        self.ready()
        with open(self.deb, "ab") as fh:
            fh.write(b"!")
        self.assertEqual(su.finish_update(self.deb, "123"), 5)
        self.assertEqual(self.plat.calls, [("spawn", ["old-program"])])
        self.assertEqual((su.state()["st"], su.state()["why"]), ("failed", "signature"))

    def test_signature_of_another_name_or_an_older_version_is_not_installed(self):
        self.ready(sig=sig_of(FILES["appimage"], NEW, self.data))
        self.assertEqual(su.finish_update(self.deb, "1"), 5)
        self.ready(ver=VERSION, sig=sig_of(self.name, VERSION, self.data))  # not newer than this copy
        self.assertEqual(su.finish_update(self.deb, "1"), 5)
        self.assertNotIn(("apply", self.deb), self.plat.calls)

    def test_a_package_outside_the_update_folder_is_not_installed(self):
        other = os.path.join(self.tmp, self.name)
        shutil.copyfile(self.deb, other)
        self.ready()
        self.assertEqual(su.finish_update(other, "1"), 5)
        self.assertNotIn(("apply", other), self.plat.calls)

    def test_nothing_ready_nothing_applied(self):
        su._write_state(st="download", ver=NEW)
        self.assertEqual(su.finish_update(self.deb, "1"), 5)
        self.assertEqual(self.plat.calls, [("spawn", ["old-program"])])

    def test_finish_starts_what_the_platform_says_before_the_app_closes(self):
        self.ready()
        with mock.patch.object(su, "_data_dir", return_value=self.tmp):
            self.assertTrue(su.finish(NEW, "home"))
            with open(os.path.join(self.tmp, "update-pending.json"), encoding="utf-8") as fh:
                self.assertEqual(json.load(fh)["to"], NEW)
        self.assertEqual(self.plat.calls, [("spawn", ["reopen", self.deb, str(os.getpid())])])


class LinuxModule(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_the_appimage_is_replaced_through_a_verified_copy(self):
        target = os.path.join(self.tmp, "StellarHub.AppImage")
        dl = os.path.join(self.tmp, "dl")
        os.makedirs(dl)
        with open(target, "wb") as fh:
            fh.write(b"old")
        path = os.path.join(dl, FILES["appimage"])
        with open(path, "wb") as fh:
            fh.write(b"new version")
        with mock.patch.object(lx, "deb", return_value=False), mock.patch.object(lx, "appimage", return_value=target):
            self.assertEqual(lx.install(path, NEW), {"appimage": target})
            self.assertEqual(lx.reopen_cmd({}, 42), [target, "--wait-pid", "42"])
            self.assertEqual(lx.updater_cmd(), [target, "--self-update"])
        with open(target, "rb") as fh:
            self.assertEqual(fh.read(), b"new version")
        self.assertFalse(os.path.exists(path))
        self.assertEqual(sorted(os.listdir(self.tmp)), ["StellarHub.AppImage", "dl"])  # no copy left beside it
        if os.name == "posix":
            self.assertTrue(os.access(target, os.X_OK))

    def test_the_deb_waits_for_the_app_to_close(self):
        with mock.patch.object(lx, "deb", return_value=True):
            self.assertEqual(lx.install("/x/" + FILES["deb"], NEW), {})
            self.assertEqual(lx.reopen_cmd({"file": "/c/" + FILES["deb"]}, 7),
                             [sys.executable, "--finish-update", "/c/" + FILES["deb"], "7"])
            self.assertEqual(lx.reopen_cmd({}, 7), [])

    def test_modes(self):
        with mock.patch.object(lx, "FROZEN", False):
            self.assertEqual(lx.mode(), "source")
        with mock.patch.object(lx, "FROZEN", True), mock.patch.object(lx, "appimage", return_value=None), \
                mock.patch.object(lx, "deb", return_value=False):
            self.assertEqual(lx.mode(), "page")
        target = os.path.join(self.tmp, "S.AppImage")
        open(target, "wb").close()
        with mock.patch.object(lx, "FROZEN", True), mock.patch.object(lx, "appimage", return_value=target):
            self.assertEqual(lx.mode(), "appimage")
            if os.name == "posix" and os.geteuid() != 0:
                os.chmod(self.tmp, 0o555)
                try:
                    self.assertEqual(lx.mode(), "page")  # a folder this user can't write: the page instead
                finally:
                    os.chmod(self.tmp, 0o755)

    def test_a_stray_appimage_variable_is_not_an_appimage(self):
        f = os.path.join(self.tmp, "x.AppImage")
        open(f, "wb").close()
        with mock.patch.object(lx, "FROZEN", True), \
                mock.patch.dict(os.environ, {"APPIMAGE": f, "APPDIR": os.path.join(self.tmp, "mnt")}):
            self.assertIsNone(lx.appimage())  # this program does not run from that mount
            with mock.patch.object(lx.sys, "executable", os.path.join(self.tmp, "mnt", "usr", "StellarHub")):
                self.assertEqual(lx.appimage(), os.path.realpath(f))

    def test_the_environment_of_a_started_copy_is_its_own(self):
        from stellarhub.platform.posix import selfupdate as px
        env = {"PATH": "/usr/bin", "LD_LIBRARY_PATH": "/tmp/.mount_x/usr/lib", "LD_LIBRARY_PATH_ORIG": "/opt/lib",
               "_PYI_APPLICATION_HOME_DIR": "/tmp/.mount_x", "APPDIR": "/tmp/.mount_x", "APPIMAGE": "/a",
               "QTWEBENGINEPROCESS_PATH": "/tmp/.mount_x/QtWebEngineProcess", "STELLARHUB_UPDATE_URL": "u"}
        out = px.clean_env(env)
        self.assertEqual(out["LD_LIBRARY_PATH"], "/opt/lib")
        for k in ("LD_LIBRARY_PATH_ORIG", "_PYI_APPLICATION_HOME_DIR", "APPDIR", "APPIMAGE", "QTWEBENGINEPROCESS_PATH"):
            self.assertNotIn(k, out)
        self.assertEqual((out["PATH"], out["STELLARHUB_UPDATE_URL"], out["PYINSTALLER_RESET_ENVIRONMENT"]),
                         ("/usr/bin", "u", "1"))


class MacModule(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def app(self, folder):
        exe = os.path.join(folder, "StellarHub.app", "Contents", "MacOS", "StellarHub")
        os.makedirs(os.path.dirname(exe))
        open(exe, "wb").close()
        return os.path.join(folder, "StellarHub.app"), exe

    def test_bundle_and_reopen_only_from_the_update_folder_beside_it(self):
        old, old_exe = self.app(self.tmp)
        self.assertEqual(mac.bundle(old_exe), old)
        self.assertIsNone(mac.bundle(os.path.join(self.tmp, "StellarHub")))
        new, new_exe = self.app(os.path.join(self.tmp, mac.STAGE))
        with mock.patch.object(mac, "bundle", return_value=old):
            self.assertEqual(mac.reopen_cmd({"new": new}, 9), [new_exe, "--finish-update", old, "9"])
            elsewhere, _ = self.app(os.path.join(self.tmp, "elsewhere"))
            self.assertEqual(mac.reopen_cmd({"new": elsewhere}, 9), [])
            self.assertEqual(mac.reopen_cmd({}, 9), [])

    def test_the_new_bundle_takes_the_old_ones_place(self):
        old, old_exe = self.app(self.tmp)
        with open(old_exe, "wb") as fh:
            fh.write(b"old")
        new, new_exe = self.app(os.path.join(self.tmp, mac.STAGE))
        with open(new_exe, "wb") as fh:
            fh.write(b"new")
        with mock.patch.object(mac, "bundle", return_value=new), mock.patch.object(mac, "_codesign_ok", return_value=True):
            self.assertEqual(mac.apply(old, {}), old_exe)
        with open(old_exe, "rb") as fh:
            self.assertEqual(fh.read(), b"new")
        self.assertEqual(sorted(os.listdir(self.tmp)), ["StellarHub.app"])  # no .old, no update folder left

    def test_a_copy_outside_the_update_folder_or_unsigned_does_not_replace_anything(self):
        old, _ = self.app(self.tmp)
        new, _ = self.app(os.path.join(self.tmp, "elsewhere"))
        with mock.patch.object(mac, "bundle", return_value=new), mock.patch.object(mac, "_codesign_ok", return_value=True):
            with self.assertRaises(Exception):
                mac.apply(old, {})
        staged, _ = self.app(os.path.join(self.tmp, mac.STAGE))
        with mock.patch.object(mac, "bundle", return_value=staged), mock.patch.object(mac, "_codesign_ok", return_value=False):
            with self.assertRaises(Exception) as e:
                mac.apply(old, {})
            self.assertEqual(e.exception.why, "signature")
        self.assertTrue(os.path.isdir(old))

    def test_modes(self):
        with mock.patch.object(mac, "FROZEN", False):
            self.assertEqual(mac.mode(), "source")
        old, _ = self.app(self.tmp)
        with mock.patch.object(mac, "FROZEN", True), mock.patch.object(mac, "bundle", return_value=old):
            self.assertEqual(mac.mode(), "app")
        with mock.patch.object(mac, "FROZEN", True), \
                mock.patch.object(mac, "bundle", return_value="/private/var/folders/x/AppTranslocation/y/StellarHub.app"):
            self.assertEqual(mac.mode(), "page")


if __name__ == "__main__":
    unittest.main()
