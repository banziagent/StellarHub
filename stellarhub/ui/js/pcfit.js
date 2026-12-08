/* StellarHub · Settings that suit this PC (3.3; Settings > Performance).
   The engine says how capable the PC is (engine/pcfit.py assess: Light, Balanced or Full, and the facts it went by, in a
   few milliseconds, from what is already known). This file turns the tier into settings (REC) and keeps one rule above
   all: a setting the user changed by hand is never changed for them. Settings marks those (shell.js userSet ->
   'setting:user' -> tuneTouched); only the code's own changes (Reset this section, Undo, these recommendations) aren't.
   - A new install (the settings file holds only what the installer wrote): Adjust automatically (autoTune) is on and the
     recommended settings are applied at the first start, once the window is up and the page is idle.
   - Someone updating keeps every setting. What differs from the way it came counts as theirs; Adjust automatically starts
     off, and if the PC is Light one suggestion (a toast, once) offers the lighter settings.
   - With Adjust automatically on, the settings follow the PC when its parts change (the hardware signature differs) and
     "the way it came" (Reset this section, Reset settings) is the recommendation for this PC.
   - If the interface stutters for a while (long frames, measured while the user is active), one suggestion at most every
     two weeks offers the Light settings (tuneHints). Nothing is ever applied without asking, except the first start.
   Cost: one engine call (~10 ms) per start, in an idle moment after the window shows; a PerformanceObserver and a 5 s
   timer for the stutter watch, started 30 s after the start.
   The pure part (REC, plan, the new-install test, the stutter meter) runs in Node: tests/test_pcfit.py.
   Sample mode (a browser): ?fit=light|balanced|full|vm pretends a PC (and runs the first-start flow); without it the
   section shows a Light example and nothing automatic happens. */
