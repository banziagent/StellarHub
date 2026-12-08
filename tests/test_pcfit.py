"""Settings that suit this PC (3.3: engine/pcfit.py, ui/js/pcfit.js, Settings > Performance).

- The tier (engine): made-up PCs of every kind (this Core m3-6Y30 laptop, mid-range laptops, a tower with a dedicated
  card, virtual machines, a 4 GB netbook, an old desktop with a hard disk, the developer copies that pose as a desktop or
  a handheld) land where the thresholds in pcfit.py say, with the facts the page writes "why" from; the hardware
  signature ignores the screen; assess() costs a few milliseconds and reads nothing new.
- The rule above all (page, in Node): applying a recommendation never changes a setting the user changed by hand (only
  when they ask for it); a new install is adjusted at its first start, an update is not (one suggestion, only to a Light
  PC); new hardware is followed only with Adjust automatically on; Reset this section and Reset settings go back to the
  recommendation; the stutter meter needs stutters that last.
- The wiring: what marks a setting as the user's, the section, the new settings and their rows, the translations."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest import mock

from stellarhub.engine import pcfit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UI = os.path.join(ROOT, "stellarhub", "ui")
LANGS = ["es", "pt", "it", "fr", "zh", "ja", "ru", "uk"]


def read(*p):
    with open(os.path.join(UI, *p), encoding="utf-8") as fh:
        return fh.read()


def ghz(v):
    return {"tr": "{v} GHz", "kw": {"v": {"num": v, "d": 1}}}


def info(cpu, cores, threads, base, gpu, ram, disk, vram=None, kind="laptop", battery=False):
    """pc_info's raw dict (as system._build saves it) for a made-up PC."""
    comps = [{"id": "cpu", "title": cpu, "rows": [["Cores", str(cores)], ["Threads", str(threads)], ["Base clock", ghz(base)]]},
             {"id": "ram", "title": f"{ram} GB DDR4", "rows": []},
             {"id": "ssd", "title": "Disk", "rows": [["Type", disk]]}]
    if gpu:
        comps.insert(1, {"id": "gpu", "title": gpu, "rows": [], "vram": vram})
    if battery:
        comps.append({"id": "battery", "title": "80%", "rows": []})
    return {"type": kind, "components": comps}


def tier(i, screen=None, render=None, live=None):
    f = pcfit.facts(i, live, screen, render)
    return pcfit.classify(f)["tier"], f


THIS_PC = info("Intel Core m3-6Y30 CPU @ 0.90GHz", 2, 4, 1.512, "Intel HD Graphics 515", 16, "SSD SATA", vram=0, battery=True)
THIS_LIVE = {"threads": 4, "cores": 2, "mhz": 1512.0, "ram": 15.9, "battery": True, "cpu": "Intel(R) Core(TM) m3-6Y30 CPU @ 0.90GHz"}


