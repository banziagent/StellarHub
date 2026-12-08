/* StellarHub · Profiles: Normal, Gaming, Quiet (3.0.0).
   One small control and nothing else: the top bar's profile button (#pfPill, before the mode pill) and its popover
   (.pf-pop.on: three choices, the way to Settings), Settings > Profiles (SH.settingsSections.profiles: what each one does,
   which apps it closes, with a picker in a mini sheet), the palette's 3 actions, and a mini sheet that confirms before
   any app is closed. The tray menu (tray.py) and the tray panel (tray-panel.js) reach the same engine.
   Engine: SH.engine('profiles', 'state', ask, note) | ('candidates', pick); SH.job('profiles', 'apply', [name, ask]):
   with ask, when apps would close nothing changes and the engine asks this window to confirm (SH.emit('opensheet',
   { kind: 'profile:gaming' })). Every window then hears SH.emit('profile', { active, calm, lite }); core.js puts it in
   SH.state (profile, fxPaused: Calm StellarHub, profileLite: Quiet's Lighter effects) before anything else.
   Sounds: entering Gaming or Quiet toggle_on, back to Normal toggle_off, the popover opens with dropdown and closes
   silently; the result toast is silent (the control spoke) unless something went only partly (warning).
   Sample mode (a browser, no engine): the profiles are pretended, nothing on the PC changes. ?pf=gaming|quiet starts in
   one, ?pf=pop opens the popover, ?pf=ask the confirmation, ?pf=settings Settings > Profiles, ?pf=pick the app picker,
   ?pf=battery as on battery (comma separated). */
