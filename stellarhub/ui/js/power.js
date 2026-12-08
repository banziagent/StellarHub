/* StellarHub · shutting down and restarting the PC (3.4.0; issue #35, Discussion #39). The engine decides and keeps time
   (engine/powerctl.py); here, everything the user sees of it, in the mini sheet (SH.minisheet):
   - the countdown before a shutdown, restart or sleep the user set up (a time chosen here, a routine's power step or "When
     it finishes", the driver page's Restart in 1 minute): the time left, Postpone 10 min, Cancel (the focused button) and
     Do it now. The engine brings the window up for it (SH.emit('opensheet', { kind: 'power' })) and sends a Windows
     notification; closing the sheet doesn't stop it (the tray menu and Scheduled Tasks' button still cancel it).
   - "Restart needed" with [Later] (focused: a notice that opens while the user types must not restart the PC on Enter) and
     [Restart now]: after something StellarHub installed asks for a restart (SH.power.restartPrompt(), from the module's own
     done panel), or when the engine stopped a restart an installer started by itself (SH.emit('powerctl', { kind: 'stopped' })).
   - "Shut down or restart at a time" (Discussion #39): Scheduled Tasks' header button and the command palette open its
     sheet: Shut down / Restart / Sleep, at a time or in N minutes, once or every day; while one is pending the button says
     when and the sheet offers to cancel it.
   Engine events: SH.emit('powerctl', { kind: 'state' | 'count' | 'clear' | 'stopped' | 'needed' | 'missed', ... }).
   Outside the app (sample mode) the engine is imitated; ?power=count | restart | stopped | plan opens a sheet by itself. */