class Tier(unittest.TestCase):
    def test_this_core_m3_laptop_is_light(self):
        t, f = tier(THIS_PC, {"w": 1920, "h": 1080, "hz": 60}, live=THIS_LIVE)
        self.assertEqual(t, "light")
        self.assertEqual((f["threads"], f["cores"], f["ghz"]), (4, 2, 0.9))   # the clock in the name, not MaxClockSpeed's 1.5
        facts = {x["id"]: x for x in pcfit.classify(f)["facts"]}
        self.assertEqual(facts["cpu"], {"id": "cpu", "limit": "weak", "cores": 2, "threads": 4, "ghz": 0.9})
        self.assertEqual(facts["gpu"]["limit"], "mid")
        self.assertEqual((facts["ram"]["gb"], facts["ram"]["limit"]), (16, None))
        self.assertEqual(facts["disk"], {"id": "disk", "limit": None, "kind": "SSD"})
        # from pc_info alone (a test copy, no live numbers) it is the same PC
        self.assertEqual(tier(THIS_PC)[0], "light")

    def test_mid_range_laptops_are_balanced(self):
        # 8th-gen i5 (4 cores, 8 threads at 1.6 GHz), 8 GB, Intel UHD 620, an SSD: three strains, not four
        t, _ = tier(info("Intel(R) Core(TM) i5-8250U CPU @ 1.60GHz", 4, 8, 1.8, "Intel(R) UHD Graphics 620", 8, "SSD NVMe", battery=True),
                    {"w": 1920, "h": 1080, "hz": 60})
        self.assertEqual(t, "balanced")
        # 12th-gen i5 (10 cores, 12 threads, 1.3 GHz base), 16 GB, Iris Xe: only the integrated graphics
        i = info("12th Gen Intel(R) Core(TM) i5-1235U", 10, 12, 1.3, "Intel(R) Iris(R) Xe Graphics", 16, "SSD NVMe", battery=True)
        t, f = tier(i, {"w": 1920, "h": 1200, "hz": 60})
        self.assertEqual(t, "balanced")
        self.assertEqual([x["id"] for x in pcfit.classify(f)["facts"] if x["limit"]], ["gpu"])
        # the same with a 2.8K 120 Hz screen: integrated graphics drawing ~10 megapixels per 60 Hz frame is one more strain
        t, f = tier(i, {"w": 2880, "h": 1800, "hz": 120})
        self.assertEqual(t, "balanced")
        self.assertIn("screen", [x["id"] for x in pcfit.classify(f)["facts"]])

    def test_a_tower_with_a_dedicated_card_is_full(self):
        t, f = tier(info("AMD Ryzen 5 5600X 6-Core Processor", 6, 12, 3.7, "NVIDIA GeForce RTX 3060", 32, "SSD NVMe", vram=12, kind="desktop"),
                    {"w": 2560, "h": 1440, "hz": 165})
        self.assertEqual(t, "full")
        self.assertEqual(pcfit.classify(f)["facts"][2], {"id": "gpu", "limit": None, "kind": "discrete", "vram": 12})
        # an entry-level card (1 GB) is a strain
        self.assertEqual(tier(info("Intel(R) Core(TM) i7-4770 CPU @ 3.40GHz", 4, 8, 3.4, "NVIDIA GeForce GT 710", 16, "SSD SATA", vram=1, kind="desktop"))[0],
                         "balanced")

    def test_virtual_machines(self):
        # 2 virtual processors, 4 GB, only Microsoft's basic display adapter: every limit there is
        vm = info("Intel(R) Xeon(R) Platinum 8272CL CPU @ 2.60GHz", 2, 2, 2.6, "Microsoft Basic Display Adapter", 4, "Unspecified Virtual", kind="virtual")
        t, f = tier(vm)
        self.assertEqual(t, "light")
        lim = {x["id"]: x["limit"] for x in pcfit.classify(f)["facts"]}
        self.assertEqual(lim, {"cpu": "weak", "ram": "weak", "gpu": "weak", "vm": "mid"})
        self.assertIsNone(f["disk"])          # a virtual disk is neither an SSD nor a hard disk
        # a big one is still light: nothing draws but the processor
        big = info("AMD EPYC 7763 64-Core Processor", 16, 16, 2.45, "Microsoft Hyper-V Video", 32, "Unspecified Virtual", kind="virtual")
        self.assertEqual(tier(big)[0], "light")

    def test_netbooks_and_old_desktops(self):
        self.assertEqual(tier(info("Intel(R) Celeron(R) N4020 CPU @ 1.10GHz", 2, 2, 1.1, "Intel(R) UHD Graphics 600", 4, "Unspecified SD", battery=True))[0], "light")
        self.assertEqual(tier(info("Intel(R) Processor N100", 4, 4, 0.8, "Intel(R) UHD Graphics", 8, "SSD NVMe"))[0], "light")
        self.assertEqual(tier(info("AMD Athlon Silver 3050U with Radeon Graphics", 2, 2, 2.3, "AMD Radeon(TM) Graphics", 8, "SSD NVMe"))[0], "light")
        # 4 GB of memory is a limit on its own
        self.assertEqual(tier(info("AMD Ryzen 5 3500U with Radeon Vega Mobile Gfx", 4, 8, 2.1, "AMD Radeon(TM) Vega 8 Graphics", 4, "SSD NVMe"))[0], "light")
        old = info("Intel(R) Core(TM) i3-10100 CPU @ 3.60GHz", 4, 8, 3.6, "Intel(R) UHD Graphics 630", 8, "HDD SATA", kind="desktop")
        t, f = tier(old, {"w": 1920, "h": 1080, "hz": 60})
        self.assertEqual(t, "balanced")         # memory, graphics, hard disk: three strains
        self.assertIn({"id": "disk", "limit": "mid", "kind": "HDD"}, pcfit.classify(f)["facts"])
        self.assertEqual(tier(old, {"w": 3840, "h": 2160, "hz": 60})[0], "light")   # a 4K screen on it is the fourth

    def test_software_rendering_is_light(self):
        i = info("AMD Ryzen 7 7700X 8-Core Processor", 8, 16, 4.5, "NVIDIA GeForce RTX 4070", 32, "SSD NVMe", vram=12, kind="desktop")
        self.assertEqual(tier(i)[0], "full")
        self.assertEqual(tier(i, render="soft")[0], "light")     # the browser said it draws without a graphics chip

    def test_what_is_not_known_counts_as_nothing(self):
        f = pcfit.facts({}, {"threads": 16, "ram": 32.0})
        r = pcfit.classify(f)
        self.assertEqual(r["tier"], "full")
        self.assertEqual([x["id"] for x in r["facts"]], ["cpu", "ram"])
        self.assertEqual(pcfit.classify({})["tier"], "full")
        self.assertEqual(pcfit.classify(pcfit.facts(None, None))["facts"], [])

    def test_the_developer_copies_that_pose_as_other_pcs(self):
        from stellarhub.engine import fakepc
        for kind, want in (("desktop", "full"), ("handheld", "balanced"), ("mini", "balanced")):
            with mock.patch.dict(os.environ, {"STELLARHUB_ISOLATED": "1", "STELLARHUB_FAKE_PC": kind}):
                with mock.patch.object(pcfit, "_screen", return_value={"w": 1920, "h": 1080, "hz": 60}):
                    r = pcfit.assess()
            self.assertEqual(r["tier"], want, (kind, r))
            self.assertTrue(fakepc.kind() is None)

    def test_the_signature_is_the_hardware_not_the_screen(self):
        a = pcfit.facts(THIS_PC, THIS_LIVE, {"w": 1920, "h": 1080, "hz": 60})
        b = pcfit.facts(THIS_PC, THIS_LIVE, {"w": 3840, "h": 2160, "hz": 60})
        self.assertEqual(pcfit.signature(a), pcfit.signature(b))
        self.assertEqual(pcfit.signature(a), "4|16|integrated|0|SSD|pc")
        more = dict(THIS_LIVE, ram=31.9)
        self.assertNotEqual(pcfit.signature(pcfit.facts(THIS_PC, more)), pcfit.signature(a))

    def test_the_signature_says_what_is_not_known_and_not_how_the_page_draws(self):
        """The first start of a new install has no pc_info yet (it is measured seconds later): its graphics, disk and
        machine type are unknown ('?'), not "no graphics card" or "a real PC", so the next start's complete signature
        can tell "now known" from "new parts". And the browser drawing in software for a session (its graphics process
        crashed, a driver being updated) is the tier's business, not the hardware's: the signature stayed the same."""
        bare = pcfit.facts(None, THIS_LIVE)
        self.assertEqual(pcfit.signature(bare), "4|16|?|?|?|?")
        full = pcfit.facts(THIS_PC, THIS_LIVE)
        self.assertEqual(pcfit.signature(full), "4|16|integrated|0|SSD|pc")
        soft = pcfit.facts(THIS_PC, THIS_LIVE, render="soft")
        self.assertEqual(pcfit.classify(soft)["tier"], "light")
        self.assertEqual(pcfit.signature(soft), pcfit.signature(full))
        vm = info("Intel Xeon", 2, 2, 2.9, "Microsoft Basic Display Adapter", 4, "Unspecified SD", kind="virtual")
        self.assertEqual(pcfit.signature(pcfit.facts(vm, None)), "2|4|soft|0|?|vm")

    def test_assess_is_cheap_and_reads_nothing_new(self):
        from stellarhub import engine
        self.assertIs(engine.resolve("pcfit", "assess", "call"), pcfit.assess)
        with mock.patch("stellarhub.engine.system.pc_info_fresh", side_effect=AssertionError("no new measurement")):
            pcfit.assess()                          # imports, the pc_info file
            t0 = time.perf_counter()
            r = pcfit.assess({"render": "soft"})
            ms = (time.perf_counter() - t0) * 1000
        self.assertIn(r["tier"], ("light", "balanced", "full"))
        self.assertEqual(r["tier"], "light")      # drawn in software
        self.assertLess(ms, 50)
        self.assertEqual(set(r), {"tier", "facts", "sig", "ms"})
        json.dumps(r)

    def test_an_imported_file_never_brings_another_pcs_tier(self):
        from stellarhub import settings
        self.assertNotIn("pcFit", settings.import_filter({"pcFit": {"tier": "full"}, "intensity": "min"}))


