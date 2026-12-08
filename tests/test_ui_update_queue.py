"""Program Updater's queue with several winget updates at once (the functions are taken from the real updater.js and
run in Node with the engine's jobs faked): never more than three at a time, Windows Update, Defender, pip, npm and an
installer opened for the user to answer always alone, everything queued ends, and the queue ends once."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

from tests.test_ui_dialogs import js_function, js_line, read

HARNESS = r"""
const out = x => { process.stdout.write(JSON.stringify(x)); process.exit(0); };
const REAL = true, ID = 'updater', S = {}, state = { admin: true };
const t = s => s, dn = s => s;
let NATIVE = () => true;   /* Windows; 4.0.0: false on macOS / Linux (the package managers' rows) */
let toasts = 0, maxPar = 0, live = [], overlaps = [], started = [];
const Q = { list: [], running: false, paused: false };
const SH = { logActivity() {}, requireAdmin() { return false; },
  activity: { start: () => ({ open: true, progress() {}, end() { return false; } }) },
  job(mod, name, args) {
    const pl = args[0][0]; let fin, cancel = false;
    const p = new Promise(r => { fin = r; });
    started.push(pl.name); live.push(pl); maxPar = Math.max(maxPar, live.length);
    if (live.length > 1 && live.some(x => x.kind !== 'winget' || x.interactive)) overlaps.push(live.map(x => x.name).join('+'));
    setTimeout(() => { live = live.filter(x => x !== pl); fin({ items: [{ st: cancel ? 'cancel' : 'done' }] }); }, 5 + (pl.name.length * 7) % 23);
    p.cancel = () => { cancel = true; };
    return p;
  } };