'use strict';
(() => {
const { $, $$, anim, EASE, ic, esc, state } = SH;
const t = SH.t;
const tc = (s, v) => SH.tc('profiles', s, v);
const IN_APP = !!SH.inApp; // inside the app, not sample mode (core.js decides)
const Q = (() => { try { return IN_APP ? [] : (new URLSearchParams(location.search).get('pf') || '').split(','); } catch { return []; } })();

SH.icons.add({
  pfgame: '<path d="M7 7h10a4.5 4.5 0 0 1 4.4 5.4l-.9 4.2a2.6 2.6 0 0 1-4.3 1.4L14 16h-4l-2.2 2.9a2.6 2.6 0 0 1-4.3-1.4l-.9-4.2A4.5 4.5 0 0 1 7 7z"/><path d="M8 10v3M6.5 11.5h3M15.5 10.5h.01M17.5 12.5h.01"/>',
  pfquiet: '<path d="M19.5 14.5A8 8 0 0 1 9.5 4.5a8 8 0 1 0 10 10z"/>',
  pfnormal: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
});
const NAMES = ['normal', 'gaming', 'quiet'];
const ICON = { normal: 'pfnormal', gaming: 'pfgame', quiet: 'pfquiet' };
const label = n => ({ normal: tc('Normal'), gaming: tc('Gaming'), quiet: tc('Quiet') })[n] || tc('Normal');
const desc = n => ({ normal: t('Everything as you set it.'), gaming: t('Best performance, fewer interruptions.'), quiet: t('Saves battery and keeps the fans down.') })[n];
const STEP = { restore: () => t('Putting everything back…'), power: () => t('Setting the power mode…'), apps: () => t('Asking the apps to close…') };

/* ---------- what each profile does: the "profiles" setting, read like settings.py profiles_config ---------- */
const DEF = {
  gaming: { power: 'best', apps: [], reopen: true, mute: true, gameMode: true, calm: true, lite: false },
  quiet: { power: 'efficiency', apps: [], reopen: true, mute: false, gameMode: false, calm: false, lite: true },
};
const POWER = { gaming: ['best', 'keep'], quiet: ['efficiency', 'keep'] };
const EXE = /^[\w .()+-]{1,64}\.exe$/i, MAX_APPS = 30;
function cleanApps(v) {
  const out = [], seen = new Set();
  for (const a of Array.isArray(v) ? v : []) {
    if (!a || typeof a.exe !== 'string' || !EXE.test(a.exe) || seen.has(a.exe.toLowerCase())) continue;
    seen.add(a.exe.toLowerCase());
    out.push({ exe: a.exe, name: (typeof a.name === 'string' && a.name.trim().slice(0, 80)) || a.exe.slice(0, -4) });
    if (out.length >= MAX_APPS) break;
  }
  return out;
}
function cfg() {
  const s = state.settings.profiles, o = {};
  for (const n of ['gaming', 'quiet']) {
    const g = s && typeof s === 'object' && s[n] && typeof s[n] === 'object' ? s[n] : {}, d = DEF[n], p = { ...d };
    for (const k of Object.keys(d)) if (typeof d[k] === 'boolean' && typeof g[k] === 'boolean') p[k] = g[k];
    if (POWER[n].includes(g.power)) p.power = g.power;
    p.apps = cleanApps(g.apps);
    o[n] = p;
  }
  return o;
}
function save(name, patch) { const c = cfg(); c[name] = { ...c[name], ...patch }; SH.setSetting('profiles', c); }

/* ---------- sample mode: a pretend engine (nothing on the PC changes) ---------- */
const SAMPLE_APPS = [['msedge.exe', 'Microsoft Edge', 940], ['Teams.exe', 'Microsoft Teams', 520], ['Discord.exe', 'Discord', 412],
  ['steamwebhelper.exe', 'Steam', 318], ['Spotify.exe', 'Spotify', 286], ['OneDrive.exe', 'Microsoft OneDrive', 96]];
const sim = { active: Q.includes('gaming') ? 'gaming' : Q.includes('quiet') ? 'quiet' : 'normal', src: Q.includes('battery') ? 'dc' : 'ac' };
const simBrief = () => { const c = cfg()[sim.active]; return { active: sim.active, calm: !!(c && c.calm), lite: !!(c && c.lite) }; };
const simCloses = n => cfg()[n].apps.filter(a => SAMPLE_APPS.some(([e]) => e.toLowerCase() === a.exe.toLowerCase())).map(a => a.name);
const wait = ms => new Promise(r => setTimeout(r, ms));
async function simApply(name, ask, onStep) {
  if (ask && name !== 'normal' && name !== sim.active && simCloses(name).length) { setTimeout(() => SH.emit('opensheet', { kind: 'profile:' + name }), 30); return { ok: true, asked: true, active: sim.active }; }
  if (name === sim.active) return { ok: true, active: name, again: true, steps: [], closed: 0, refused: [] };
  if (sim.active !== 'normal') { onStep('restore'); await wait(300); }
  const steps = [], closed = name === 'normal' ? 0 : simCloses(name).length;
  if (name !== 'normal') { onStep('power'); await wait(350); steps.push({ k: 'power', st: cfg()[name].power === 'keep' ? 'keep' : 'ok' }); if (closed) { onStep('apps'); await wait(700); } }
  sim.active = name;
  return { ok: true, active: name, steps, closed, refused: [] };
}

/* ---------- the engine ---------- */
async function getState(ask, note) {
  if (!IN_APP) return { ...simBrief(), src: sim.src, simulated: true, closes: ask ? { gaming: simCloses('gaming'), quiet: simCloses('quiet') } : undefined };
  try { return await SH.engine('profiles', 'state', !!ask, !!note); } catch (e) { console.error(e); return null; }
}
let busy = null, stepKey = '', askCache = null, src = sim.src;
function prefetch() {
  const at = Date.now();
  return getState(true).then(s => { if (s) { askCache = { at, closes: s.closes || {} }; src = s.src || 'ac'; paintPop(); } return askCache; });
}

/* ---------- the top bar button ---------- */
const right = $('.top .right'), modePill = $('#modePill');
const holder = document.createElement('div');
holder.innerHTML = '<button type="button" class="pf-pill" id="pfPill" aria-haspopup="menu" aria-expanded="false" aria-controls="pfPop"></button>';
const pill = holder.firstElementChild;
if (right) right.insertBefore(pill, modePill && modePill.parentElement === right ? modePill : right.firstChild);
function paintPill() {
  const n = state.profile || 'normal', name = label(n), tip = t('Profile: {name}', { name });
  pill.classList.toggle('on', n !== 'normal'); pill.dataset.pf = n;
  pill.classList.toggle('busy', !!busy); if (busy) pill.setAttribute('aria-busy', 'true'); else pill.removeAttribute('aria-busy');
  pill.setAttribute('aria-label', tip); pill.title = tip;
  const html = `<span class="pf-i">${ic(ICON[n === 'normal' ? 'gaming' : n])}</span><span class="pf-n">${esc(name)}</span><i class="pf-dot" aria-hidden="true"></i>`;
  if (pill.dataset.html !== html) { pill.innerHTML = html; pill.dataset.html = html; }
}

/* ---------- the popover: three choices ---------- */
const pop = document.createElement('div');
pop.className = 'pf-pop'; pop.setAttribute('id', 'pfPop'); pop.setAttribute('role', 'menu'); pop.setAttribute('aria-label', t('Profile'));
document.body.appendChild(pop);
let popOpen = false;
function popHTML() {
  const cur = state.profile || 'normal';
  return NAMES.map(n => {
    const on = n === cur, run = busy === n;
    const sub = run && STEP[stepKey] ? STEP[stepKey]() : desc(n);
    const bat = n === 'gaming' && src === 'dc' && cur !== 'gaming' ? `<small class="pf-bat">${ic('battery')}<span>${esc(t('On battery, best performance drains it faster.'))}</span></small>` : '';
    return `<button type="button" class="pf-opt${on ? ' on' : ''}${run ? ' run' : ''}" role="menuitemradio" aria-checked="${on}" data-pf="${n}"${busy && !run ? ' aria-disabled="true"' : ''}><span class="pf-oi">${ic(ICON[n])}</span><b>${esc(label(n))}</b><small${run ? ' aria-live="polite"' : ''}>${esc(sub)}</small>${bat}<span class="pf-ck">${ic('check')}</span></button>`;
  }).join('') + `<div class="pf-sep" role="separator"></div><button type="button" class="pf-link" role="menuitem" data-pf-set>${ic('sliders')}<span>${esc(t('Change what profiles do'))}</span>${ic('chev')}</button>`;
}
function paintPop() {
  if (!popOpen) return;
  const a = document.activeElement, f = a && pop.contains(a) ? (a.dataset.pf || 'set') : null;
  pop.innerHTML = popHTML();
  if (f) { const el = f === 'set' ? $('[data-pf-set]', pop) : $(`[data-pf="${f}"]`, pop); if (el) el.focus({ preventScroll: true }); }
}
function place() {
  const r = pill.getBoundingClientRect(), w = pop.offsetWidth || 312;
  pop.style.top = `${Math.round(r.bottom + 8)}px`;
  pop.style.left = `${Math.round(Math.max(16, Math.min(innerWidth - w - 16, r.right - w + 18)))}px`;
}
function openPop() {
  if (popOpen) return; popOpen = true;
  pop.innerHTML = popHTML(); pop.classList.add('on'); place();
  pill.setAttribute('aria-expanded', 'true');
  anim(pop, [{ opacity: 0, transform: 'translate3d(0,-6px,0) scale(.97)' }, { opacity: 1, transform: 'none' }], { d: 240, e: EASE.spring });
  const first = $('.pf-opt[aria-checked="true"]', pop) || $('.pf-opt', pop);
  if (first) first.focus({ preventScroll: true });
  addEventListener('keydown', popKey, true); addEventListener('pointerdown', popOut, true); addEventListener('resize', place);
  prefetch();
}
function closePop(keepFocus) {
  if (!popOpen) return; popOpen = false;
  removeEventListener('keydown', popKey, true); removeEventListener('pointerdown', popOut, true); removeEventListener('resize', place);
  pill.setAttribute('aria-expanded', 'false');
  const back = pop.contains(document.activeElement);
  pop.classList.remove('on');   /* closed at once for the controller and the sounds; the fade is a copy of the look */
  pop.classList.add('closing');
  const a = anim(pop, [{ opacity: 1, transform: 'none' }, { opacity: 0, transform: 'translate3d(0,-4px,0) scale(.98)' }], { d: 150 });
  const done = () => { if (!popOpen) pop.classList.remove('closing'); };
  if (a && a.finished) a.finished.then(done).catch(done); else done();
  if (back && !keepFocus) pill.focus({ preventScroll: true });
}
function popKey(e) {
  if (!popOpen) return;
  if (e.key === 'Escape') { e.preventDefault(); e.stopImmediatePropagation(); closePop(); return; }
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp' || e.key === 'Home' || e.key === 'End') {
    const items = $$('.pf-opt, .pf-link', pop); if (!items.length) return;
    e.preventDefault(); e.stopImmediatePropagation();
    const i = items.indexOf(document.activeElement);
    const j = e.key === 'Home' ? 0 : e.key === 'End' ? items.length - 1 : (i + (e.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length;
    items[j].focus({ preventScroll: true }); SH.sound('focus_move');
  }
}
function popOut(e) { if (popOpen && !pop.contains(e.target) && !pill.contains(e.target)) closePop(true); }
pill.addEventListener('click', () => { if (popOpen) { closePop(); return; } SH.sound('dropdown'); openPop(); });
pop.addEventListener('click', e => {
  if (e.target.closest('[data-pf-set]')) { closePop(true); SH.go('settings', { section: 'profiles' }); return; }
  const o = e.target.closest('.pf-opt'); if (!o) return;
  if (busy) { SH.sound('unavailable'); return; }
  const c = askCache && Date.now() - askCache.at < 20000 ? askCache.closes : null;
  choose(o.dataset.pf, c);
});
SH.on('view', () => closePop(true));

/* ---------- switching ---------- */
/* closes: what the engine said each profile would close (known: the sound and the question come with the click) */
async function choose(name, closes) {
  if (busy || !NAMES.includes(name)) return;
  if (name === (state.profile || 'normal')) { closePop(); return; }
  if (name !== 'normal') {
    if (!closes) { const c = await prefetch(); closes = c ? c.closes : {}; }
    const list = (closes && closes[name]) || [];
    if (list.length) { closePop(true); ask(name, list); return; }
  }
  SH.sound(name === 'normal' ? 'toggle_off' : 'toggle_on');
  return switchTo(name, { ask: true });
}
async function switchTo(name, o = {}) {
  if (busy) return;
  busy = name; stepKey = ''; paintPill(); paintPop();
  const onStep = k => { stepKey = k; paintPop(); };
  let r = null;
  try {
    r = IN_APP ? await SH.job('profiles', 'apply', [name, !!o.ask], { onProgress: m => { const k = m && m.data && m.data.step; if (k && k !== stepKey) onStep(k); } })
      : await simApply(name, !!o.ask, onStep);
  } catch (e) { console.error(e); r = null; }
  busy = null; stepKey = '';
  if (r && r.asked) { paintPill(); paintPop(); return r; }   /* the engine asks first: the confirmation opens (opensheet) */
  if (r && r.active) SH.emit('profile', IN_APP ? { active: r.active } : simBrief());
  paintPill(); closePop(true);
  if (!r) { SH.toast(t('The profile couldn’t change. Try again.'), { kind: 'error', group: 'profile' }); return r; }
  if (!r.again) resultToast(r);
  return r;
}
function resultToast(r) {
  const a = r.active, parts = [], warn = [];
  parts.push(a === 'gaming' ? t('Gaming profile on') : a === 'quiet' ? t('Quiet profile on') : t('Back to normal. Everything is as it was.'));
  if (r.closed) parts.push(r.closed === 1 ? t('1 app closed') : t('{n} apps closed', { n: r.closed }));
  for (const app of r.refused || []) warn.push(t('{app} didn’t close: it may have unsaved work.', { app }));
  /* it hid in the tray when asked to close (Discord, OBS): left running, never ended (it may be recording) */
  for (const app of r.tray || []) parts.push(t('{app} is still open in the tray.', { app }));
  for (const s of r.steps || []) {
    if (s.k === 'power' && s.st === 'bad') warn.push(t('Couldn’t change the power mode. The rest is on.'));
    if (s.k === 'power' && s.st === 'skip') parts.push(t('Your power plan decides the power mode.'));
  }
  /* one click back: the toast of a profile that came on carries the way back to Normal */
  const action = a !== 'normal' ? { label: t('Undo'), run: () => { SH.sound('toggle_off'); switchTo('normal'); } } : null;
  SH.toast([...parts, ...warn].join(' · '), { group: 'profile', action, ms: warn.length ? 6500 : 4200, ...(warn.length ? { kind: 'warning' } : { silent: true }) });
}

/* ---------- "these apps will close": asked before anything is closed ---------- */
function ask(name, apps) {
  if (!SH.minisheet) return null;
  const reopen = cfg()[name].reopen;
  return SH.minisheet.open({
    id: 'pf-ask', icon: ICON[name], origin: pill,
    title: name === 'gaming' ? t('Switch to the Gaming profile') : t('Switch to the Quiet profile'),
    sub: apps.length === 1 ? t('1 app will close') : t('{n} apps will close', { n: apps.length }),
    body(el) {
      el.innerHTML = `<ul class="ms-list pf-will">${apps.map(a => `<li>${esc(a)}</li>`).join('')}</ul>
        <p class="ms-p">${esc(t('StellarHub asks them to close, as if you closed them yourself. Save your work in them first.'))} ${esc(t('An app that hides in the tray instead stays open.'))}${reopen ? ' ' + esc(t('They open again when you go back to Normal.')) : ''}</p>`;
    },
    actions: [{ label: t('Cancel'), ghost: true }, { label: t('Close them and switch'), pri: true, icon: ICON[name], run() { SH.sound('toggle_on'); switchTo(name); } }],
  });
}
SH.on('opensheet', d => {
  const m = d && typeof d.kind === 'string' && /^profile:(gaming|quiet)$/.exec(d.kind); if (!m) return;
  getState(true).then(s => {
    const list = (s && s.closes && s.closes[m[1]]) || [];
    if (list.length) ask(m[1], list); else { SH.sound('toggle_on'); switchTo(m[1]); }
  });
});

/* ---------- every window hears the engine: the button follows ---------- */
let secEl = null, picking = null;
SH.on('profile', () => { paintPill(); paintPop(); if (secEl && secEl.isConnected) paintSection(); });

/* ---------- the palette (4.0.0: only where Profiles exist, caps.py) ---------- */
SH.actions.add([
  { t: t('Switch to the Gaming profile'), ic: 'pfgame', cap: 'profiles', when: () => state.profile !== 'gaming', run: () => choose('gaming') },
  { t: t('Switch to the Quiet profile'), ic: 'pfquiet', cap: 'profiles', when: () => state.profile !== 'quiet', run: () => choose('quiet') },
  { t: t('Back to the Normal profile'), ic: 'pfnormal', cap: 'profiles', when: () => !!state.profile && state.profile !== 'normal', run: () => choose('normal') },
]);

/* ---------- Settings > Profiles ---------- */
const tg = (name, key, title, sub, on) => `<div class="set inline pf-row"><div class="lbl"><div>${esc(title)}${sub ? `<span>${esc(sub)}</span>` : ''}</div></div><button type="button" class="toggle${on ? ' on' : ''}" role="switch" aria-checked="${!!on}" data-pf-tog="${name}:${key}" aria-label="${esc(title)}"><i></i></button></div>`;
function cardHTML(name, c) {
  const on = (state.profile || 'normal') === name;
  const calm = tg(name, 'calm', t('Calm StellarHub'), t('Pause scheduled tasks, update downloads and animations while it’s on.'), c.calm);
  const rows = name === 'gaming'
    ? [tg(name, 'power', t('Power mode'), t('Best performance'), c.power !== 'keep'), tg(name, 'mute', t('Turn off Windows notifications'), '', c.mute),
      tg(name, 'gameMode', t('Game Mode'), t('Make sure Windows Game Mode is on.'), c.gameMode), calm]
    : [tg(name, 'power', t('Power mode'), t('Best power efficiency'), c.power !== 'keep'), tg(name, 'lite', t('Lighter effects'), '', c.lite),
      tg(name, 'mute', t('Turn off Windows notifications'), '', c.mute), calm];
  const apps = c.apps.map(a => `<span class="pf-app" title="${esc(a.exe)}"><span>${esc(a.name)}</span><button type="button" class="pf-rm" data-pf-rm="${name}" data-exe="${esc(a.exe)}" aria-label="${esc(t('Remove {name}', { name: a.name }))}" title="${esc(t('Remove {name}', { name: a.name }))}">${ic('x')}</button></span>`).join('');
  return `<section class="pf-card${on ? ' on' : ''}" data-pf-card="${name}" aria-labelledby="pfh-${name}">
    <header class="pf-ch"><span class="pf-ci">${ic(ICON[name])}</span><div><b id="pfh-${name}">${esc(label(name))}</b><span>${esc(desc(name))}</span></div>${on ? `<span class="chip ok">${esc(t('On'))}</span>` : ''}</header>
    ${rows.join('')}
    <div class="set pf-apps-set"><div class="lbl"><div>${esc(t('Close these apps'))}<span>${esc(t('Only your own apps. StellarHub asks them to close, as if you closed them yourself.'))}</span></div><button type="button" class="btn sm sec" data-pf-add="${name}">${ic('plus')}${esc(t('Add an app'))}</button></div>${apps ? `<div class="pf-apps">${apps}</div>` : ''}</div>
    ${c.apps.length ? tg(name, 'reopen', t('Open them again afterwards'), '', c.reopen) : ''}
  </section>`;
}
const sectionBody = () => { const c = cfg(); return `<div class="pf-cards">${cardHTML('gaming', c.gaming)}${cardHTML('quiet', c.quiet)}</div>`; };
function paintSection() {
  const box = secEl && $('.pf-body', secEl); if (!box) return;
  const a = document.activeElement, f = a && box.contains(a) ? a : null;
  const key = f && (f.dataset.pfTog || f.dataset.pfAdd || f.dataset.pfRm || '');
  box.innerHTML = sectionBody();
  if (key) { const el = $(`[data-pf-tog="${key}"]`, box) || $(`[data-pf-add="${key}"]`, box); if (el) el.focus({ preventScroll: true }); }
}
SH.settingsSections.profiles = {
  html: () => `<h3>${esc(t('Profiles'))}</h3><p>${esc(t('One click to get your PC ready for a game, or to save battery. Switching back puts everything as it was.'))}</p>
    <div class="pf-body">${sectionBody()}</div>`,
  mount(el) {
    secEl = el;
    el.addEventListener('click', e => {
      const tgl = e.target.closest('[data-pf-tog]');
      if (tgl) {
        const [name, key] = tgl.dataset.pfTog.split(':'), on = !tgl.classList.contains('on');
        tgl.classList.toggle('on', on); tgl.setAttribute('aria-checked', String(on));
        save(name, key === 'power' ? { power: on ? DEF[name].power : 'keep' } : { [key]: on });
        return;
      }
      const add = e.target.closest('[data-pf-add]'); if (add) { picker(add.dataset.pfAdd, add); return; }
      const rm = e.target.closest('[data-pf-rm]');
      if (rm) { const name = rm.dataset.pfRm; SH.sound('delete'); save(name, { apps: cfg()[name].apps.filter(x => x.exe !== rm.dataset.exe) }); paintSection(); }
    });
  },
};
SH.on('setting', ({ key }) => { if (key === 'profiles' && secEl && secEl.isConnected && !picking && !secEl.contains(document.activeElement)) paintSection(); });

/* ---------- the picker: running apps the user may add, or any .exe ---------- */
async function candidates() {
  if (!IN_APP) return SAMPLE_APPS.map(([exe, name, mb]) => ({ exe, name, mem: mb * 1024 * 1024, running: true }));
  try { return await SH.engine('profiles', 'candidates', false) || []; } catch (e) { console.error(e); return []; }
}
function picker(name, origin) {
  if (!SH.minisheet) return null;
  let list = null;
  const rowsHTML = () => {
    if (!list) return `<div class="pf-cands" aria-busy="true">${'<div class="sk pf-sk"></div>'.repeat(4)}</div>`;
    const apps = cfg()[name].apps, ch = new Set(apps.map(a => a.exe.toLowerCase())), all = [...list];
    for (const a of apps) if (!all.some(x => x.exe.toLowerCase() === a.exe.toLowerCase())) all.push({ exe: a.exe, name: a.name, mem: 0 });
    return `<div class="pf-cands" role="group" aria-label="${esc(t('Running apps you can add'))}">${all.map(a => {
      const on = ch.has(a.exe.toLowerCase());
      return `<button type="button" class="pf-cand${on ? ' on' : ''}" role="checkbox" aria-checked="${on}" data-exe="${esc(a.exe)}" data-name="${esc(a.name)}"><span class="check${on ? ' on' : ''}">${ic('check')}</span><b>${esc(a.name)}</b><small>${esc(a.exe)}${a.mem ? ` · ${esc(SH.fmtBytes(a.mem))}` : ''}</small></button>`;
    }).join('')}</div>`;
  };
  const fill = body => { body.innerHTML = `${rowsHTML()}<p class="ms-p pf-hint">${esc(t('Not in the list? Open the app and look again.'))}</p>`; };
  let h = null;
  const load = () => { list = null; h.update(fill); candidates().then(l => { list = l; if (h.open) h.update(fill); }); };
  h = SH.minisheet.open({
    id: 'pf-pick', icon: 'plus', origin, title: t('Add an app'), sub: `${t('Running apps you can add')} · ${label(name)}`,
    head(el) {
      el.innerHTML = `<button type="button" class="iconbtn pf-refresh" aria-label="${esc(t('Refresh'))}" title="${esc(t('Refresh'))}">${ic('updater')}</button>`;
      el.querySelector('.pf-refresh').addEventListener('click', () => { SH.sound('refresh'); load(); });
    },
    body: fill,
    actions: [{ label: t('Add another app…'), ghost: true, icon: 'folder', keep: true, async run() {
      if (!IN_APP) { SH.toast(t('This only works inside the app.')); return; }
      let r = null; try { r = await SH.engine('profiles', 'candidates', true); } catch (e) { console.error(e); }
      if (!r) return;
      if (r.error) { SH.toast(t('StellarHub never closes that app.'), { kind: 'warning' }); return; }
      const apps = cfg()[name].apps;
      if (!apps.some(a => a.exe.toLowerCase() === r.exe.toLowerCase())) { if (apps.length >= MAX_APPS) { SH.sound('unavailable'); return; } save(name, { apps: [...apps, { exe: r.exe, name: r.name }] }); }
      if (list && !list.some(x => x.exe.toLowerCase() === r.exe.toLowerCase())) list.push({ exe: r.exe, name: r.name, mem: 0 });
      h.update(fill);
    } }, { label: t('Done'), pri: true }],
    onClose() { picking = null; paintSection(); },
  });
  picking = h;
  h.el.addEventListener('click', e => {
    if (picking !== h) return;
    const b = e.target.closest('.pf-cand'); if (!b) return;
    const apps = cfg()[name].apps, exe = b.dataset.exe, has = apps.some(a => a.exe.toLowerCase() === exe.toLowerCase());
    if (!has && apps.length >= MAX_APPS) { SH.sound('unavailable'); return; }
    save(name, { apps: has ? apps.filter(a => a.exe.toLowerCase() !== exe.toLowerCase()) : [...apps, { exe, name: b.dataset.name }] });
    b.classList.toggle('on', !has); b.setAttribute('aria-checked', String(!has)); const c = $('.check', b); if (c) c.classList.toggle('on', !has);
  });
  load();
  return h;
}

/* ---------- start ---------- */
paintPill();
SH.on('boot', () => {
  /* 4.0.0: a system without Profiles (SH.caps): no pill, nothing asked */
  if (!SH.has('profiles')) { const pp = $('.pf-pill'); if (pp) pp.hidden = true; return; }
  /* the engine is the truth: the profile that is on, and (once) whether one was undone when StellarHub closed */
  getState(false, true).then(s => {
    if (!s) return;
    src = s.src || 'ac';
    if (s.active && s.active !== state.profile) SH.emit('profile', { active: s.active, calm: s.calm, lite: s.lite });
    else paintPill();
    if (s.leftover) setTimeout(() => SH.toast(t('StellarHub returned to the Normal profile when it closed.'), { group: 'profile' }), 900);
  });
  if (Q.includes('apps') && !state.settings.profiles) state.settings.profiles = { gaming: { apps: [{ exe: 'Discord.exe', name: 'Discord' }, { exe: 'steamwebhelper.exe', name: 'Steam' }, { exe: 'Teams.exe', name: 'Microsoft Teams' }] } };
  if (Q.includes('pop')) setTimeout(openPop, 700);
  if (Q.includes('settings')) setTimeout(() => SH.go('settings', { section: 'profiles' }), 500);
  if (Q.includes('pick')) setTimeout(() => { SH.go('settings', { section: 'profiles' }); setTimeout(() => picker('gaming'), 600); }, 500);
  if (Q.includes('ask')) setTimeout(() => ask('gaming', ['Discord', 'Steam']), 700);
});
SH.profiles = { choose, switchTo, open: openPop, close: closePop, cfg, ask, picker };
})();