NODE_STUB = r"""
const store = {};
const listeners = {};
global.window = global; global.document = { hidden: false, activeElement: null };
global.localStorage = { getItem: k => (k in store ? store[k] : null), setItem: (k, v) => { store[k] = String(v); } };
global.matchMedia = () => ({ matches: false });
global.location = { search: '' };
global.requestIdleCallback = fn => fn();
const DEFAULTS = (() => { const reduceMQ = { matches: false }; return eval('(' + process.env.DEFAULTS + ')'); })();
const saved = [], toasts = [], applied = [];
let ENGINE = null;
global.SH = {
  inApp: true,                                         /* inside the app (core.js decides it) */
  state: { settings: { ...DEFAULTS }, fxPaused: false }, DEFAULTS,
  $: () => null, $$: () => [], esc: s => s, ic: () => '', t: (s, v) => s, tc: (c, s) => s,
  on: (e, f) => { (listeners[e] ||= []).push(f); }, emit: (e, d) => (listeners[e] || []).forEach(f => f(d)),
  setSetting(k, v) { if (SH.state.settings[k] === v) return; SH.state.settings[k] = v; saved.push([k, v]); SH.emit('setting', { key: k, val: v }); },
  call: async (n, ch) => { if (n === 'settings_set') saved.push(['set', ch]); return true; },
  engine: async () => ENGINE,
  toast: (m, o) => toasts.push([m, o]),
  go() {}, settingsSections: {},
};
SH.settingsApply = (k, v) => { applied.push(k); SH.setSetting(k, v); };
SH.settingsRefresh = () => {};
require(process.env.PCFIT_JS);
const P = SH.pcfit, S = () => SH.state.settings;
const user = (k, v) => { SH.emit('setting:user', { key: k }); SH.setSetting(k, v); };
const tick = () => new Promise(r => setTimeout(r, 5));
const out = x => { process.stdout.write(JSON.stringify(x)); process.exit(0); };
"""


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class Page(unittest.TestCase):
    def node(self, code, page=False):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        src = os.path.join(d, "t.js")
        core = read("js", "core.js")
        defaults = re.search(r"const DEFAULTS = (\{.*?\n\});", core, re.S).group(1)
        head = NODE_STUB if page else "const P = require(process.env.PCFIT_JS);\nconst out = x => { process.stdout.write(JSON.stringify(x)); process.exit(0); };\n" \
            "const DEFAULTS = (() => { const reduceMQ = { matches: false }; return eval('(' + process.env.DEFAULTS + ')'); })();\n"
        with open(src, "w", encoding="utf-8") as fh:
            fh.write(head + "(async () => {\n" + code + "\n})().catch(e => { console.error(e); process.exit(3); });")
        env = dict(os.environ, PCFIT_JS=os.path.join(UI, "js", "pcfit.js"), DEFAULTS=defaults)
        r = subprocess.run(["node", src], capture_output=True, text=True, encoding="utf-8", timeout=60, env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return json.loads(r.stdout)

    def test_full_is_the_way_stellarhub_comes_and_light_is_lighter(self):
        out = self.node(r"""
          out({ full: Object.fromEntries(P.KEYS.map(k => [k, DEFAULTS[k] === P.REC.full[k]])), keys: P.KEYS,
                light: P.REC.light, reduced: P.recommend('light', { reduced: true }).intensity, unknown: P.recommend('nope').starCount });
        """)
        self.assertTrue(all(out["full"].values()), out["full"])
        light = out["light"]
        self.assertEqual((light["lightMode"], light["teleRate"], light["quality3d"], light["preload"], light["shooting"]), ("always", "2000", "low", False, False))
        self.assertLess(light["starCount"], 400)
        self.assertEqual(out["reduced"], "min")          # reduced motion: never more motion than Minimum
        self.assertEqual(out["unknown"], 400)
        self.assertNotIn("measurePing", out["keys"])

    def test_a_recommendation_never_overwrites_what_the_user_set(self):
        out = self.node(r"""
          const s = { ...DEFAULTS, intensity: 'min', starCount: 900, teleRate: '500' };
          const touched = { intensity: 1, starCount: 1 };
          const rec = P.recommend('light');
          out({ plan: P.plan(rec, s, touched), all: P.plan(rec, s, touched, { all: true }), kept: P.kept(rec, s, touched),
                same: P.plan(P.REC.full, DEFAULTS, {}) });
        """)
        self.assertNotIn("intensity", out["plan"])
        self.assertNotIn("starCount", out["plan"])
        self.assertEqual(out["plan"]["teleRate"], "2000")          # changed, but never by hand (as far as anyone knows)
        self.assertEqual(out["all"]["starCount"], 150)              # only when the user asks for it
        self.assertEqual(sorted(out["kept"]), ["intensity", "starCount"])
        self.assertEqual(out["same"], {})

    def test_new_install_or_update(self):
        out = self.node(r"""
          out({ empty: P.freshFile({}), none: P.freshFile(undefined),
                setup: P.freshFile({ language: 'es', startWithWindows: true, autoUpdate: true, uiPort: 51234, widgetPos: { r: 1, y: 2 } }),
                used: P.freshFile({ language: 'es', lastView: 'home' }), old: P.freshFile({ theme: 'deep' }),
                inferred: P.inferTouched({ ...DEFAULTS, intensity: 'normal', parallax: false, theme: 'dusk' }, DEFAULTS) });
        """)
        self.assertTrue(out["empty"] and out["none"] and out["setup"])
        self.assertFalse(out["used"] or out["old"])
        self.assertEqual(out["inferred"], {"intensity": 1, "parallax": 1})

    def test_stutters_have_to_last(self):
        out = self.node(r"""
          const run = (wins) => { const m = new P.JankMeter(); let t = 0, hit = -1; m.tick(t, true);
            wins.forEach(([block, active], i) => { for (let s = 0; s < 6; s++) { t += 5000; if (s === 2) m.add(block); if (m.tick(t, active) && hit < 0) hit = i; } });
            return hit; };
          out({
            once: run([[3000, true], [0, true], [0, true], [0, true], [0, true]]),           /* a module opening: one window */
            lasts: run([[900, true], [1200, true], [0, true], [2000, true]]),                 /* three of four */
            idle: run([[3000, false], [3000, false], [3000, false], [3000, false]]),          /* nobody at the PC */
            small: run([[500, true], [500, true], [500, true], [500, true]]),                 /* a little, all the time */
            again: (() => { const m = new P.JankMeter({ win: 1000, minActive: 500, need: 1, of: 1 }); m.tick(0, true); m.add(900); return [m.tick(1000, true), m.tick(2000, true)]; })(),
          });
        """)
        self.assertEqual(out["once"], -1)
        self.assertEqual(out["lasts"], 3)
        self.assertEqual(out["idle"], -1)
        self.assertEqual(out["small"], -1)
        self.assertEqual(out["again"], [True, False])                 # it starts over after it fires

    def test_a_new_install_is_adjusted_once_and_the_users_settings_are_kept_after(self):
        out = self.node(r"""
          ENGINE = { tier: 'light', sig: 'A', facts: [] };
          P.migrate({ language: 'es', uiPort: 5 }, true);
          const auto = S().autoTune;
          await P.run(); await tick();
          const first = { intensity: S().intensity, lightMode: S().lightMode, teleRate: S().teleRate, starCount: S().starCount, quality3d: S().quality3d, fit: S().pcFit.tier, toast: toasts.length };
          user('starCount', 600); user('teleRate', '1000');               /* the user's own, from Settings */
          const touched = { ...S().tuneTouched };
          ENGINE = { tier: 'full', sig: 'B', facts: [] };                 /* new parts: the PC is Full now */
          await P.run(); await tick();
          const after = { intensity: S().intensity, starCount: S().starCount, teleRate: S().teleRate, lightMode: S().lightMode };
          toasts.at(-1)[1].action.run();                                  /* Undo */
          const undone = { intensity: S().intensity, starCount: S().starCount };
          ENGINE = { tier: 'light', sig: 'C', facts: [] };
          SH.setSetting('autoTune', false);                               /* off: new parts change nothing */
          await P.run(); await tick();
          out({ auto, first, touched, after, undone, off: { intensity: S().intensity, toasts: toasts.length } });
        """, page=True)
        self.assertTrue(out["auto"])
        self.assertEqual(out["first"], {"intensity": "normal", "lightMode": "always", "teleRate": "2000", "starCount": 150, "quality3d": "low",
                                        "fit": "light", "toast": 1})
        self.assertEqual(out["touched"], {"starCount": 1, "teleRate": 1})
        self.assertEqual(out["after"], {"intensity": "max", "starCount": 600, "teleRate": "1000", "lightMode": "auto"})
        self.assertEqual(out["undone"], {"intensity": "normal", "starCount": 600})
        self.assertEqual(out["off"]["intensity"], "normal")

    def test_an_update_changes_nothing_and_suggests_once_on_a_light_pc(self):
        out = self.node(r"""
          ENGINE = { tier: 'light', sig: 'A', facts: [] };
          Object.assign(S(), { intensity: 'normal', theme: 'dusk' });
          P.migrate({ theme: 'dusk', intensity: 'normal', lastView: 'home' }, true);
          const mig = { auto: S().autoTune, touched: S().tuneTouched, notice: S().pcFit.notice };
          await P.run(); await new Promise(r => setTimeout(r, 1600));
          const before = { lightMode: S().lightMode, teleRate: S().teleRate, applied: applied.length, toasts: toasts.length };
          toasts[0][1].action.run();                                      /* "Use them" */
          const used = { lightMode: S().lightMode, teleRate: S().teleRate, intensity: S().intensity };
          await P.run(); await new Promise(r => setTimeout(r, 1600));     /* the next start: no second suggestion */
          out({ mig, before, used, toasts: toasts.length, notice: S().pcFit.notice });
        """, page=True)
        self.assertEqual(out["mig"], {"auto": False, "touched": {"intensity": 1}, "notice": "due"})
        self.assertEqual(out["before"], {"lightMode": "auto", "teleRate": "1000", "applied": 0, "toasts": 1})
        self.assertEqual(out["used"], {"lightMode": "always", "teleRate": "2000", "intensity": "normal"})
        self.assertEqual(out["toasts"], 2)                                 # the suggestion, then "on, with Undo"
        self.assertEqual(out["notice"], "shown")

    def test_what_becomes_known_is_not_new_hardware(self):
        """A new install's first start knows the processor and memory only (pc_info comes seconds later): its next start
        knows the graphics and the disk too. That is not "This PC changed": the settings follow the better-informed
        tier, said as the first start says it, and only when the tier differs. A start that knows less (no pc_info file)
        changes nothing and keeps what was known; real new parts are still followed."""
        out = self.node(r"""
          const r = {};
          r.cmp = [P.sigCompare('8|16|?|?|?|?', '8|16|integrated|0|SSD|pc'), P.sigCompare('8|16|integrated|0|SSD|pc', '8|16|?|?|?|?'),
                   P.sigCompare('8|16|integrated|0|SSD|pc', '8|16|integrated|0|SSD|pc'), P.sigCompare('8|16|?|?|?|?', '8|32|?|?|?|?'),
                   P.sigCompare('8|16|?|?|?|?', '8|32|integrated|0|SSD|pc'), P.sigCompare('A', 'B')];
          ENGINE = { tier: 'full', sig: '8|16|?|?|?|?', facts: [] };          /* the first start: no pc_info yet */
          P.migrate({ language: 'es' }, true);
          await P.run(); await tick();
          r.first = { toasts: toasts.length, starCount: S().starCount };
          ENGINE = { tier: 'balanced', sig: '8|16|integrated|0|SSD|pc', facts: [] };   /* the next: integrated graphics */
          await P.run(); await tick();
          r.second = { says: toasts.map(x => x[0]), starCount: S().starCount, sig: S().pcFit.sig, tier: S().pcFit.tier };
          ENGINE = { tier: 'full', sig: '8|16|?|?|?|?', facts: [] };          /* a start without the pc_info file */
          await P.run(); await tick();
          r.less = { toasts: toasts.length, starCount: S().starCount, sig: S().pcFit.sig, tier: S().pcFit.tier };
          ENGINE = { tier: 'balanced', sig: '8|16|integrated|0|SSD|pc', facts: [] };   /* known again, the same */
          await P.run(); await tick();
          r.same = toasts.length;
          ENGINE = { tier: 'light', sig: '4|16|integrated|0|SSD|pc', facts: [] };      /* really new parts */
          await P.run(); await tick();
          r.changed = toasts.at(-1)[0];
          out(r);
        """, page=True)
        self.assertEqual(out["cmp"], ["refined", "less", "same", "changed", "changed", "changed"])
        self.assertEqual(out["first"], {"toasts": 0, "starCount": 400})                 # Full: as it came
        self.assertEqual(out["second"]["says"], ["StellarHub chose the settings that suit this PC. You can change them in Settings > Performance."])
        self.assertEqual((out["second"]["starCount"], out["second"]["sig"], out["second"]["tier"]), (300, "8|16|integrated|0|SSD|pc", "balanced"))
        self.assertEqual(out["less"], {"toasts": 1, "starCount": 300, "sig": "8|16|integrated|0|SSD|pc", "tier": "balanced"})
        self.assertEqual(out["same"], 1)
        self.assertEqual(out["changed"], "This PC changed, so StellarHub adjusted its settings to suit it.")

    def test_undo_never_takes_back_what_the_user_changed_since(self):
        """The toast's Undo (7 s) put every applied setting back as it was before, also one the user had changed by
        hand in the meantime: that change was lost, and with "Include the ones I changed" it was no longer marked
        as theirs either."""
        out = self.node(r"""
          ENGINE = { tier: 'light', sig: 'A', facts: [] };
          P.migrate({ theme: 'dusk' }, true); await P.run(); await tick();
          P.applyRec({ tier: 'light', toast: true });
          user('starCount', 600);                                         /* changed by hand while the toast is up */
          toasts.at(-1)[1].action.run();                                  /* Undo */
          const one = { starCount: S().starCount, intensity: S().intensity, touched: { ...S().tuneTouched } };
          user('teleRate', '500');
          P.applyRec({ tier: 'light', toast: true, all: true });          /* "Include the ones I changed" */
          user('teleRate', '1000');
          toasts.at(-1)[1].action.run();
          out({ one, two: { teleRate: S().teleRate, starCount: S().starCount, touched: { ...S().tuneTouched } } });
        """, page=True)
        self.assertEqual(out["one"], {"starCount": 600, "intensity": "max", "touched": {"starCount": 1}})
        self.assertEqual(out["two"]["teleRate"], "1000")
        self.assertEqual(out["two"]["starCount"], 600)                    # back to the user's, as before the apply
        self.assertEqual(out["two"]["touched"], {"starCount": 1, "teleRate": 1})

    def test_an_update_on_a_full_pc_says_nothing(self):
        out = self.node(r"""
          ENGINE = { tier: 'full', sig: 'A', facts: [] };
          P.migrate({ theme: 'dusk' }, true);
          await P.run(); await new Promise(r => setTimeout(r, 1600));
          out({ toasts: toasts.length, applied: applied.length });
        """, page=True)
        self.assertEqual(out, {"toasts": 0, "applied": 0})

    def test_reset_goes_back_to_the_recommendation(self):
        out = self.node(r"""
          ENGINE = { tier: 'light', sig: 'A', facts: [] };
          P.migrate({}, true); await P.run(); await tick();
          user('intensity', 'max');
          const factory = [P.factory('intensity'), P.factory('theme'), P.factory('starCount')];
          const back = P.untouch(['intensity']);                          /* Reset this section */
          const cleared = { ...S().tuneTouched };
          back();                                                         /* its Undo */
          const restored = { ...S().tuneTouched };
          /* Reset settings: the file holds only what it keeps */
          Object.keys(S()).forEach(k => delete S()[k]); Object.assign(S(), DEFAULTS);
          P.afterReset();
          const reset = { intensity: S().intensity, lightMode: S().lightMode, autoTune: S().autoTune, fit: S().pcFit.sig, savedAuto: saved.some(x => x[0] === 'set' && x[1].autoTune === true) };
          SH.setSetting('autoTune', false);
          out({ factory, cleared, restored, reset, off: P.factory('intensity') === undefined });
        """, page=True)
        self.assertEqual(out["factory"], ["normal", None, 150])
        self.assertEqual(out["cleared"], {})
        self.assertEqual(out["restored"], {"intensity": 1})
        self.assertEqual(out["reset"], {"intensity": "normal", "lightMode": "always", "autoTune": True, "fit": "A", "savedAuto": True})
        self.assertTrue(out["off"])                                       # off: the way it came is StellarHub's own default


class Wiring(unittest.TestCase):
    def test_settings_marks_only_what_the_user_changes(self):
        sh = read("js", "shell.js")
        self.assertIn("placeSeg(s); userSet(s.dataset.key); applySetting(s.dataset.key, sb.dataset.v);", sh)
        self.assertIn("t.classList.toggle('on'); userSet(t.dataset.key); applySetting(t.dataset.key", sh)
        self.assertIn("if (r) { userSet(r.dataset.key); state.settings[r.dataset.key] = undefined; SH.setSetting(r.dataset.key, +r.value);", sh)
        body = sh[sh.index("function applySetting("):sh.index("function alwaysAdminOn(")]
        self.assertNotIn("userSet", body)                                  # what the code sets is never the user's
        self.assertIn("SH.pcfit.untouch(keys)", sh)
        self.assertIn("if (SH.pcfit) SH.pcfit.afterReset();", sh)
        self.assertIn("SH.pcfit && SH.pcfit.factory(k)", sh)
        self.assertIn("S().preload === false) return;", sh)
        self.assertIn("['perf', SH.t('Performance'), 'benchmark']", sh)
        self.assertIn("const OWN_FILE = new Set(['profiles', 'perf']);", sh)

    def test_every_recommended_setting_has_a_row_and_a_section_reset(self):
        sh, core, fit = read("js", "shell.js"), read("js", "core.js"), read("js", "pcfit.js")
        keys = re.findall(r"(\w+):", re.search(r"full: \{(.*?)\},", fit, re.S).group(1))
        self.assertEqual(len(keys), 11)
        sec = sh[sh.index("const SEC_KEYS = {"):sh.index("const SEC_DEFAULT")]
        for k in keys:
            self.assertRegex(core, r"\b" + k + r":", k)
            self.assertRegex(sh, r"(seg|tog|rng)\('" + k + "'", k)
            self.assertIn("'" + k + "'", sec, k)
        self.assertIn("quality3d: ['high', 'low']", core)
        self.assertIn("tuneTouched: 'o', pcFit: 'o'", core)
        self.assertIn("SH.pcfit.migrate(saved, inApp)", core)

    def test_the_files_are_loaded_and_the_3d_view_follows(self):
        html = read("index.html")
        scripts = re.findall(r'<script src="js/([\w/.-]+)"></script>', html)
        self.assertIn("pcfit.js", scripts)
        self.assertLess(html.index('js/pcfit.js'), html.index("SH.boot();"))
        self.assertIn('href="css/pcfit.css"', html)
        self.assertIn("'pcfit'", re.search(r"const AREAS = \[(.*?)\];", read("js", "i18n.js"), re.S).group(1))
        m3 = read("js", "home", "model3d.js")
        self.assertIn("const pixelRatio = () => softGL || lowQ() ? 1", m3)
        self.assertEqual(m3.count("antialias: !softGL && !lowQ(),"), 3)
        self.assertIn("if (key === 'quality3d') requality();", m3)
        self.assertIn("localStorage.setItem(SOFT_KEY", read("js", "telemetry.js"))

    def test_translations(self):
        with open(os.path.join(UI, "i18n", "es", "pcfit.json"), encoding="utf-8") as fh:
            es = json.load(fh)
        for k in ("pcfit|Light", "pcfit|Balanced", "pcfit|Full", "pcfit|High", "pcfit|Low", "pcfit|On", "pcfit|Off",
                  "{n} cores at {ghz} GHz", "{n} core at {ghz} GHz", "{n} core", "{n} cores"):
            self.assertIn(k, es)
        self.assertEqual(es["pcfit|Light"], "Ligero")
        for lang in LANGS:
            with open(os.path.join(UI, "i18n", lang, "pcfit.json"), encoding="utf-8") as fh:
                d = json.load(fh)
            self.assertEqual(set(d), set(es), lang)
            for k, v in d.items():
                self.assertTrue(v.strip(), (lang, k))
                self.assertEqual(sorted(re.findall(r"\{\w+\}", k)), sorted(re.findall(r"\{\w+\}", v)), (lang, k))


if __name__ == "__main__":
    unittest.main()
