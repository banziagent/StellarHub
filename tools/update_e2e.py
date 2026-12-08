"""End-to-end test of StellarHub's own update on macOS and Linux, with BUILT programs (4.0.0, phase 3; CI only).

An older version (X-1), built from this source with a TEST public key added to TRUSTED_KEYS, updates itself to the
real build of version X, which a local web server offers as the latest release (STELLARHUB_UPDATE_URL, like the
Windows tests); the release files are signed in the runner with that test key, never with the real one.

    python tools/update_e2e.py keygen SEED_FILE                 a throwaway key: SEED_FILE (outside the repository),
                                                                 the public key printed
    python tools/update_e2e.py make-old --pubkey HEX             THIS CHECKOUT becomes version X-1 trusting HEX too
                                                                 (only on GitHub Actions; never committed)
    python tools/update_e2e.py run --kind appimage|macos --old PROGRAM --new FILE --seed SEED_FILE

`run` checks, in a temp folder:
  1. a release with only other systems' files (signed): the old program's updater (--self-update) says "uptodate"
     and changes nothing;
  2. this system's file with a signature made for another file name: the updater refuses it ("signature") and changes
     nothing;
  3. the real update, as the interface does it: the old program starts with its window (STELLARHUB_SMOKE), and a
     script in its page calls selfupdate.check, start, state until "ready", and finish; the old app closes, the new
     version opens by itself (the AppImage replaced in place; the .app swapped by --finish-update) and reports its own
     start (version X, the page ready, no page errors, nothing newer to take); the AppImage file / the bundle now is X.
Exit code 0 when everything passed."""
import argparse
import hashlib
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import functools

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from stellarhub import ed25519  # noqa: E402
from stellarhub.engine import selfupdate as su  # noqa: E402

PAGE_JS = r"""
(async () => {
  const api = window.pywebview.api, out = { inApp: !!(window.SH && SH.inApp), steps: [] };
  const call = async (f, ...a) => {
    let r; try { r = await api.engine('selfupdate', f, a); } catch (e) { r = { ok: false, error: String(e) }; }
    out.steps.push([f, !!(r && r.ok), r && (r.ok ? r.data : r.error)]);
    return r && r.ok ? r.data : null;
  };
  out.check = await call('check');
  if (out.check && out.check.newer) {
    const s0 = await call('start');
    if (s0 && s0.ok) {
      const end = Date.now() + 300000; let s = null;
      while (Date.now() < end) {
        await new Promise(res => setTimeout(res, 500));
        try { s = (await api.engine('selfupdate', 'state', [])).data; } catch (e) { s = null; }
        if (s && s.ts >= s0.at - 1 && ['ready', 'failed', 'uptodate', 'cancelled'].includes(s.st)) break;
      }
      out.final = s;
      if (s && s.st === 'ready') out.finish = await call('finish', s.ver, 'home');
    }
  }
  api.smoke_report(out);
})();
"""


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def lower(ver):
    p = [int(x) for x in ver.split(".")] + [0, 0]
    major, minor, patch = p[:3]
    if patch:
        return f"{major}.{minor}.{patch - 1}"
    if minor:
        return f"{major}.{minor - 1}.99"
    return f"{major - 1}.99.99"


# ---------------------------------------------------------------- keygen, make-old
def cmd_keygen(a):
    path = os.path.abspath(a.seed_file)
    if os.path.commonpath([path, ROOT]) == ROOT:
        raise SystemExit("The test key must not be written inside the repository.")
    seed = os.urandom(32)
    with open(path, "w", encoding="ascii") as fh:
        fh.write(seed.hex())
    print(ed25519.public_key(seed).hex())


