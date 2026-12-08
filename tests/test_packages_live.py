"""4.0.0 phase 2.1, with the real tools: the Program Updater's package managers on the CI runners (macos-latest with
Homebrew; ubuntu-latest with PackageKit, Flatpak and snap). Skipped unless STELLARHUB_PKG_LIVE=1, which only
.github/workflows/tests.yml sets, in its own steps: these ask the network and, with STELLARHUB_PKG_TEST, really update
a test package that the workflow installed in an older version inside the runner (never on anyone's computer).

- outdated(): rows in the page's shape in < 30 s (plan.md, phase 2.1), and the engine's scan_apps around them.
- system_updates(): the system's own list (Software Update / PackageKit), never an exception.
- STELLARHUB_PKG_TEST={"where": "apps" | "system", "name": ..., "to": ...}: that row is listed with that version, the
  engine's install() updates it with the real tool, and the next check no longer lists it."""
import json
import os
import time
import unittest

from stellarhub import platform

LIVE = os.environ.get("STELLARHUB_PKG_LIVE") == "1"
ROW_KEYS = {"id", "kind", "name", "pub", "from", "to", "source", "cat", "mb", "admin", "reboot", "notes", "optional",
            "pinned", "user"}


class Job:
    cancelled = False

    def __init__(self):
        self.data, self.lines = {}, []

    def log(self, line):
        self.lines.append(line)
        print("   |", line[:160], flush=True)

    def progress(self, *a, **k):
        pass

    def check(self):
        pass


def show(title, rows):
    print(f"\n{title}: {len(rows)}", flush=True)
    for r in rows[:25]:
        print(f"  {r['id']}  {r['name']!r}  {r['from']!r} -> {r['to']!r}  cat={r['cat']} mb={r['mb']}", flush=True)


@unittest.skipUnless(LIVE and platform.POSIX, "the real package managers: CI only (STELLARHUB_PKG_LIVE=1)")
class Live(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pk = platform.get("packages")
        # tests/__init__.py points HOME (macOS) and the XDG folders inside the run's temporary folder, so that no test
        # touches the user's own files; the real package managers need the real ones (Homebrew keeps there, among
        # other things, which third-party taps the person trusted, and refuses the others' formulae).
        cls._env = dict(os.environ)
        if os.environ.get("STELLARHUB_TEST_REAL_HOME"):
            os.environ["HOME"] = os.environ["STELLARHUB_TEST_REAL_HOME"]
            for v in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME"):
                os.environ.pop(v, None)

    @classmethod
    def tearDownClass(cls):
        os.environ.clear()
        os.environ.update(cls._env)

    def check_rows(self, rows):
        for r in rows:
            self.assertTrue(ROW_KEYS <= set(r), (ROW_KEYS - set(r), r))
            self.assertEqual(r["kind"], "pkg")
            self.assertIn(r["cat"], ("apps", "system", "security"))
            json.dumps(r)   # the page gets it as JSON

    def test_1_outdated_in_the_pages_shape_in_30_s(self):
        print("\nmanagers:", json.dumps(self.pk.managers()), flush=True)
        if platform.OS == "macos":
            from stellarhub.platform.posix import packages as P
            print("Homebrew's lists are", P._brew_lists_age(), "s old", flush=True)
        t0 = time.monotonic()
        o = self.pk.outdated(Job())
        took = time.monotonic() - t0
        show(f"outdated() in {took:.1f} s", o["items"])
        print("errors:", o["errors"], flush=True)
        self.check_rows(o["items"])
        self.assertLess(took, 30)
        if platform.OS == "macos":
            self.assertTrue(any(m["id"] == "brew" and m["found"] for m in o["managers"]), "the runner has Homebrew")
            self.assertNotIn("brew", o["errors"])
        from stellarhub.engine import updater
        r = updater.scan_apps(Job())
        self.assertTrue(r["tool"])
        self.assertIsNone(r["failed"])
        for k in ("items", "unknown", "storeOk", "runtimesOk", "devOk", "pins", "managers", "ts"):
            self.assertIn(k, r)

    def test_2_system_updates(self):
        t0 = time.monotonic()
        s = self.pk.system_updates(Job())
        took = time.monotonic() - t0
        show(f"system_updates() ({s['tool']}) in {took:.1f} s", s["items"])
        print("error:", s["error"], "missing:", s["missing"], flush=True)
        self.check_rows(s["items"])
        self.assertLess(took, 300)
        if platform.OS == "linux" and os.environ.get("STELLARHUB_PKG_PACKAGEKIT") == "1":
            self.assertEqual(s["tool"], "packagekit")
            self.assertIsNone(s["error"])

    def diagnose(self):
        """What the tool itself says, with the layer's environment and with the runner's (a failure's evidence)."""
        import subprocess
        from stellarhub.platform.posix import packages as P
        cmd = {"macos": ["brew", "outdated", "--json=v2", "--greedy-auto-updates"],
               "linux": ["pkgcli", "--json", "list-updates"] if P.which("pkgcli") else ["pkcon", "--plain", "get-updates"]
               }[platform.OS]
        exe = P.which(cmd[0])
        if not exe:
            print("diagnose:", cmd[0], "not found", flush=True)
            return
        if platform.OS == "macos":
            print("diagnose: Homebrew's lists are", P._brew_lists_age(), "s old", flush=True)
        code, out, err = P.run([exe, *cmd[1:]], timeout=180)
        print(f"diagnose, layer env: exit {code}\n{out[-3000:]}\nstderr: {err[-2000:]}", flush=True)
        r = subprocess.run([exe, *cmd[1:]], capture_output=True, text=True, timeout=180, stdin=subprocess.DEVNULL)
        print(f"diagnose, runner env: exit {r.returncode}\n{r.stdout[-3000:]}\nstderr: {r.stderr[-2000:]}", flush=True)
        if platform.OS == "macos":
            for extra in (["tap"], ["info", "--json=v2", "stellarhub/ci/shci-test"], ["outdated", "--verbose", "--formula"],
                          ["config"]):
                code, out, err = P.run([exe, *extra], timeout=120)
                print(f"diagnose, brew {' '.join(extra)}: exit {code}\n{out[-2500:]}\nstderr: {err[-1500:]}", flush=True)

    def test_3_update_the_test_package(self):
        spec = os.environ.get("STELLARHUB_PKG_TEST")
        if not spec:
            self.skipTest("no test package (STELLARHUB_PKG_TEST)")
        spec = json.loads(spec)
        read = (lambda: self.pk.outdated(Job())["items"]) if spec["where"] == "apps" else \
            (lambda: self.pk.system_updates(Job())["items"])
        rows = [r for r in read() if spec["name"] in (r["name"], r["ref"], r["ref"].split("/")[-1])]
        show("the test package", rows)
        if not rows:
            self.diagnose()
        self.assertEqual(len(rows), 1, "the older version installed by the workflow is listed")
        row = rows[0]
        self.assertEqual(row["to"], spec["to"])
        from stellarhub.engine import updater
        job = Job()
        t0 = time.monotonic()
        res = updater.install(job, [row])
        print(f"install() in {time.monotonic() - t0:.1f} s:", json.dumps(res), flush=True)
        self.assertEqual(res["items"][0]["st"], "done", res)
        left = [r for r in read() if r["id"] == row["id"]]
        self.assertEqual(left, [], "the next check no longer lists it")


if __name__ == "__main__":
    unittest.main()
