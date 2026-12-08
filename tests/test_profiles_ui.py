"""Profiles in the interface (3.0.0, ui/js/profiles.js), run in Node against the small DOM stand-in of test_ui_dialogs
with the real mini sheet: the top bar button (an icon in Normal, a pill with the name in Gaming or Quiet, before the mode
pill, a real menu button), its popover (three menuitemradio choices, arrows, Esc, the way to Settings), the sounds
(dropdown, toggle_on, toggle_off; a silent result toast with a one-click way back), the confirmation before any app is
closed (also when the engine asks for it), Settings > Profiles (toggles save the "profiles" setting, the app picker,
removing an app) and the palette's actions. Sample mode never reaches the engine; inside the app the job is asked with
ask=true. Plus the places it is registered (controller, sounds, the page) and its CSS (tokens only)."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

from tests.test_ui_dialogs import DOM, read

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JS = os.path.join(ROOT, "stellarhub", "ui", "js")

SETUP = r"""
El.prototype.insertBefore = function (n, ref) { if (n.parentElement) n.remove(); n.parentElement = this; const i = this.children.indexOf(ref);
  this.children.splice(i < 0 ? this.children.length : i, 0, n); return n; };
const toasts = [], went = [], saved = [], engineCalls = [], jobs = [];
const bus = {};
const state = { profile: 'normal', fxPaused: false, profileLite: false, settings: { profiles: undefined } };
const on = (ev, fn) => { (bus[ev] ||= new Set()).add(fn); return () => bus[ev].delete(fn); };
const emit = (ev, d) => (bus[ev] || []).forEach(fn => fn(d));
/* core.js's own 'profile' listener, registered first */
on('profile', d => { state.profile = ['gaming', 'quiet'].includes(d.active) ? d.active : 'normal'; if ('calm' in d) state.fxPaused = !!d.calm;
  if ('lite' in d) state.profileLite = !!d.lite; if (state.profile === 'normal') { state.fxPaused = false; state.profileLite = false; } });
const actions = [];
globalThis.innerWidth = 1280; globalThis.innerHeight = 720;
Object.assign(SH, { has: () => true, $, $$: (s, r) => [...$$(s, r)], anim, EASE, ic, esc, state, on, emit, effInt: () => 'max', motion: () => 1, assemble: noop,
  modal: { open: null }, tc: (c, s, v) => t(s, v), icons: { add: noop }, settingsSections: {}, actions: { add: l => actions.push(...l) },
  go: (m, o) => went.push([m, o || null]), toast: (text, o = {}) => toasts.push({ text, ...o }), fmtBytes: b => Math.round(b / 1048576) + ' MB',
  setSetting: (k, v) => { state.settings[k] = v; saved.push([k, JSON.parse(JSON.stringify(v))]); emit('setting', { key: k, val: v }); } });
SH.sound.claim = noop;
const top = document.body.appendChild(new El('header')); top.className = 'top';
const right = top.appendChild(new El('div')); right.className = 'right';
const modePill = right.appendChild(new El('button')); modePill.setAttribute('id', 'modePill');
if (process.env.IN_APP) {
  SH.inApp = true;   /* what core.js decides inside the app (4.0.0: no longer WebView2's window.chrome.webview) */
  SH.engine = async (mod, fn, ...args) => { engineCalls.push([mod, fn, ...args]); return globalThis.ENGINE[fn](...args); };
  SH.job = async (mod, fn, args, o) => { jobs.push([mod, fn, args]); if (o && o.onProgress) o.onProgress({ kind: 'progress', data: { step: 'power' } }); return globalThis.ENGINE.apply(...args); };
}
if (process.env.PF_Q) globalThis.location = { search: process.env.PF_Q };
eval(require('fs').readFileSync(process.env.MINISHEET_JS, 'utf8'));
eval(require('fs').readFileSync(process.env.PROFILES_JS, 'utf8'));
const pill = $('#pfPill'), pop = $('#pfPop'), sheet = $('.ms-o');
const opts = () => $$('.pf-opt', pop).map(b => [b.dataset.pf, b.getAttribute('aria-checked'), b.getAttribute('role')]);
const ms = () => ({ on: sheet.classList.contains('on'), id: $('.ms').dataset.ms, title: ($('#msTitle') || {}).textContent, sub: ($('.ms-sub') || {}).textContent,
  acts: $$('[data-ms-act]').map(b => b.textContent), text: ($('.ms-b') || {}).textContent });