const queueAct = () => {}, updQRow = () => {}, scrollQ = () => {}, renderQueueHead = () => {}, publishPending = () => {};
const onItemDone = () => {}, scanApps = () => {}, scanDev = () => {}, unqueued = it => { unq.push(it.name); };
const unq = [];
const finishedToast = () => { toasts++; Q.act = null; };
const item = (name, kind = 'winget', extra = {}) => ({ it: { name, kind, wid: name, ...extra }, st: 'queued', p: 0 });
const until = (f, ms = 4000) => new Promise((res, rej) => { const t0 = Date.now(); const k = () => f() ? res() : Date.now() - t0 > ms ? rej(new Error('timeout: ' + JSON.stringify(Q.list.map(q => q.it.name + ':' + q.st)))) : setTimeout(k, 5); k(); });
"""


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class ParallelQueue(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        src = read("js", "modules", "updater.js")
        consts = re.search(r"^const PAR = .*?^const qWake = .*?$", src, re.S | re.M)
        assert consts, "the queue's constants"
        cls.code = "\n".join([consts.group(0)] + [js_function(src, n) for n in (
            "payload", "startQueue", "runQueueReal", "queueWorkerDone", "queueWorker", "retryQ", "qStateText")])

    def run_js(self, body):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        f = os.path.join(d, "t.js")
        with open(f, "w", encoding="utf-8") as fh:
            fh.write(HARNESS + self.code + "\n(async () => {\n" + body + "\n})().catch(e => { console.log(String(e && e.stack || e)); process.exit(3); });")
        r = subprocess.run(["node", f], capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return json.loads(r.stdout)

    def test_three_winget_updates_at_a_time_and_the_rest_alone(self):
        r = self.run_js("""
          Q.list.push(item('Git'), item('Node.js'), item('Docker Desktop'), item('PowerToys'), item('KB5070773', 'wu'),
                      item('7-Zip'), item('Defender', 'defender'), item('requests', 'pip', { pkgs: ['requests'] }),
                      item('Foxit', 'winget'), item('VLC'));
          Q.list[8].interactive = true;
          startQueue();
          await until(() => !Q.running);
          out({ maxPar, overlaps, toasts, sts: Q.list.map(q => q.st), n: started.length });
        """)
        self.assertEqual(r["maxPar"], 3)
        self.assertEqual(r["overlaps"], [])
        self.assertEqual(r["toasts"], 1)
        self.assertEqual(r["n"], 10)
        self.assertEqual(set(r["sts"]), {"done"})

    def test_pause_lets_the_running_ones_finish_and_resume_fills_the_slots(self):
        r = self.run_js("""
          for (let i = 0; i < 7; i++) Q.list.push(item('App ' + i));
          startQueue(); Q.paused = true;
          await until(() => !Q.running);
          const afterPause = Q.list.filter(q => q.st === 'done').length, queued = Q.list.filter(q => q.st === 'queued').length;
          Q.paused = false; startQueue();
          await until(() => !Q.running);
          out({ afterPause, queued, maxPar, toasts, sts: Q.list.map(q => q.st) });
        """)
        self.assertEqual(r["afterPause"], 3)
        self.assertEqual(r["queued"], 4)
        self.assertLessEqual(r["maxPar"], 3)
        self.assertEqual(r["toasts"], 2)
        self.assertEqual(set(r["sts"]), {"done"})

    def test_cancel_while_installing_ends_the_queue_and_a_later_update_still_runs(self):
        r = self.run_js("""
          for (let i = 0; i < 6; i++) Q.list.push(item('App ' + i));
          startQueue();
          await until(() => Q.list.filter(q => q.st === 'down').length === 3);
          /* what the Cancel button does: queued ones cancelled, the installing ones finish first */
          Q.list.forEach(q => { if (q.st === 'queued') q.st = 'cancel'; else if (q.st === 'down') q.cancelAfter = true; });
          await until(() => !Q.running);
          const first = Q.list.map(q => q.st);
          Q.list.push(item('Later')); startQueue();
          await until(() => !Q.running);
          out({ first, later: Q.list[6].st, toasts });
        """)
        self.assertEqual(sorted(r["first"]), ["cancel"] * 3 + ["done"] * 3)  # the three installing ones finished
        self.assertEqual(r["later"], "done")

    def test_an_update_added_after_cancel_is_not_cancelled_with_the_rest(self):
        r = self.run_js("""
          for (let i = 0; i < 4; i++) Q.list.push(item('App ' + i));
          startQueue();
          await until(() => Q.list.filter(q => q.st === 'down').length === 3);
          Q.list.forEach(q => { if (q.st === 'queued') q.st = 'cancel'; else if (q.st === 'down') q.cancelAfter = true; });
          Q.list.push(item('Added after')); startQueue();  /* the three slots are busy: no new worker */
          await until(() => !Q.running);
          out({ added: Q.list[4].st, started });
        """)
        self.assertEqual(r["added"], "done")
        self.assertIn("Added after", r["started"])

    def test_a_row_waiting_for_another_installation_says_so(self):
        """The engine's shape (2950f97): items[0] has st "down" and wait true during the busy wait, false after it."""
        r = self.run_js("""
          const mb = v => v + ' MB';
          let prog, fin; SH.job = (m, n, a, o) => { prog = o.onProgress; started.push(a[0][0].name); const p = new Promise(res => { fin = res; }); p.cancel = () => {}; return p; };
          Q.list.push(item('Foxit')); startQueue();
          await until(() => !!prog);
          const q = Q.list[0], seen = [];
          prog({ data: { items: [{ st: 'down', p: 0, wait: true }] } }); seen.push(qStateText(q));
          prog({ data: { items: [{ st: 'down', p: 0, wait: true }] } }); seen.push(qStateText(q));
          prog({ data: { items: [{ st: 'down', p: 0, wait: false }] } }); seen.push(qStateText(q));
          prog({ data: { items: [{ st: 'down', p: .4, wait: false }] } }); seen.push(qStateText(q));
          prog({ data: { items: [{ st: 'down', p: 0, wait: true }] } }); fin({ items: [{ st: 'done' }] });
          await until(() => !Q.running);
          out({ seen, wait: !!q.wait, st: q.st });
        """)
        w = "Waiting for another installation to finish…"
        self.assertEqual(r["seen"], [w, w, "Downloading…", "Downloading, {pct}%"])
        self.assertEqual((r["wait"], r["st"]), (False, "done"))

    def test_a_retry_never_starts_an_update_that_is_already_installing(self):
        """Retry (or "Close and retry" answered after the row was retried) on a row that is installing again: nothing."""
        r = self.run_js("""
          const sp = { set() {} };
          Q.list.push(Object.assign(item('Foxit'), { sp }), Object.assign(item('Git'), { sp }));
          startQueue();
          await until(() => Q.list[0].st === 'down');
          await new Promise(r => setTimeout(r, 0));  /* the third worker found nothing and left: a free slot */
          retryQ(Q.list[0]); retryQ(Q.list[0]);
          await until(() => !Q.running);
          Q.list[1].st = 'fail'; retryQ(Q.list[1]);
          await until(() => !Q.running);
          out({ started, sts: Q.list.map(q => q.st) });
        """)
        self.assertEqual(r["started"], ["Foxit", "Git", "Git"])
        self.assertEqual(r["sts"], ["done", "done"])

    def test_an_update_listed_again_by_a_check_is_not_queued_twice(self):
        """Check for updates while the queue runs makes new objects for the same updates: Update all must not queue
        what is already installing (two winget runs of one package), and one that ends is done in the new list too."""
        src = read("js", "modules", "updater.js")
        code = "\n".join([js_line(src, "const inQueue"), js_line(src, "const sameUpdate = "), js_function(src, "enqueue"),
                          js_function(src, "onItemDone")])
        r = self.run_js("""
          let renders = 0; const renderQueue = () => renders++, $$ = () => [], refreshBadge = () => {}, updateOverviewCounts = () => {}, updateSelBars = () => {};
          const CSS = { escape: s => s }, Spring = function () { this.set = () => {}; };
          """ + code + """
          const mk = () => ({ a: { id: 'a', name: 'A', kind: 'winget', wid: 'A' }, b: { id: 'b', name: 'B', kind: 'winget', wid: 'B' } });
          S.sel = new Set(); S.byId = mk();
          enqueue(['a', 'b']);
          await until(() => started.length === 2);
          S.byId = mk();                       /* the check's new list: the same two updates, new objects */
          const again = enqueue(['a', 'b']);
          await until(() => !Q.running);
          Q.list.forEach(q => onItemDone(q.it));  /* (the harness's workers call a stub: the real one, on the old objects) */
          out({ again, started, n: Q.list.length, doneNow: !!S.byId.a.done && !!S.byId.b.done });
        """)
        self.assertEqual(r["again"], 0)
        self.assertEqual(r["started"], ["A", "B"])
        self.assertEqual(r["n"], 2)
        self.assertTrue(r["doneNow"])

    def test_posix_package_rows_chosen_together_are_one_update(self):
        """macOS / Linux (4.0.0): PackageKit's packages (and snaps) chosen together go as one engine job with their ids,
        so the system asks for the password once; when it is done, every member row is done. Other rows (Flatpak,
        Homebrew) stay one job each, and a batch of one is the row itself."""
        src = read("js", "modules", "updater.js")
        code = "\n".join([js_line(src, "const inQueue"), js_line(src, "const sameUpdate = "), js_function(src, "batchIds"),
                          js_function(src, "enqueue"), js_function(src, "onItemDone")])
        r = self.run_js("""
          NATIVE = () => false;
          const renderQueue = () => {}, $$ = () => [], refreshBadge = () => {}, updateOverviewCounts = () => {}, updateSelBars = () => {};
          const CSS = { escape: s => s }, Spring = function () { this.set = () => {}; };
          const jobs = []; const job0 = SH.job; SH.job = (m, n, args, o) => { jobs.push(args[0][0]); return job0(m, n, args, o); };
          """ + code + """
          const pk = (id, ref) => ({ id, ref, name: id, kind: 'pkg', mgr: 'packagekit', batch: 'packagekit', cat: 'system', mb: 1 });
          S.sel = new Set();
          S.byId = { a: pk('a', 'a;1;amd64;x'), b: pk('b', 'b;2;all;x'), f: { id: 'f', name: 'F', kind: 'pkg', mgr: 'flatpak', ref: 'org.a.F//stable', scope: 'user' },
                     s: { id: 's', name: 'S', kind: 'pkg', mgr: 'snap', ref: 'vlc', batch: 'snap' } };
          enqueue(['a', 'f', 'b', 's']);
          await until(() => !Q.running);
          Q.list.forEach(q => { if (q.st === 'done') onItemDone(q.it); });
          out({ n: Q.list.length, jobs, done: ['a', 'b', 'f', 's'].map(k => !!S.byId[k].done) });
        """)
        self.assertEqual(r["n"], 3)
        batch = [j for j in r["jobs"] if j.get("refs")]
        self.assertEqual(len(batch), 1)
        self.assertEqual(batch[0]["refs"], ["a;1;amd64;x", "b;2;all;x"])
        self.assertEqual((batch[0]["kind"], batch[0]["mgr"]), ("pkg", "packagekit"))
        self.assertIn({"kind": "pkg", "mgr": "flatpak", "ref": "org.a.F//stable", "scope": "user", "name": "F",
                       "confirmed": False}, [{k: v for k, v in j.items() if v is not None} for j in r["jobs"]])
        self.assertEqual(r["done"], [True, True, True, True])

    def test_an_update_that_did_not_install_gives_its_rows_back(self):
        """Failed, cancelled or waiting for admin mode: its rows offer Update again (they kept a disabled "Queued", and
        the pip and npm buttons kept it for good); one that installed is marked done instead. The DOM side was checked
        in a browser with a fake engine."""
        r = self.run_js("""
          let k = 0; const real = SH.job;
          SH.job = (m, n, a, o) => { const p = real(m, n, a, o); const st = ['done', 'fail', 'cancel'][k++ % 3]; return p.then(() => ({ items: [{ st }] })); };
          state.admin = false;
          Q.list.push(item('A'), item('B'), item('C'), item('KB', 'wu', { admin: true }));
          startQueue();
          await until(() => !Q.running);
          out({ unq: unq.sort(), sts: Q.list.map(q => q.st) });
        """)
        self.assertEqual(r["sts"], ["done", "fail", "cancel", "admin"])
        self.assertEqual(r["unq"], ["B", "C", "KB"])

    def test_update_all_on_results_from_an_earlier_session_checks_first(self):
        """Results kept from an earlier session are shown with their age; Update all on them would ask winget for
        updates installed since then ("There's no newer version" failures): it checks first. Run end to end in a
        browser with a fake engine (one check, then only what it found); here the condition that does it."""
        self.assertIn("if (!S.scanned || S.appsScanning || S.fromCache.apps) {", read("js", "modules", "updater.js"))

    def test_an_error_after_an_update_still_ends_the_queue(self):
        r = self.run_js("""
          let n = 0; const ok = SH.logActivity; SH.logActivity = () => { if (!n++) throw new Error('boom'); };
          /* Windows Update waits alone for the winget update to end; the throw after that one must still wake it */
          Q.list.push(item('Git'), item('KB5070773', 'wu'));
          const err = console.error; console.error = () => {};
          startQueue();
          await until(() => !Q.running);
          console.error = err;
          out({ toasts, sts: Q.list.map(q => q.st) });
        """)
        self.assertEqual(r["toasts"], 1)
        self.assertEqual(set(r["sts"]), {"done"})


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class UpdatedOnlyForTheSameVersion(unittest.TestCase):
    """"Updated" is kept across checks for the same update only: a newer version of an app updated earlier in the
    session is a new update (it used to stay "Updated", hidden from Update all, by its id alone)."""

    def test_a_newer_version_is_offered_again(self):
        src = read("js", "modules", "updater.js")
        code = "\n".join([js_line(src, "const sameUpdate = "), js_function(src, "ignoredMap"), js_function(src, "setItems")])
        body = r"""
const REAL = false, state = { settings: {} }, document = { getElementById: () => null };
const S = { byId: {}, apps: { items: [] }, win: null, pinned: new Set() };
S.byId = { 'A.App': { id: 'A.App', to: '2.0', done: true }, 'B.App': { id: 'B.App', to: '5.1', done: true } };
S.apps.items = [{ id: 'A.App', to: '3.0' }, { id: 'B.App', to: '5.1' }];
setItems();
process.stdout.write(JSON.stringify(S.items.map(i => [i.id, !!i.done])));
"""
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        f = os.path.join(d, "t.js")
        with open(f, "w", encoding="utf-8") as fh:
            fh.write(code + "\n" + body)
        r = subprocess.run(["node", f], capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.loads(r.stdout), [["A.App", False], ["B.App", True]])


if __name__ == "__main__":
    unittest.main()