'use strict';
(() => {
const { $, $$, esc, ic } = SH;
const t = SH.t;
const IN_APP = !!SH.inApp;
let S = { plan: null, count: null, needed: null, notice: null };
let skew = 0;           /* engine clock - this page's clock, in s */
let cdH = null, cdTimer = 0;
const listeners = new Set();

/* ---------- sample mode: the engine imitated, so every sheet can be seen in a browser ---------- */
const sim = { plan: null, count: null, needed: null, notice: null };
function simCall(fn, a) {
  const now = Date.now() / 1000;
  if (fn === 'schedule') {
    const [what, mode, value, repeat] = a;
    let at;
    if (mode === 'in') at = now + (+value || 1) * 60;
    else { const [h, m] = String(value).split(':').map(Number); const d = new Date(); d.setHours(h, m, 0, 0); if (d.getTime() / 1000 <= now + 30) d.setDate(d.getDate() + 1); at = d.getTime() / 1000; }
    sim.plan = { what, at, repeat: mode === 'at' && repeat === 'daily' ? 'daily' : 'once', time: mode === 'at' ? value : null };
  } else if (fn === 'cancel') { if (a[0] === 'plan') sim.plan = null; sim.count = null; }
  else if (fn === 'postpone') { if (sim.count) sim.count.at = now + 600; }
  else if (fn === 'dismiss' || fn === 'restart_now') { sim.needed = null; sim.notice = null; }
  return { ...sim, now };
}
const call = (fn, ...a) => IN_APP ? SH.engine('powerctl', fn, ...a) : Promise.resolve(simCall(fn, a));

function take(st) {
  if (!st || typeof st !== 'object') return;
  if ('now' in st) skew = st.now - Date.now() / 1000;
  for (const k of ['plan', 'count', 'needed', 'notice']) if (k in st) S[k] = st[k];
  listeners.forEach(fn => { try { fn(S); } catch (e) { console.error(e); } });
}
async function refresh() { try { take(await call('status')); } catch (e) { console.error(e); } return S; }
const nowS = () => Date.now() / 1000 + skew;

/* ---------- texts ---------- */
function clock(at) { return new Date(at * 1000).toLocaleTimeString(SH.i18n.locale, { hour: '2-digit', minute: '2-digit' }); }
function left(s) {
  s = Math.max(0, Math.round(s));
  const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), sec = s % 60;
  return h ? `${h}:${String(m).padStart(2, '0')}:${String(sec).padStart(2, '0')}` : `${m}:${String(sec).padStart(2, '0')}`;
}
const TITLE = { off: () => t('The PC will shut down'), restart: () => t('The PC will restart'), sleep: () => t('The PC will go to sleep') };
const NOW = { off: () => t('Shut down now'), restart: () => t('Restart now'), sleep: () => t('Sleep now') };
function planLine(p) {
  if (!p) return '';
  const time = clock(p.at);
  if (p.repeat === 'daily') return p.what === 'off' ? t('Shuts down every day at {time}', { time }) : p.what === 'restart' ? t('Restarts every day at {time}', { time }) : t('Sleeps every day at {time}', { time });
  return p.what === 'off' ? t('Shuts down at {time}', { time }) : p.what === 'restart' ? t('Restarts at {time}', { time }) : t('Sleeps at {time}', { time });
}
function subOf(c) {
  if (c.plan || c.source === 'plan') return t('You scheduled it in Scheduled Tasks.');
  if (c.source === 'routine') return c.name ? t('Routine: {name}', { name: c.name }) : t('A routine of Scheduled Tasks');
  return c.name || '';
}

/* ---------- the countdown ---------- */
function stopTick() { clearInterval(cdTimer); cdTimer = 0; }
function openCount(c) {
  if (!c) return;
  const acts = [{ label: NOW[c.what](), ghost: true, run: () => call('act_now').then(() => refresh(), err) }];
  if (c.postpone !== false) acts.push({ label: t('Postpone 10 min'), icon: 'clock', run: () => call('postpone', 10).then(take, err) });
  acts.push({ label: t('Cancel'), pri: true, run: () => call('cancel', 'count').then(st => { take(st); SH.toast(c.plan && S.plan ? t('Cancelled for today.') : t('Cancelled.')); }, err) });
  const paint = body => {
    const s = c.at - nowS();
    body.innerHTML = `<div class="pw-cd" role="timer" aria-live="off"><b class="pw-n">${left(s)}</b></div>
      ${c.busy ? `<p class="ms-p pw-busy">${ic('clock')}${esc(t('StellarHub is still installing something: it waits for it to finish.'))}</p>` : ''}
      <p class="ms-p">${esc(c.what === 'sleep' ? t('Open programs stay as they are.') : t('Save your work. Programs are asked to close; one with unsaved work can still stop it.'))}</p>`;
  };
  cdH = SH.minisheet.open({ id: 'power', icon: 'power', title: TITLE[c.what](), sub: subOf(c), body: paint, actions: acts,
    onClose: () => { stopTick(); cdH = null; } });
  stopTick();
  cdTimer = setInterval(() => {
    if (!cdH || !cdH.open) { stopTick(); return; }
    const n = $('.pw-n', cdH.el); if (n) n.textContent = left(c.at - nowS());
  }, 1000);
}
function err(e) { SH.toast(t('It did not work: {msg}', { msg: (e && e.message) || '' }), { kind: 'error' }); }

/* ---------- "Restart needed" ---------- */
function restartPrompt(o = {}) {
  const stopped = o.stopped || (S.notice && !o.source);
  const lines = stopped
    ? [t('An installer tried to restart the PC while StellarHub was installing. StellarHub stopped it so you don’t lose your work.'), t('Restart when it suits you to finish the installation.')]
    : [t('What you installed finishes after a restart. StellarHub never restarts the PC by itself.')];
  if (!stopped && o.source === 'drivers') lines.push(t('If you don’t restart, Windows may do it by itself outside your active hours.'));
  SH.minisheet.open({ id: 'restart', icon: stopped ? 'alert' : 'power', title: t('Restart needed'),
    body(el) { el.innerHTML = lines.map(x => `<p class="ms-p">${esc(x)}</p>`).join(''); },
    actions: [{ label: t('Restart now'), icon: 'power', run: () => call('restart_now').catch(err) },
      { label: t('Later'), pri: true, run: () => call('dismiss').then(() => refresh(), () => {}) }] });
}

/* ---------- "Shut down or restart at a time" ---------- */
function openPlan() {
  const p = S.plan;
  const f = { what: (p && p.what) || 'off', mode: 'at', time: (p && p.time) || '23:00', mins: 30, repeat: (p && p.repeat) || 'once' };
  const seg = (key, list, val) => `<div class="seg" data-pw="${key}"><span class="ind"></span>${list.map(([v, n]) => `<button data-v="${v}"${String(val) === String(v) ? ' class="on"' : ''}>${esc(n)}</button>`).join('')}</div>`;
  const body = el => {
    el.innerHTML = `${p ? `<div class="pw-now">${ic('clock')}<b>${esc(planLine(p))}</b></div>` : ''}
      <div class="pw-f"><span class="pw-l">${esc(t('Action'))}</span>${seg('what', [['off', t('Shut down')], ['restart', t('Restart')], ['sleep', t('Sleep')]], f.what)}</div>
      <div class="pw-f"><span class="pw-l">${esc(t('When'))}</span>${seg('mode', [['at', t('At a time')], ['in', t('In a few minutes')]], f.mode)}</div>
      <div class="pw-f pw-at"><span class="pw-l">${esc(t('Time'))}</span><input type="time" class="field" id="pwTime" value="${esc(f.time)}" aria-label="${esc(t('Time'))}"></div>
      <div class="pw-f pw-in" hidden><span class="pw-l">${esc(t('In'))}</span><label class="field pw-mins"><input type="number" id="pwMins" min="1" max="1440" value="${f.mins}" aria-label="${esc(t('Minutes'))}"><em>min</em></label></div>
      <div class="pw-f pw-rep"><span class="pw-l">${esc(t('Repeat'))}</span>${seg('repeat', [['once', t('Only once')], ['daily', t('Every day')]], f.repeat)}</div>
      <p class="ms-p pw-note">${esc(t('5 minutes before, StellarHub shows a countdown where you can postpone or cancel it.'))} ${esc(t('If you quit StellarHub, Windows does it in its place at that time, closing programs without asking. Sleep only happens while StellarHub is open.'))}</p>`;
    const sync = () => { $('.pw-at', el).hidden = f.mode !== 'at'; $('.pw-in', el).hidden = f.mode !== 'in'; $('.pw-rep', el).hidden = f.mode !== 'at'; };
    sync();
    el.addEventListener('click', e => {
      const b = e.target.closest('.seg button'); if (!b) return;
      const s = b.parentElement; if (b.classList.contains('on')) return;
      $$('button', s).forEach(x => x.classList.toggle('on', x === b)); if (SH.placeSeg) SH.placeSeg(s);
      f[s.dataset.pw] = b.dataset.v; sync();
    });
    requestAnimationFrame(() => $$('.seg', el).forEach(s => SH.placeSeg && SH.placeSeg(s, true)));
  };
  const save = h => {
    const el = h.el;
    const time = ($('#pwTime', el) || {}).value || '', mins = +(($('#pwMins', el) || {}).value || 0);
    if (f.mode === 'at' && !/^\d{1,2}:\d{2}$/.test(time)) { SH.toast(t('Choose a time.'), { kind: 'warning' }); return; }
    if (f.mode === 'in' && !(mins >= 1 && mins <= 1440)) { SH.toast(t('Choose between 1 and 1440 minutes.'), { kind: 'warning' }); return; }
    call('schedule', f.what, f.mode, f.mode === 'at' ? time : mins, f.repeat).then(st => {
      take(st); h.close();
      SH.toast(planLine(S.plan) + '.', { kind: 'success' });
    }, err);
  };
  const acts = [{ label: p ? t('Change it') : t('Schedule'), pri: true, keep: true, run: save }];
  if (p) acts.unshift({ label: t('Cancel it'), ghost: true, run: () => call('cancel', 'plan').then(st => { take(st); SH.toast(t('Cancelled.')); }, err) });
  SH.minisheet.open({ id: 'powerplan', icon: 'power', title: t('Shut down or restart at a time'), body, actions: acts });
}

/* Scheduled Tasks' header button: says when while something is pending */
function button(el) {
  if (!el) return;
  const paint = () => {
    const p = S.plan;
    el.classList.toggle('on', !!p);
    el.innerHTML = `${ic('power')}<span>${esc(p ? planLine(p) : t('Shut down or restart at a time'))}</span>`;
    el.title = p ? t('Change or cancel it') : t('Shut down, restart or sleep the PC at a time you choose');
  };
  paint();
  listeners.add(() => { if (el.isConnected) paint(); });
  el.addEventListener('click', openPlan);
  refresh();
}

/* ---------- the engine's events ---------- */
SH.on('powerctl', d => {
  if (!d) return;
  if (d.kind === 'state') take(d);
  else if (d.kind === 'count') { S.count = d; openCount(d); }
  else if (d.kind === 'clear') { S.count = null; if (cdH && cdH.open) cdH.close(); }
  else if (d.kind === 'stopped') { S.notice = { at: nowS(), label: d.label }; restartPrompt({ stopped: true }); }
  else if (d.kind === 'needed') { S.needed = { source: d.source }; }
  else if (d.kind === 'missed') refresh();
});
SH.on('opensheet', d => {
  if (!d) return;
  if (d.kind === 'power') refresh().then(() => { if (S.count) openCount(S.count); });
  else if (d.kind === 'restart') refresh().then(() => restartPrompt({ stopped: !!S.notice }));
  else if (d.kind === 'powerplan') refresh().then(openPlan);
});

SH.power = { restartPrompt, openPlan, button, refresh, get state() { return S; } };
SH.actions && SH.actions.add && SH.actions.add([
  { t: t('Shut down or restart the PC at a time'), run: () => refresh().then(openPlan), ic: 'power', cap: 'power' },
]);

/* a page reloaded (language change) while a countdown runs: it shows again */
/* 4.0.0: 'power' is not a key of caps.py (engine/powerctl.py is Windows' for now): SH.has says yes on Windows only */
if (IN_APP) setTimeout(() => SH.capsReady.then(() => { if (SH.has('power')) refresh().then(() => { if (S.count) openCount(S.count); }); }), 800);
else {
  const q = (() => { try { return new URLSearchParams(location.search).get('power') || ''; } catch { return ''; } })();
  if (q) setTimeout(() => {
    if (q === 'count') { S.count = { what: 'off', at: nowS() + 287, source: 'plan', plan: true, postpone: true }; openCount(S.count); }
    else if (q === 'restart') restartPrompt({ source: 'drivers' });
    else if (q === 'stopped') restartPrompt({ stopped: true });
    else if (q === 'plan') openPlan();
  }, 900);
}
})();