const settle = () => tick(30);
"""


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class ProfilesUI(unittest.TestCase):
    def run_js(self, code, in_app=False, q=None):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        src = os.path.join(d, "t.js")
        with open(src, "w", encoding="utf-8") as fh:
            fh.write(DOM + SETUP + "(async () => {\n" + code + "\n})().catch(e => { console.log(String(e && e.stack || e)); process.exit(3); });")
        env = dict(os.environ, MINISHEET_JS=os.path.join(JS, "minisheet.js"), PROFILES_JS=os.path.join(JS, "profiles.js"))
        env.pop("IN_APP", None)
        if in_app:
            env["IN_APP"] = "1"
        if q:
            env["PF_Q"] = q
        r = subprocess.run(["node", src], capture_output=True, text=True, encoding="utf-8", timeout=60, env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return json.loads(r.stdout)

    def test_the_button_follows_the_profile(self):
        out = self.run_js(r"""
          const a = { idx: right.children.indexOf(pill), mode: right.children.indexOf(modePill), cls: pill.className, label: pill.getAttribute('aria-label'),
            title: pill.title, pop: pill.getAttribute('aria-haspopup'), exp: pill.getAttribute('aria-expanded'), tag: pill.tagName, name: $('.pf-n', pill).textContent };
          emit('profile', { active: 'gaming', calm: true, lite: false });
          const b = { cls: pill.className, label: pill.getAttribute('aria-label'), name: $('.pf-n', pill).textContent, calm: state.fxPaused };
          emit('profile', { active: 'quiet', calm: false, lite: true });
          const c = { label: pill.getAttribute('aria-label'), lite: state.profileLite };
          emit('profile', { active: 'normal' });
          out({ a, b, c, d: { cls: pill.className, calm: state.fxPaused } });
        """)
        a = out["a"]
        self.assertEqual(a["idx"] + 1, a["mode"])                       # left of the mode pill
        self.assertEqual((a["tag"], a["pop"], a["exp"]), ("BUTTON", "menu", "false"))
        self.assertEqual((a["label"], a["title"]), ("Profile: Normal", "Profile: Normal"))
        self.assertNotIn("on", a["cls"].split())
        self.assertIn("on", out["b"]["cls"].split())
        self.assertEqual((out["b"]["label"], out["b"]["name"], out["b"]["calm"]), ("Profile: Gaming", "Gaming", True))
        self.assertEqual((out["c"]["label"], out["c"]["lite"]), ("Profile: Quiet", True))
        self.assertNotIn("on", out["d"]["cls"].split())
        self.assertFalse(out["d"]["calm"])

    def test_the_popover_opens_moves_and_closes(self):
        out = self.run_js(r"""
          pill.click(); await settle();
          const a = { on: pop.classList.contains('on'), exp: pill.getAttribute('aria-expanded'), role: pop.getAttribute('role'), opts: opts(),
            focus: document.activeElement.dataset.pf, link: !!$('[data-pf-set]', pop), sounds: sounds.slice() };
          key('ArrowDown'); const f1 = document.activeElement.dataset.pf; key('ArrowUp'); key('ArrowUp'); const f2 = document.activeElement.dataset.pfSet !== undefined;
          sounds.length = 0;
          const e = key('Escape');
          const b = { on: pop.classList.contains('on'), exp: pill.getAttribute('aria-expanded'), stopped: e.defaultPrevented, sounds: sounds.slice(), back: document.activeElement === pill };
          pill.click(); $('[data-pf-set]', pop).click();
          out({ a, f1, f2, b, went, after: pop.classList.contains('on') });
        """)
        a = out["a"]
        self.assertTrue(a["on"])
        self.assertEqual((a["exp"], a["role"]), ("true", "menu"))
        self.assertEqual(a["opts"], [["normal", "true", "menuitemradio"], ["gaming", "false", "menuitemradio"], ["quiet", "false", "menuitemradio"]])
        self.assertEqual(a["focus"], "normal")                          # the current one has the focus
        self.assertTrue(a["link"])
        self.assertEqual(a["sounds"], ["dropdown"])
        self.assertEqual(out["f1"], "gaming")
        self.assertTrue(out["f2"])                                      # wraps to "Change what profiles do"
        self.assertFalse(out["b"]["on"])
        self.assertEqual(out["b"]["exp"], "false")
        self.assertTrue(out["b"]["stopped"])
        self.assertEqual(out["b"]["sounds"], [])                        # closes silently
        self.assertTrue(out["b"]["back"])                               # the focus goes back to the button
        self.assertEqual(out["went"], [["settings", {"section": "profiles"}]])
        self.assertFalse(out["after"])

    def test_gaming_on_and_one_click_back(self):
        out = self.run_js(r"""
          pill.click(); await settle(); sounds.length = 0;
          $('[data-pf="gaming"]', pop).click(); await tick(60);
          const busy = pill.classList.contains('busy');
          await tick(1200);
          const a = { profile: state.profile, calm: state.fxPaused, sounds: sounds.slice(), toast: toasts[0], pop: pop.classList.contains('on'), busy };
          sounds.length = 0;
          toasts[0].action.run(); await tick(600);
          out({ a, b: { profile: state.profile, sounds: sounds.slice(), toast: toasts[1] } });
        """)
        a = out["a"]
        self.assertEqual((a["profile"], a["calm"]), ("gaming", True))
        self.assertEqual(a["sounds"], ["toggle_on"])
        self.assertTrue(a["busy"])
        self.assertFalse(a["pop"])
        self.assertEqual(a["toast"]["text"], "Gaming profile on")
        self.assertTrue(a["toast"]["silent"])                           # the control already spoke
        self.assertEqual(a["toast"]["action"]["label"], "Undo")
        self.assertEqual(out["b"]["profile"], "normal")
        self.assertEqual(out["b"]["sounds"], ["toggle_off"])
        self.assertEqual(out["b"]["toast"]["text"], "Back to normal. Everything is as it was.")
        self.assertNotIn("action", {k for k, v in out["b"]["toast"].items() if v})

    def test_asks_before_any_app_is_closed(self):
        out = self.run_js(r"""
          state.settings.profiles = { gaming: { apps: [{ exe: 'Discord.exe', name: 'Discord' }, { exe: 'Notes.exe', name: 'Notes' }] } };
          pill.click(); await settle(); sounds.length = 0;
          $('[data-pf="gaming"]', pop).click(); await settle();
          const a = { ...ms(), profile: state.profile, pop: pop.classList.contains('on'), sounds: sounds.slice() };
          $('[data-ms-act="0"]').click(); await settle();                 /* Cancel */
          const b = { on: ms().on, profile: state.profile };
          SH.profiles.choose('gaming'); await settle();
          sounds.length = 0;
          $('[data-ms-act="1"]').click(); await tick(1700);               /* Close them and switch */
          out({ a, b, c: { profile: state.profile, sounds: sounds.slice(), toast: toasts[0] && toasts[0].text } });
        """)
        a = out["a"]
        self.assertEqual((a["on"], a["id"], a["title"], a["sub"]), (True, "pf-ask", "Switch to the Gaming profile", "1 app will close"))
        self.assertIn("Discord", a["text"])
        self.assertNotIn("Notes", a["text"])                            # not running: nothing to close
        self.assertIn("They open again when you go back to Normal.", a["text"])
        self.assertEqual(a["acts"], ["Cancel", "Close them and switch"])
        self.assertEqual(a["profile"], "normal")                        # nothing changed yet
        self.assertFalse(a["pop"])
        self.assertNotIn("toggle_on", a["sounds"])
        self.assertEqual(out["b"], {"on": False, "profile": "normal"})
        self.assertEqual(out["c"]["profile"], "gaming")
        self.assertIn("toggle_on", out["c"]["sounds"])
        self.assertEqual(out["c"]["toast"], "Gaming profile on · 1 app closed")

    def test_inside_the_app_the_engine_decides(self):
        out = self.run_js(r"""
          let asked = true;
          globalThis.ENGINE = {
            state: (ask) => ({ active: state.profile, calm: false, lite: false, src: 'dc', closes: ask ? { gaming: asked ? [] : ['Discord'], quiet: [] } : undefined }),
            apply: (name, ask) => {
              if (ask && name === 'gaming' && asked) { asked = false; setTimeout(() => emit('opensheet', { kind: 'profile:gaming' }), 5); return { ok: true, asked: true, active: 'normal' }; }
              return { ok: true, active: name, steps: [{ k: 'power', st: 'skip', why: 'plan' }], closed: 1, refused: ['Word'], tray: ['Discord'] };
            },
          };
          emit('boot'); await settle();
          pill.click(); await settle();
          const bat = $('.pf-bat', pop) ? $('.pf-bat', pop).textContent : null;
          $('[data-pf="gaming"]', pop).click(); await tick(60);
          const a = { jobs: jobs.slice(), sheet: ms().on, sub: ms().sub, profile: state.profile };
          $('[data-ms-act="1"]').click(); await settle();
          out({ bat, a, jobs, profile: state.profile, toast: toasts[toasts.length - 1], calls: engineCalls.map(c => c.slice(1)) });
        """, in_app=True)
        self.assertEqual(out["bat"], "On battery, best performance drains it faster.")
        self.assertEqual(out["a"]["jobs"], [["profiles", "apply", ["gaming", True]]])   # the engine is asked first
        self.assertTrue(out["a"]["sheet"])                              # it said "ask": the confirmation opened
        self.assertEqual(out["a"]["profile"], "normal")
        self.assertEqual(out["jobs"][-1], ["profiles", "apply", ["gaming", False]])     # confirmed
        self.assertEqual(out["profile"], "gaming")
        self.assertEqual(out["toast"]["kind"], "warning")               # partly: an app refused
        self.assertEqual(out["toast"]["text"], "Gaming profile on · 1 app closed · Discord is still open in the tray. · Your power plan decides the power mode. · "
                                               "Word didn’t close: it may have unsaved work.")
        self.assertIn(["state", False, True], out["calls"])             # at start: the profile on, and the left-over note

    def test_settings_section_saves_the_profiles(self):
        out = self.run_js(r"""
          const sec = document.body.appendChild(new El('div')); sec.className = 'sec';
          sec.innerHTML = SH.settingsSections.profiles.html(); SH.settingsSections.profiles.mount(sec);
          const a = { cards: $$('[data-pf-card]', sec).map(c => c.dataset.pfCard), togs: $$('[data-pf-tog]', sec).map(x => [x.dataset.pfTog, x.getAttribute('aria-checked')]),
            reopen: !!$('[data-pf-tog="gaming:reopen"]', sec), title: $('h3', sec).textContent };
          $('[data-pf-tog="gaming:mute"]', sec).click();
          $('[data-pf-tog="quiet:power"]', sec).click();
          $('[data-pf-add="gaming"]', sec).click(); await settle();
          const pick = { ...ms(), rows: $$('.pf-cand').map(b => b.dataset.exe) };
          $('.pf-cand[data-exe="Discord.exe"]').click();
          const checked = $('.pf-cand[data-exe="Discord.exe"]').getAttribute('aria-checked');
          $('[data-ms-act="1"]').click(); await settle();                 /* Done */
          const b = { apps: $$('.pf-app', sec).map(x => x.textContent), reopen: $('[data-pf-tog="gaming:reopen"]', sec).getAttribute('aria-checked') };
          $('[data-pf-rm="gaming"]', sec).click();
          out({ a, pick, checked, b, last: state.settings.profiles, saved: saved.length, apps: $$('.pf-app', sec).length, sounds });
        """)
        a = out["a"]
        self.assertEqual(a["title"], "Profiles")
        self.assertEqual(a["cards"], ["gaming", "quiet"])
        self.assertEqual(a["togs"], [["gaming:power", "true"], ["gaming:mute", "true"], ["gaming:gameMode", "true"], ["gaming:calm", "true"],
                                     ["quiet:power", "true"], ["quiet:lite", "true"], ["quiet:mute", "false"], ["quiet:calm", "false"]])
        self.assertFalse(a["reopen"])                                   # shown once there are apps to close
        self.assertEqual((out["pick"]["id"], out["pick"]["title"]), ("pf-pick", "Add an app"))
        self.assertIn("Discord.exe", out["pick"]["rows"])
        self.assertEqual(out["checked"], "true")
        self.assertEqual(out["b"]["apps"], ["Discord"])
        self.assertEqual(out["b"]["reopen"], "true")                    # "Open them again afterwards": on by default
        last = out["last"]
        self.assertFalse(last["gaming"]["mute"])
        self.assertEqual(last["quiet"]["power"], "keep")
        self.assertEqual(last["gaming"]["apps"], [])                    # removed again
        self.assertEqual(out["apps"], 0)
        self.assertIn("delete", out["sounds"])

    def test_palette_actions(self):
        out = self.run_js(r"""
          const a = actions.map(x => [x.t, x.when()]);
          emit('profile', { active: 'gaming' });
          const b = actions.map(x => x.when());
          sounds.length = 0;
          actions[2].run(); await tick(700);
          out({ a, b, profile: state.profile, sounds });
        """, q="?pf=gaming")
        self.assertEqual(out["a"], [["Switch to the Gaming profile", True], ["Switch to the Quiet profile", True], ["Back to the Normal profile", False]])
        self.assertEqual(out["b"], [False, True, True])
        self.assertEqual(out["profile"], "normal")
        self.assertEqual(out["sounds"], ["toggle_off"])

    def test_gaming_to_quiet_shows_its_steps(self):
        out = self.run_js(r"""
          emit('boot'); await settle();
          pill.click(); await settle();
          $('[data-pf="quiet"]', pop).click(); await tick(60);
          const step = $('.pf-opt.run small', pop) ? $('.pf-opt.run small', pop).textContent : null;
          await tick(900);
          out({ step, profile: state.profile, lite: state.profileLite, calm: state.fxPaused });
        """, q="?pf=gaming")
        self.assertEqual(out["step"], "Putting everything back…")      # through Normal first
        self.assertEqual((out["profile"], out["lite"], out["calm"]), ("quiet", True, False))

    def test_registered_with_the_controller_the_sounds_and_the_page(self):
        g, snd, html = read("js", "gamepad.js"), read("js", "sounds.js"), read("index.html")
        for pat in (r"const OVERLAYS = \[(.*?)\];", r"const MODALS = \[(.*?)\];"):
            self.assertIn("'.pf-pop.on'", re.search(pat, g).group(1))
        for name in ("ROWS", "ROW_ACTS"):
            self.assertIn("'.pf-opt'", re.search(r"const " + name + r" = \[(.*?)\]\.join", snd, re.S).group(1))
        scripts = re.findall(r'<script src="js/([\w/.-]+)"></script>', html)
        self.assertLess(scripts.index("minisheet.js"), scripts.index("profiles.js"))
        self.assertLess(scripts.index("profiles.js"), scripts.index("gamepad.js"))
        self.assertIn('<link rel="stylesheet" href="css/profiles.css">', html)
        css = re.sub(r"/\*.*?\*/", "", read("css", "profiles.css"), flags=re.S)
        self.assertNotRegex(css, r"#[0-9a-fA-F]{3,8}\b|rgba?\(|hsla?\(|backdrop-filter")   # tokens only: light and dark
        self.assertIn("@media (max-width:1099px)", css)                 # compact: an icon with a dot
        tray = read("js", "tray-panel.js")
        self.assertIn("['profile', 'pfgame', t('Gaming profile'), '<span class=\"toggle\" id=\"pfTog\"><i></i></span>']", tray)
        self.assertIn("SH.call('engine_job', 'profiles', 'apply', [on ? 'normal' : 'gaming', true])", tray)

    def test_russian_names_fit_the_pill(self):
        with open(os.path.join(ROOT, "stellarhub", "ui", "i18n", "ru", "profiles.json"), encoding="utf-8") as fh:
            ru = json.load(fh)
        self.assertEqual((ru["profiles|Normal"], ru["profiles|Gaming"], ru["profiles|Quiet"]), ("Обычный", "Игровой", "Тихий"))
        self.assertTrue(all(len(v) <= 12 for v in (ru["profiles|Normal"], ru["profiles|Gaming"], ru["profiles|Quiet"])))


if __name__ == "__main__":
    unittest.main()