def cmd_make_old(a):
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise SystemExit("make-old changes this checkout (version, trusted keys): it runs only on GitHub Actions.")
    if not re.fullmatch(r"[0-9a-f]{64}", a.pubkey):
        raise SystemExit("--pubkey: 64 hex digits")
    init = os.path.join(ROOT, "stellarhub", "__init__.py")
    src = open(init, encoding="utf-8").read()
    ver = re.search(r'VERSION = "(.+)"', src).group(1)
    old = lower(ver)
    with open(init, "w", encoding="utf-8") as fh:
        fh.write(src.replace(f'VERSION = "{ver}"', f'VERSION = "{old}"', 1))
    eng = os.path.join(ROOT, "stellarhub", "engine", "selfupdate.py")
    src = open(eng, encoding="utf-8").read()
    new = src.replace("TRUSTED_KEYS = [", f'TRUSTED_KEYS = [\n    "{a.pubkey}",  # update_e2e.py: a TEST key (CI only)', 1)
    if new == src:
        raise SystemExit("TRUSTED_KEYS not found")
    with open(eng, "w", encoding="utf-8") as fh:
        fh.write(new)
    print(old)


# ---------------------------------------------------------------- run
class Server:
    def __init__(self, folder):
        class Q(http.server.SimpleHTTPRequestHandler):
            def log_message(self, *a):
                pass
        self.dir = folder
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Q, directory=folder))
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def offer(self, ver, files, sigs):
        """files: {name: path or bytes}; sigs: {name: signature bytes}. Writes latest.json."""
        for f in os.listdir(self.dir):
            os.remove(os.path.join(self.dir, f))
        assets = []
        for name, data in files.items():
            dest = os.path.join(self.dir, name)
            if isinstance(data, bytes):
                with open(dest, "wb") as fh:
                    fh.write(data)
            else:
                try:
                    os.link(data, dest)
                except OSError:
                    shutil.copyfile(data, dest)
            assets.append({"name": name, "size": os.path.getsize(dest), "browser_download_url": f"{self.base}/{name}"})
        for name, sig in sigs.items():
            with open(os.path.join(self.dir, name + ".sig"), "wb") as fh:
                fh.write(sig)
            assets.append({"name": name + ".sig", "size": 64, "browser_download_url": f"{self.base}/{name}.sig"})
        rel = {"tag_name": "v" + ver, "draft": False, "prerelease": False, "body": "### Test\n- update",
               "html_url": self.base, "published_at": "2026-12-08T00:00:00Z", "assets": assets}
        with open(os.path.join(self.dir, "latest.json"), "w", encoding="utf-8") as fh:
            json.dump(rel, fh)
        return self.base + "/latest.json"


def sign(seed, name, ver, sha):
    return ed25519.sign(seed, su.manifest(name, ver, sha))


def our_processes(folder):
    try:
        import psutil
    except ImportError:
        return []
    out = []
    for p in psutil.process_iter(["pid", "exe", "cmdline"]):
        try:
            exe = p.info["exe"] or ""
            cmd = " ".join(p.info["cmdline"] or [])
            if folder in exe or folder in cmd:
                out.append(p)
        except Exception:  # noqa: BLE001
            continue
    return out