'use strict';
(() => {
/* ---------- the pure part ---------- */
const TIERS = ['light', 'balanced', 'full'];
/* What each tier recommends. Full is the way StellarHub comes (core.js DEFAULTS); Balanced only calms the sky a little
   (integrated graphics and battery already get Lighter effects by themselves, lightMode 'auto'); Light keeps the effects
   simple everywhere (Lighter effects always: a calmer starfield, no blur on big surfaces, plain numbers, the 3D model at
   30 fps at most), redraws fewer stars, no shooting stars (each one redraws the sky at full rate for a second), live data
   every 2 s (the sampler and every chart work half as often), the 3D model at one pixel per CSS pixel, and no work ahead
   of time (Live Monitor's process counters opened on a hover). The latency probe stays: one TCP connection every 2 s
   costs nothing a user would notice, and turning it off loses a reading. */
const REC = {
  light: { intensity: 'normal', lightMode: 'always', teleRate: '2000', camera: false, parallax: false, countUp: false, liquidGlass: false,
    starCount: 150, shooting: false, quality3d: 'low', preload: false },
  balanced: { intensity: 'max', lightMode: 'auto', teleRate: '1000', camera: true, parallax: true, countUp: true, liquidGlass: true,
    starCount: 300, shooting: true, quality3d: 'high', preload: true },
  full: { intensity: 'max', lightMode: 'auto', teleRate: '1000', camera: true, parallax: true, countUp: true, liquidGlass: true,
    starCount: 400, shooting: true, quality3d: 'high', preload: true },
};
const KEYS = Object.keys(REC.full);
/* the recommendation for a tier; with reduced motion (Windows' "Animation effects" off) the intensity stays Minimum */
function recommend(tier, env) {
  const r = { ...(REC[tier] || REC.full) };
  if (env && env.reduced) r.intensity = 'min';
  return r;
}
/* what applying it changes: the keys that differ, never one the user set by hand (touched) unless o.all */
function plan(rec, settings, touched, o) {
  const out = {};
  for (const k of Object.keys(rec)) {
    if (!(o && o.all) && touched && touched[k]) continue;
    if (settings[k] !== rec[k]) out[k] = rec[k];
  }
  return out;
}
/* the user's own settings that differ from the recommendation (they stay as they are) */
const kept = (rec, settings, touched) => Object.keys(rec).filter(k => touched && touched[k] && settings[k] !== rec[k]);
/* A settings file from a new install: nothing in it but what the installer (--setup) or the engine wrote before the first
   window (the interface's port, the widget's place, "asked for administrator"). */
const FIRST_KEYS = new Set(['language', 'startWithWindows', 'alwaysAdmin', 'widgetWasOpen', 'autoUpdate', 'uiPort', 'adminAsked', 'widgetPos']);
const freshFile = saved => !saved || typeof saved !== 'object' || Object.keys(saved).every(k => FIRST_KEYS.has(k));
/* someone updating from a version before this one: a setting that is not the way it came was changed by hand */
function inferTouched(settings, defaults) {
  const t = {};
  for (const k of KEYS) if (k in defaults && JSON.stringify(settings[k]) !== JSON.stringify(defaults[k])) t[k] = 1;
  return t;
}
/* Stutters that last. add(ms): the blocking time of a long frame (beyond 50 ms). tick(now, active): every few seconds;
   active = the window is visible and the user did something in the last 8 s. Time is cut into windows of `win` ms;
   one where the user was active at least `minActive` ms counts, and it is janky when its frames blocked `block` ms or
   more. Sustained: `need` janky ones among the last `of` that counted (then it starts over). A few long frames when
   a module opens for the first time are not enough: that is one window, not three. */
class JankMeter {
  constructor(o = {}) {
    this.win = o.win || 30000; this.minActive = o.minActive || 15000; this.block = o.block || 800; this.need = o.need || 3; this.of = o.of || 4;
    this.hist = []; this.t0 = null; this.last = null; this.active = 0; this.blocked = 0;
  }
  add(ms) { if (this.t0 !== null && ms > 0) this.blocked += ms; }
  tick(now, active) {
    if (this.t0 === null) { this.t0 = this.last = now; return false; }
    if (active) this.active += Math.min(now - this.last, 10000);
    this.last = now;
    if (now - this.t0 < this.win) return false;
    if (this.active >= this.minActive) { this.hist.push(this.blocked >= this.block); if (this.hist.length > this.of) this.hist.shift(); }
    this.t0 = now; this.active = 0; this.blocked = 0;
    if (this.hist.filter(Boolean).length >= this.need) { this.hist = []; return true; }
    return false;
  }
}
/* Two hardware signatures (engine/pcfit.py signature: threads|memory|graphics|its memory|disk|vm, "?" for a part not
   known yet): 'same'; 'changed' when a part known in both differs (new parts, or another PC's settings); 'refined'
   when the new one only knows more (the first start of a new install runs before pc_info is measured); 'less' when it
   knows less (no pc_info file this time: what was known is kept). */
function sigCompare(a, b) {
  if (a === b) return 'same';
  const A = String(a || '').split('|'), B = String(b || '').split('|');
  if (A.length !== 6 || B.length !== 6) return 'changed';
  const unknown = (P, i) => P[i] === '?' || (i === 3 && P[2] === '?');   /* a card's memory is known with the card */
  let more = false, less = false;
  for (let i = 0; i < 6; i++) {
    const ua = unknown(A, i), ub = unknown(B, i);
    if (ua && ub) continue;
    if (ua) more = true;
    else if (ub) less = true;
    else if (A[i] !== B[i]) return 'changed';
  }
  return less ? 'less' : more ? 'refined' : 'same';
}
const PURE = { TIERS, REC, KEYS, recommend, plan, kept, freshFile, inferTouched, sigCompare, JankMeter, FIRST_KEYS };
if (typeof window === 'undefined' || !window.document || !window.SH || !SH.state) { if (typeof module !== 'undefined') module.exports = PURE; return; }

/* ---------- in the page ---------- */
const { $, $$, state, esc, ic } = SH;
const t = SH.t, tc = (s, v) => SH.tc('pcfit', s, v);
const S = () => state.settings;
const IN_APP = !!SH.inApp; // inside the app, not sample mode (core.js decides)
const Q = (() => { try { return IN_APP ? '' : new URLSearchParams(location.search).get('fit') || ''; } catch { return ''; } })();
const SAMPLE = {
  light: { tier: 'light', sig: 'sample:4|16|integrated|0|SSD|pc', facts: [{ id: 'cpu', limit: 'weak', cores: 2, threads: 4, ghz: .9 }, { id: 'ram', limit: null, gb: 16 }, { id: 'gpu', limit: 'mid', kind: 'integrated', vram: null }, { id: 'disk', limit: null, kind: 'SSD' }] },
  balanced: { tier: 'balanced', sig: 'sample:8|8|integrated|0|SSD|pc', facts: [{ id: 'cpu', limit: 'mid', cores: 4, threads: 8, ghz: 1.6 }, { id: 'ram', limit: 'mid', gb: 8 }, { id: 'gpu', limit: 'mid', kind: 'integrated', vram: null }, { id: 'disk', limit: null, kind: 'SSD' }] },
  full: { tier: 'full', sig: 'sample:12|32|discrete|12|SSD|pc', facts: [{ id: 'cpu', limit: null, cores: 6, threads: 12, ghz: 3.7 }, { id: 'ram', limit: null, gb: 32 }, { id: 'gpu', limit: null, kind: 'discrete', vram: 12 }, { id: 'disk', limit: null, kind: 'SSD' }] },
  vm: { tier: 'light', sig: 'sample:2|4|soft|0|?|vm', facts: [{ id: 'cpu', limit: 'weak', cores: 2, threads: 2, ghz: 2.9 }, { id: 'ram', limit: 'weak', gb: 4 }, { id: 'gpu', limit: 'weak', kind: 'soft', vram: null }, { id: 'vm', limit: 'mid' }] },
};
const reduceMQ = matchMedia('(prefers-reduced-motion: reduce)');
const env = () => ({ reduced: reduceMQ.matches });
const touched = () => (S().tuneTouched && typeof S().tuneTouched === 'object' ? S().tuneTouched : {});
let last = null, running = null, secEl = null;
const tierNow = () => (last ? last.tier : TIERS.includes((S().pcFit || {}).tier) ? S().pcFit.tier : null);

/* saved as one change, without the 'setting' event (bookkeeping, not a setting anyone sees change) */
function save(ch) {
  Object.assign(state.settings, ch);
  SH.call('settings_set', ch).then(r => { if (r === undefined) { try { localStorage.setItem('sh.settings', JSON.stringify(state.settings)); } catch {} } });
}
const saveFit = ch => save({ pcFit: { ...(S().pcFit || {}), ...ch } });

/* core.js loadSettings, with the file as it came: a new install is adjusted at its first start, an update is not */
function migrate(saved, inApp) {
  if (!saved || typeof saved !== 'object' || typeof saved.autoTune === 'boolean') return;
  if (!inApp && !Q) return;
  if (freshFile(saved)) save({ autoTune: true });
  else save({ autoTune: false, tuneTouched: { ...inferTouched(S(), SH.DEFAULTS), ...touched() }, pcFit: { ...(S().pcFit || {}), notice: 'due' } });
}

/* the user changed a setting by hand: it is theirs from now on */
function touch(key) {
  if (!KEYS.includes(key) || touched()[key]) return;
  SH.setSetting('tuneTouched', { ...touched(), [key]: 1 });
}
SH.on('setting:user', ({ key }) => {
  touch(key);
  /* Adjust automatically turned on: the settings follow this PC now (the toggle's change lands right after this) */
  if (key === 'autoTune') setTimeout(() => { if (S().autoTune && tierNow()) applyRec({ toast: true, focus: '.toggle[data-key="autoTune"]' }); }, 0);
  if (key === 'tuneHints') setTimeout(watchJank, 0);
});
/* Settings > Import: what it changed was the user's own choice (made on another PC): Adjust automatically leaves it be */
SH.on('settings:imported', d => {
  const ks = ((d && d.keys) || []).filter(k => KEYS.includes(k) && !touched()[k]);
  if (ks.length) SH.setSetting('tuneTouched', { ...touched(), ...Object.fromEntries(ks.map(k => [k, 1])) });
});
/* Reset this section (shell.js): its settings are the way they came again, no longer the user's own. Returns the undo. */
function untouch(keys) {
  const before = { ...touched() }, now = { ...before };
  let n = 0; for (const k of keys) if (now[k]) { delete now[k]; n++; }
  if (!n) return null;
  SH.setSetting('tuneTouched', now);
  return () => SH.setSetting('tuneTouched', before);
}
/* the way a setting came on this PC (shell.js secDefault): the recommendation, while Adjust automatically is on */
function factory(k) {
  if (!KEYS.includes(k) || !S().autoTune || !(IN_APP || Q)) return undefined;
  const tier = tierNow(); return tier ? recommend(tier, env())[k] : undefined;
}

/* Applies changes as Settings does and returns the undo. o.all: the user's own too (they asked), which then count as
   the recommendation's again. */
function applyChanges(ch, o = {}) {
  const keys = Object.keys(ch); if (!keys.length) return null;
  const old = {}, t0 = { ...touched() };
  keys.forEach(k => { old[k] = S()[k]; });
  const set = (k, v) => (SH.settingsApply ? SH.settingsApply(k, v) : SH.setSetting(k, v));
  keys.forEach(k => set(k, ch[k]));
  if (o.all) { const t1 = { ...t0 }; keys.forEach(k => delete t1[k]); SH.setSetting('tuneTouched', t1); }
  refresh(o.focus);
  /* Undo puts back only what is still as applied: a setting the user changed by hand since stays theirs (and marked) */
  return () => {
    const back = keys.filter(k => S()[k] === ch[k]);
    back.forEach(k => set(k, old[k]));
    if (o.all) { const t = { ...touched() }; back.forEach(k => { if (t0[k]) t[k] = t0[k]; else delete t[k]; }); SH.setSetting('tuneTouched', t); }
    refresh(o.focus);
  };
}
/* everything that shows a setting follows; the Performance section keeps the keyboard's (and the controller's) place:
   focus is a selector there, else its first button that still does something, else the Adjust automatically switch */
function refresh(focus) {
  if (SH.settingsRefresh) SH.settingsRefresh();
  if (!focus || !secEl || !secEl.isConnected) return;
  const b = [focus, '[data-fit]:not([disabled])', '.toggle[data-key="autoTune"]'].map(q => $(q, secEl)).find(x => x && !x.disabled);
  if (b) b.focus({ preventScroll: true });
}
/* the recommended settings for this PC's tier (o.tier: another one); o.toast: say so, with Undo */
function applyRec(o = {}) {
  const tier = o.tier || tierNow(); if (!tier) return null;
  const ch = plan(recommend(tier, env()), S(), touched(), { all: o.all });
  const undo = applyChanges(ch, o);
  if (undo && o.toast) SH.toast(o.say || t('Recommended settings applied.'), { group: 'pcfit', action: { label: t('Undo'), sound: 'undo', run: undo }, ms: 7000 });
  return undo;
}

/* ---------- the assessment ---------- */
function hints() { let soft = false; try { soft = localStorage.getItem('sh.renderSoft') === '1'; } catch {} return { render: soft ? 'soft' : null }; }
async function assess() {
  let r = null;
  if (IN_APP) { try { r = await SH.engine('pcfit', 'assess', hints()); } catch (e) { console.error(e); } }
  else r = SAMPLE[Q] || SAMPLE.light;
  return r && TIERS.includes(r.tier) ? r : null;
}
/* Once per start (and after Reset settings): the first assessment of a settings file applies the recommendation (a new
   install) or offers it (an update, only to a Light PC); a new hardware signature, with Adjust automatically on, applies
   it again. The user's own settings stay as they are in every case. */
function run() {
  return running || (running = (async () => {
    const r = await assess(); running = null; if (!r) return;
    last = r; paintSection();
    if (!IN_APP && !Q) return;
    const fit = S().pcFit || {}, first = !fit.sig, cmp = first ? '' : sigCompare(fit.sig, r.sig);
    /* a start that knows less (no pc_info file) keeps what was known, and its tier: nothing follows from it */
    if (cmp !== 'less') saveFit({ sig: r.sig, tier: r.tier, at: Date.now() });
    /* the first start, or the start that first knows the whole PC (the first one's tier went by the processor and the
       memory alone): the settings for this PC, said once */
    if (S().autoTune && (first || (cmp === 'refined' && r.tier !== fit.tier))) {
      const undo = applyRec();
      if (undo) SH.toast(t('StellarHub chose the settings that suit this PC. You can change them in Settings > Performance.'), { group: 'pcfit', action: { label: t('Show'), run: () => SH.go('settings', { section: 'perf' }) }, ms: 9000 });
    } else if (cmp === 'changed' && S().autoTune) {
      applyRec({ toast: true, say: t('This PC changed, so StellarHub adjusted its settings to suit it.') });
    } else if (fit.notice === 'due') {
      saveFit({ notice: 'shown' });
      if (r.tier === 'light' && Object.keys(plan(recommend('light', env()), S(), touched())).length)
        setTimeout(() => SH.toast(t('This PC would run StellarHub more smoothly with lighter settings.'), { group: 'pcfit', ms: 15000,
          action: { label: t('Use them'), run: () => applyRec({ tier: 'light', toast: true, say: t('Lighter settings on. You can change them in Settings > Performance.') }) } }), 1500);
    }
  })());
}
/* Reset settings (shell.js): as a new install, Adjust automatically on and the recommendation applied, quietly (its own
   toast has the Undo). Saved now, or the next start would read the emptied file as an update. */
function afterReset() {
  save({ autoTune: true });
  if (!last) { run(); return; }
  applyRec({ tier: last.tier, all: true });
  saveFit({ sig: last.sig, tier: last.tier, at: Date.now() });
}

/* ---------- stutters that last: a suggestion, never a change ---------- */
let po = null, jt = 0;
const meter = new JankMeter();
function watchJank() {
  const on = S().tuneHints !== false && (IN_APP || !!Q);
  if (!on) { if (po) { po.disconnect(); po = null; clearInterval(jt); } return; }
  if (po || typeof PerformanceObserver !== 'function') return;
  const types = PerformanceObserver.supportedEntryTypes || [];
  const type = types.includes('long-animation-frame') ? 'long-animation-frame' : types.includes('longtask') ? 'longtask' : '';
  if (!type) return;
  po = new PerformanceObserver(l => { if (document.hidden) return; for (const e of l.getEntries()) meter.add(e.blockingDuration != null ? e.blockingDuration : Math.max(0, e.duration - 50)); });
  try { po.observe({ type, buffered: false }); } catch { po = null; return; }
  jt = setInterval(() => { if (meter.tick(performance.now(), !document.hidden && !(SH.isIdle && SH.isIdle()))) suggest(); }, 5000);
}
function suggest() {
  if (state.fxPaused || S().tuneHints === false) return;
  const fit = S().pcFit || {}; if (Date.now() - (+fit.jankAt || 0) < 14 * 864e5) return;
  if (!Object.keys(plan(recommend('light', env()), S(), touched())).length) return;  /* already as light as it goes */
  saveFit({ jankAt: Date.now() });
  SH.toast(t('StellarHub has been stuttering for a while. Lighter settings would keep it smooth.'), { group: 'pcfit', ms: 15000,
    action: { label: t('Use lighter settings'), run: () => applyRec({ tier: 'light', toast: true, say: t('Lighter settings on. You can change them in Settings > Performance.') }) } });
}

/* ---------- Settings > Performance ---------- */
const onoff = v => (v ? tc('On') : tc('Off'));
const NAME = {
  intensity: [() => t('Intensity'), v => ({ max: t('Maximum'), normal: t('Normal'), min: t('Minimum') })[v] || v],
  lightMode: [() => t('Lighter effects'), v => ({ auto: t('Automatic'), always: t('Always'), never: t('Never') })[v] || v],
  teleRate: [() => t('Live data refresh rate'), v => ({ 500: t('Fast'), 1000: t('Normal'), 2000: t('Saver') })[v] || v],
  camera: [() => t('Camera flights'), onoff], parallax: [() => t('Mouse depth'), onoff], countUp: [() => t('Counting numbers'), onoff],
  liquidGlass: [() => t('Liquid glass'), onoff], starCount: [() => t('Number of stars'), v => SH.fmtInt(v)], shooting: [() => t('Shooting stars'), onoff],
  quality3d: [() => t('3D view quality'), v => (v === 'low' ? tc('Low') : tc('High'))], preload: [() => t('Get ready ahead of time'), onoff],
};
const TIER_NAME = { light: () => tc('Light'), balanced: () => tc('Balanced'), full: () => tc('Full') };
const TIER_SAY = {
  light: () => t('Simple effects, a calmer sky and live data every 2 seconds: what keeps StellarHub smooth on this PC.'),
  balanced: () => t('Every effect, with a few fewer stars. On battery or integrated graphics, Lighter effects still turns on by itself.'),
  full: () => t('This PC handles every effect: everything stays on.'),
};
function factText(f) {
  switch (f.id) {
    case 'cpu': return f.ghz ? t(f.cores === 1 ? '{n} core at {ghz} GHz' : '{n} cores at {ghz} GHz', { n: f.cores, ghz: SH.fmt1(f.ghz) })
      : t(f.cores === 1 ? '{n} core' : '{n} cores', { n: f.cores });
    case 'ram': return t('{n} GB of memory', { n: f.gb });
    case 'gpu': return f.kind === 'soft' ? t('No graphics acceleration') : f.kind === 'integrated' ? t('Integrated graphics')
      : f.vram ? t('Dedicated graphics, {n} GB', { n: Math.round(f.vram) }) : t('Dedicated graphics');
    case 'disk': return f.kind === 'HDD' ? t('Hard disk (HDD)') : 'SSD';
    case 'vm': return t('Virtual machine');
    case 'screen': return t('{w} × {h} screen at {hz} Hz', { w: f.w, h: f.h, hz: f.hz });
  }
  return '';
}
function rowsHTML(rec) {
  const st = S(), own = touched();
  return KEYS.map(k => {
    const [name, val] = NAME[k], same = st[k] === rec[k], mine = !same && own[k];
    const note = same ? '' : mine ? `<small class="fit-mine">${esc(t('Yours: {v}', { v: val(st[k]) }))}</small>` : `<small>${esc(t('Now: {v}', { v: val(st[k]) }))}</small>`;
    return `<li class="fit-row${same ? ' same' : mine ? ' mine' : ' diff'}"><span>${esc(name())}</span><b>${esc(val(rec[k]))}</b>${note}</li>`;
  }).join('');
}
function bodyHTML() {
  const r = last;
  if (!r) return `<div class="set fit-card" aria-busy="true"><div class="fit-top"><span class="fit-ic">${ic('benchmark')}</span><div class="fit-txt"><b>${esc(t('Looking at this PC…'))}</b></div></div></div>`;
  const rec = recommend(r.tier, env()), ch = plan(rec, S(), touched()), mine = kept(rec, S(), touched());
  const why = (r.facts || []).map(f => `<span class="fit-f${f.limit ? ' ' + f.limit : ''}">${esc(factText(f))}</span>`).join('<i aria-hidden="true">·</i>');
  return `<div class="set fit-card" data-tier="${r.tier}">
      <div class="fit-top"><span class="fit-ic">${ic('benchmark')}</span><div class="fit-txt"><small>${esc(t('Detected'))}</small><b>${esc(t('This PC: {tier}', { tier: TIER_NAME[r.tier]() }))}</b></div>
        <span class="fit-meter" aria-hidden="true">${TIERS.map((x, i) => `<i class="${i <= TIERS.indexOf(r.tier) ? 'on' : ''}"></i>`).join('')}</span></div>
      <p class="fit-why">${why}</p>
      <p class="fit-say">${esc(TIER_SAY[r.tier]())}</p>
      ${IN_APP || Q ? '' : `<p class="fit-say">${esc(t('An example: inside the app this shows your PC.'))}</p>`}
    </div>
    <div class="set"><div class="lbl"><div>${esc(t('What it recommends'))}<span>${esc(t('The settings you changed yourself stay as you left them.'))}</span></div></div>
      <ul class="fit-list">${rowsHTML(rec)}</ul>
      <div class="fit-btns"><button class="btn pri" data-fit="apply"${Object.keys(ch).length ? '' : ` disabled title="${esc(t('They are already as recommended.'))}"`}>${ic('check')}${esc(t('Apply recommended'))}</button>
        ${mine.length ? `<button class="btn ghost" data-fit="all">${esc(t('Include the ones I changed'))}</button>` : ''}</div></div>`;
}
const kit = () => SH.settingsKit || { tog: () => '' };
function sectionHTML() {
  return `<h3>${esc(t('Performance'))}</h3><p>${esc(t('StellarHub looks at this PC’s processor, memory, graphics and disk, and recommends the settings that run best on it.'))}</p>
    <div class="fit-body">${bodyHTML()}</div>
    ${kit().tog('autoTune', t('Adjust automatically'), t('At the first start, and when this PC’s parts change, the recommended settings are applied. A setting you change yourself is never touched.'))}
    ${kit().tog('tuneHints', t('Suggest lighter settings'), t('If StellarHub stutters for a while, it suggests lighter settings. It never changes them on its own.'))}
    ${kit().seg && SH.has('trayFree') /* 4.0.0: WebView2's (stellarhub/pagefree.py): Windows only */ ? `<div class="set"><div class="lbl"><div>${esc(t('Free memory in the tray'))}<span>${esc(t('When the window has been hidden in the tray this long, StellarHub lets its interface go and keeps working in the background. Opening it again takes a moment longer and brings you back to where you were. Never while something is running.'))}</span></div></div>${kit().seg('trayFree', [['10', esc(t('After {n} min', { n: 10 }))], ['30', esc(t('After {n} min', { n: 30 }))], ['60', esc(t('After 1 hour'))], ['0', esc(t('Never'))]])}</div>` : ''}`;
}
function paintSection() {
  const box = secEl && secEl.isConnected && $('.fit-body', secEl); if (!box) return;
  const a = document.activeElement, f = a && box.contains(a) ? a.dataset.fit : null;
  box.innerHTML = bodyHTML();
  if (f) { const b = $(`[data-fit="${f}"]`, box) || $('[data-fit]', box); if (b && !b.disabled) b.focus({ preventScroll: true }); }
}
SH.settingsSections.perf = {
  html: sectionHTML,
  mount(el) {
    secEl = el;
    if (!last) run();
    el.addEventListener('click', e => {
      const b = e.target.closest('[data-fit]'); if (!b || b.disabled) return;
      if (b.dataset.fit === 'apply') applyRec({ toast: true, focus: '[data-fit="apply"]' });
      else if (b.dataset.fit === 'all') applyRec({ toast: true, all: true, focus: '[data-fit="apply"]' });
    });
  },
};
/* the list follows the settings as they change with the section open (another window, Undo on a toast) */
SH.on('setting', ({ key }) => { if ((KEYS.includes(key) || key === 'tuneTouched') && secEl && secEl.isConnected && !secEl.contains(document.activeElement)) paintSection(); });

/* ---------- start ---------- */
const whenIdle = (fn, ms) => setTimeout(() => (window.requestIdleCallback ? requestIdleCallback(fn, { timeout: 3000 }) : fn()), ms);
SH.on('shown', () => whenIdle(run, 1200));
SH.on('boot', () => setTimeout(watchJank, 30000));
SH.pcfit = { ...PURE, migrate, factory, untouch, afterReset, run, applyRec, get last() { return last; } };
})();
