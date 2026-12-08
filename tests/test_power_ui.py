"""Shutting down and restarting, the interface (3.4.0, ui/js/power.js): the countdown sheet (Cancel is the button with the
focus; Postpone and Do it now reach the engine), "Restart needed" with Later focused (a notice that opens while the user
types must not restart the PC on Enter), and "Shut down or restart at a time". Run in Node against the DOM stand-in of
test_ui_dialogs, with the real mini sheet and a recorded engine."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

from tests.test_ui_dialogs import DOM

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SETUP = r"""
const calls = [], toasts = [], handlers = {};
globalThis.chrome = { webview: {} };
globalThis.requestAnimationFrame = f => setTimeout(f, 0);
let status = { plan: null, count: null, needed: null, notice: null, now: Date.now() / 1000 };
Object.assign(SH, { $, $$, anim, EASE, ic, esc, assemble: noop, effInt: () => 'max', motion: () => 1, go: noop, modal: { open: null },
  i18n: { locale: 'en-US' }, placeSeg: noop, actions: { list: [], add(l) { this.list.push(...l); } },
  toast: (x, o) => toasts.push(x), on: (ev, fn) => (handlers[ev] ||= []).push(fn), emit: (ev, d) => (handlers[ev] || []).forEach(f => f(d)),
  engine: async (mod, fn, ...a) => { calls.push([mod, fn, ...a]); if (fn === 'schedule') status.plan = { what: a[0], at: Date.now() / 1000 + 1800, repeat: 'once' }; return { ...status, now: Date.now() / 1000 }; } });
SH.sound.claim = noop;
SH.inApp = true;
eval(require('fs').readFileSync(process.env.MINISHEET_JS, 'utf8'));
eval(require('fs').readFileSync(process.env.POWER_JS, 'utf8'));
const box = $('.ms');
const sheet = () => ({ id: box.dataset.ms, title: ($('#msTitle', box) || {}).textContent, acts: $$('[data-ms-act]', box).map(b => b.textContent),
  pri: ($('.ms-f .btn.pri', box) || {}).textContent, focus: document.activeElement && document.activeElement.textContent });
const act = label => $$('[data-ms-act]', box).find(b => b.textContent === label).click();
"""


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class PowerUI(unittest.TestCase):
    def run_js(self, code):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        src = os.path.join(d, "t.js")
        with open(src, "w", encoding="utf-8") as fh:
            fh.write(DOM + SETUP + "(async () => {\n" + code + "\n})().catch(e => { console.log(String(e && e.stack || e)); process.exit(3); });")
        js = os.path.join(ROOT, "stellarhub", "ui", "js")
        env = dict(os.environ, MINISHEET_JS=os.path.join(js, "minisheet.js"), POWER_JS=os.path.join(js, "power.js"))
        r = subprocess.run(["node", src], capture_output=True, text=True, encoding="utf-8", timeout=60, env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return json.loads(r.stdout)

    def test_countdown_cancel_is_focused_and_each_button_reaches_the_engine(self):
        out = self.run_js(r"""
          SH.emit('powerctl', { kind: 'count', what: 'off', at: Date.now() / 1000 + 290, source: 'plan', plan: true, postpone: true });
          await tick(90);
          const a = { ...sheet(), left: $('.pw-n', box).textContent };
          act('Postpone 10 min'); await tick(5);
          SH.emit('powerctl', { kind: 'count', what: 'restart', at: Date.now() / 1000 + 60, source: 'routine', name: 'Night', postpone: true });
          await tick(5);
          const b = sheet();
          act('Cancel'); await tick(5);
          SH.emit('powerctl', { kind: 'count', what: 'restart', at: Date.now() / 1000 + 60, source: 'drivers', name: 'Drivers', postpone: true });
          await tick(5); act('Restart now'); await tick(5);
          SH.emit('powerctl', { kind: 'count', what: 'sleep', at: Date.now() / 1000 + 60, source: 'routine', postpone: true });
          await tick(5); SH.emit('powerctl', { kind: 'clear' }); await tick(5);
          out({ a, b, calls: calls.filter(c => c[1] !== 'status'), closed: !$('.ms-o').classList.contains('on') });
        """)
        a = out["a"]
        self.assertEqual((a["id"], a["title"]), ("power", "The PC will shut down"))
        self.assertEqual(a["acts"], ["Shut down now", "Postpone 10 min", "Cancel"])
        self.assertEqual((a["pri"], a["focus"]), ("Cancel", "Cancel"))      # Enter cancels, never shuts down
        self.assertRegex(a["left"], r"^4:[45]\d$")
        self.assertEqual(out["b"]["title"], "The PC will restart")
        self.assertEqual(out["calls"], [["powerctl", "postpone", 10], ["powerctl", "cancel", "count"], ["powerctl", "act_now"]])
        self.assertTrue(out["closed"])                                        # the engine's 'clear' closes it

    def test_restart_needed_later_is_focused(self):
        out = self.run_js(r"""
          SH.emit('powerctl', { kind: 'stopped', label: 'Some App' }); await tick(90);
          const a = { ...sheet(), text: $('.ms-b', box).textContent };
          act('Later'); await tick(5);
          SH.power.restartPrompt({ source: 'drivers' }); await tick(90);
          const b = { ...sheet(), text: $('.ms-b', box).textContent };
          act('Restart now'); await tick(5);
          out({ a, b, calls: calls.filter(c => c[1] !== 'status') });
        """)
        a, b = out["a"], out["b"]
        self.assertEqual((a["id"], a["title"], a["pri"], a["focus"]), ("restart", "Restart needed", "Later", "Later"))
        self.assertIn("StellarHub stopped it", a["text"])
        self.assertIn("never restarts the PC by itself", b["text"])
        self.assertIn("outside your active hours", b["text"])
        self.assertEqual(out["calls"], [["powerctl", "dismiss"], ["powerctl", "restart_now"]])

    def test_schedule_at_a_time_and_in_minutes(self):
        out = self.run_js(r"""
          const btn = document.createElement('button'); document.body.appendChild(btn);
          SH.power.button(btn); await tick(5);
          const before = btn.textContent;
          btn.click(); await tick(90);
          const a = sheet();
          $('#pwTime', box).value = '23:00';   /* (the stand-in DOM has no value from the attribute) */
          act('Schedule'); await tick(5);
          const after = btn.textContent;
          SH.power.openPlan(); await tick(90);
          const b = sheet();
          $$('.seg[data-pw="what"] button', box).find(x => x.dataset.v === 'restart').click();
          $$('.seg[data-pw="mode"] button', box).find(x => x.dataset.v === 'in').click();
          $('#pwMins', box).value = '45';
          act('Change it'); await tick(5);
          const palette = SH.actions.list.map(x => x.t);
          out({ before, after, a, b, palette, calls: calls.filter(c => c[1] !== 'status') });
        """)
        self.assertEqual(out["before"], "Shut down or restart at a time")
        self.assertEqual(out["a"]["acts"], ["Schedule"])
        self.assertTrue(out["after"].startswith("Shuts down at "))
        self.assertEqual(out["b"]["acts"], ["Cancel it", "Change it"])
        self.assertEqual(out["calls"], [["powerctl", "schedule", "off", "at", "23:00", "once"],
                                        ["powerctl", "schedule", "restart", "in", 45, "once"]])
        self.assertIn("Shut down or restart the PC at a time", out["palette"])


if __name__ == "__main__":
    unittest.main()