def cmd_run(a):
    seed = bytes.fromhex(open(a.seed, encoding="ascii").read().strip())
    new_name = os.path.basename(a.new)
    m = su.ASSETS[a.kind].match(new_name)
    if not m:
        raise SystemExit(f"{new_name} is not a {a.kind} release file")
    ver = m.group(1)
    new_sha = sha256(a.new)
    work = os.path.realpath(tempfile.mkdtemp(prefix="stellarhub_update_e2e_"))
    apps, srv_dir = os.path.join(work, "Apps"), os.path.join(work, "srv")
    os.makedirs(apps)
    os.makedirs(srv_dir)
    if a.kind == "appimage":
        target = os.path.join(apps, "StellarHub.AppImage")
        shutil.copyfile(a.old, target)
        os.chmod(target, 0o755)
        program = target

        def installed_version():
            return "new" if sha256(target) == new_sha else "old"
    else:
        target = os.path.join(apps, "StellarHub.app")
        subprocess.run(["ditto", a.old, target], check=True)
        program = os.path.join(target, "Contents", "MacOS", "StellarHub")

        def installed_version():
            import plistlib
            with open(os.path.join(target, "Contents", "Info.plist"), "rb") as fh:
                return "new" if plistlib.load(fh).get("CFBundleShortVersionString") == ver else "old"
    srv = Server(srv_dir)
    upd = os.path.join(work, "update")
    env = dict(os.environ, STELLARHUB_ISOLATED="1", STELLARHUB_PORTABLE="1",
               STELLARHUB_PORTABLE_DATA=os.path.join(work, "data"), STELLARHUB_NO_DIALOGS="1", STELLARHUB_NO_SPLASH="1",
               STELLARHUB_UPDATE_DIR=upd, PYTHONUNBUFFERED="1")
    bad = []

    def state():
        try:
            with open(os.path.join(upd, "state.json"), encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return {}

    def updater(url, label):
        shutil.rmtree(upd, ignore_errors=True)
        e = dict(env, STELLARHUB_UPDATE_URL=url)
        t0 = time.monotonic()
        r = subprocess.run([program, "--self-update"], env=e, cwd=work, stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=600)
        st = state()
        print(f"[e2e] {label}: exit {r.returncode} in {time.monotonic() - t0:.0f} s, state {st}", flush=True)
        if r.returncode not in (0, 4):
            print((r.stdout or b"").decode("utf-8", "replace")[-4000:], flush=True)
        return r.returncode, st

    # 1. only other systems' files: nothing for this copy
    others = {n: f"not for this system {n}".encode() for n in
              (f"StellarHub-Setup-{ver}.exe", f"StellarHub-Portable-{ver}.zip", f"StellarHub-{ver}-macos-arm64.zip",
               f"StellarHub-{ver}-macos-arm64.dmg", f"StellarHub-{ver}-x86_64.AppImage", f"stellarhub_{ver}_amd64.deb")
              if n != new_name and not (a.kind == "macos" and n.endswith(".zip") and "macos" in n)}
    url = srv.offer(ver, others, {n: sign(seed, n, ver, hashlib.sha256(d).hexdigest()) for n, d in others.items()})
    code, st = updater(url, "only other systems' files")
    if st.get("st") != "uptodate" or installed_version() != "old":
        bad.append(f"other systems' files: expected uptodate and nothing changed, got {st}")

    # 2. this system's file, signed for another name
    wrong = "stellarhub_%s_amd64.deb" % ver if a.kind != "deb" else f"StellarHub-{ver}-x86_64.AppImage"
    url = srv.offer(ver, {new_name: a.new}, {new_name: sign(seed, wrong, ver, new_sha)})
    code, st = updater(url, "signature of another file name")
    # (the state file is what the app reads; the updater's exit code is not passed on by startup.py, on any system)
    if st.get("st") != "failed" or st.get("why") != "signature" or installed_version() != "old":
        bad.append(f"signature for another name: expected failed / signature and nothing changed, got {code} {st}")

    # 3. the real update, through the page, and the new version's own start
    url = srv.offer(ver, {new_name: a.new}, {new_name: sign(seed, new_name, ver, new_sha)})
    shutil.rmtree(upd, ignore_errors=True)
    report, js = os.path.join(work, "report.json"), os.path.join(work, "update.js")
    with open(js, "w", encoding="utf-8") as fh:
        fh.write(PAGE_JS)
    e = dict(env, STELLARHUB_UPDATE_URL=url, STELLARHUB_SMOKE="1", STELLARHUB_SMOKE_OUT=report,
             STELLARHUB_SMOKE_JS=js, STELLARHUB_SMOKE_TIMEOUT="420")
    log_path = os.path.join(work, "old-app.log")
    t0 = time.monotonic()
    with open(log_path, "wb") as log:
        proc = subprocess.Popen([program, "--no-elevate"], env=e, cwd=work, stdin=subprocess.DEVNULL, stdout=log,
                                stderr=subprocess.STDOUT)
        try:
            proc.wait(timeout=480)
        except subprocess.TimeoutExpired:
            proc.kill()
            bad.append("the old version did not close")
    print(f"[e2e] the old version closed after {time.monotonic() - t0:.0f} s (exit {proc.returncode})", flush=True)
    first = {}
    try:
        with open(report, encoding="utf-8") as fh:
            first = json.load(fh)
    except (OSError, ValueError):
        pass
    print("[e2e] old version's report:", json.dumps(first, default=str)[:3000], flush=True)
    found = first.get("page") or {}  # (what the page script handed to smoke_report)
    if (found.get("final") or {}).get("st") != "ready" or found.get("finish") is not True:
        bad.append("the old version did not get to ready / finish")
    # the new version opens by itself and reports its own start (same report file)
    second, end = {}, time.monotonic() + 300
    while time.monotonic() < end:
        try:
            with open(report, encoding="utf-8") as fh:
                d = json.load(fh)
            if d.get("version") == ver:
                second = d
                break
        except (OSError, ValueError):
            pass
        time.sleep(1)
    print(f"[e2e] new version's report ({time.monotonic() - t0:.0f} s):", json.dumps(second, default=str)[:3000],
          flush=True)
    if not second:
        bad.append(f"version {ver} did not open by itself and report")
    else:
        if not second.get("frozen"):
            bad.append("the reopened program is not the built one")
        if not isinstance(second.get("uiReadyAt"), (int, float)):
            bad.append("the new version's page never got ready")
        page = second.get("page") or {}
        if page.get("inApp") is not True:
            bad.append("the new version's page: SH.inApp is not true")
        if (page.get("check") or {}).get("newer") is not False:
            bad.append(f"the new version still sees an update: {page.get('check')}")
        if second.get("errors"):
            bad.append("the new version's page reported errors: " + " | ".join(map(str, second["errors"][:5])))
    # it quits by itself after its report
    end = time.monotonic() + 60
    while our_processes(apps) and time.monotonic() < end:
        time.sleep(1)
    left = our_processes(apps)
    if left:
        bad.append(f"{len(left)} StellarHub process(es) still running after the new version's report")
        for p in left:
            try:
                p.kill()
            except Exception:  # noqa: BLE001
                pass
    if installed_version() != "new":
        bad.append("the installed program is still the old version")
    if a.kind == "macos":
        leftovers = sorted(f for f in os.listdir(apps) if f != "StellarHub.app")
        if leftovers:
            bad.append(f"left beside the bundle: {leftovers}")
        if state().get("st") != "done":
            bad.append(f"state.json after --finish-update: {state()}")
        if subprocess.run(["codesign", "--verify", "--deep", "--strict", target]).returncode != 0:
            bad.append("the updated bundle's signature does not verify")
    if bad:
        with open(log_path, encoding="utf-8", errors="replace") as fh:
            print("[e2e] --- old version's output ---\n" + fh.read()[-8000:], flush=True)
        for folder, _, files in os.walk(work):
            for f in files:
                if f.endswith(".log") and os.path.join(folder, f) != log_path:
                    with open(os.path.join(folder, f), encoding="utf-8", errors="replace") as fh:
                        print(f"[e2e] --- {os.path.join(folder, f)} ---\n" + fh.read()[-6000:], flush=True)
        print("[e2e] FAILED:\n  - " + "\n  - ".join(bad), flush=True)
        return 1
    print(f"[e2e] passed: the old version updated itself to {ver} and the new version started", flush=True)
    shutil.rmtree(work, ignore_errors=True)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    k = sub.add_parser("keygen")
    k.add_argument("seed_file")
    o = sub.add_parser("make-old")
    o.add_argument("--pubkey", required=True)
    r = sub.add_parser("run")
    r.add_argument("--kind", choices=("appimage", "macos"), required=True)
    r.add_argument("--old", required=True, help="the older version: its AppImage, or its StellarHub.app")
    r.add_argument("--new", required=True, help="the release file of the new version")
    r.add_argument("--seed", required=True)
    a = ap.parse_args(argv)
    return {"keygen": cmd_keygen, "make-old": cmd_make_old, "run": cmd_run}[a.cmd](a) or 0


if __name__ == "__main__":
    sys.exit(main())
