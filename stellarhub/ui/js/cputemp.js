/* StellarHub · "Turn on CPU temperature" (3.1, pendientes #21).

   When no processor temperature arrives (no ACPI zone, no HWiNFO / Core Temp / LibreHardwareMonitor open, no AMD
   graphics driver that reports it), Home's CPU sheet and Live Monitor's Processor tab offer PawnIO: a free, signed
   kernel driver by namazso through which StellarHub reads the processor's own sensors (engine/lhm.py,
   LibreHardwareMonitorLib). Home's CPU tile only hints at it ("Turn on", its tooltip): a click opens the sheet.

   The offer is a slot: any element with data-ct-slot gets it (component-sheet.js and monitor.js leave one). It shows
   what fits the engine's state (lhm.status): Quick install (administrator mode), Open as administrator, a restart
   still to do, or a processor the library can't read. Always the official page (https://pawnio.eu/) and "Don't show
   this again" (setting cpuTempOffer, also in Settings > General).

   Quick install never runs without its confirmation (a kernel driver, free but closed-source, administrator mode, a
   restart maybe): then lhm.install, App Hangar's winget runner with its progress and messages. After it the engine
   reads the driver again, so the temperature comes without restarting StellarHub when Windows needs no restart.

   Sample mode (a browser): ?cputemp=install | admin | installed | restart | unsupported | nowinget pretends that state,
   with no temperature. */
'use strict';
(() => {
const { $, $$, esc, ic, state } = SH;
const t = SH.t;
const IN_APP = !!SH.inApp; // inside the app, not sample mode (core.js decides)
const PAGE = 'https://pawnio.eu/';
const SAMPLE = new URLSearchParams(location.search).get('cputemp');
const SAMPLES = { install: ['not_installed', true], admin: ['not_installed', false], installed: ['need_admin', false],
  restart: ['restart', true], unsupported: ['unsupported', true], nowinget: ['not_installed', true] };

let st = null, asked = 0, asking = null, job = null, prog = null;

/* What to offer for an engine state (lhm.status) when no temperature arrives; null for nothing. Pure (tests). */
function decide(s, o) {
  if (!o || !o.missing || o.hidden || !s) return null;
  switch (s.state) {
    case 'not_installed': return !s.elevated ? 'admin' : s.winget ? 'install' : 'site';
    case 'need_admin': return 'installed';
    case 'restart': return 'restart';
    case 'unsupported': return 'unsupported';
    default: return null;  /* reading, ready (a reading is on its way), error, unavailable */
  }
}
const lead = () => t('Windows doesn’t report this processor’s temperature. PawnIO, a free driver, lets StellarHub read it directly, without HWiNFO or Core Temp open.');
function text(kind) {
  switch (kind) {
    case 'install': return lead();
    case 'admin': return lead() + ' ' + t('Installing it and reading the temperature need StellarHub in administrator mode.');
    case 'site': return lead() + ' ' + t('winget isn’t available on this PC, so install PawnIO from its website.');
    case 'installed': return t('PawnIO is installed. StellarHub reads the processor’s temperature through it in administrator mode.');
    case 'restart': return t('PawnIO is installed. Restart the PC to finish; the temperature then shows up here.');
    case 'unsupported': return t('PawnIO is running, but it can’t read this processor’s temperature yet.');
  }
  return '';
}
function html(kind) {
  const acts = [];
  if (kind === 'install') acts.push(`<button class="btn pri sm" data-ct-act="install">${ic('download')}${t('Quick install')}</button>`);
  if (kind === 'admin' || kind === 'installed') acts.push(`<button class="btn pri sm" data-ct-act="admin">${ic('shield')}${t('Open as administrator')}</button>`);
  if (kind !== 'unsupported') acts.push(`<button class="btn sec sm" data-ct-act="site" title="${esc(PAGE)}">${ic('external')}${t('PawnIO website')}</button>`);
  acts.push(`<button class="btn ghost sm" data-ct-act="hide">${t('Don’t show this again')}</button>`);
  return `<div class="ct-offer" data-ct="${kind}" title="${esc(text(kind))}"><div class="ct-h">${ic('temp')}<b>${kind === 'unsupported' ? t('CPU temperature') : t('Turn on CPU temperature')}</b></div>
    <p>${esc(text(kind))}</p><div class="ct-acts">${acts.join('')}</div></div>`;
}

const missing = () => { const v = SH.tele.v.cpuTemp; return v == null || Number.isNaN(v); };
const hidden = () => state.settings.cpuTempOffer === false || !SH.has('cpuTempOffer');   /* 4.0.0: PawnIO is Windows' (SH.caps) */
/* the offer for now, or null; asks the engine again at most every 30 s while something waits for it */
function current() {
  if (!missing() || hidden()) return null;
  if (!st || Date.now() - asked > 30000) refresh();
  return decide(st, { missing: true, hidden: false });
}
async function refresh(force) {
  if (asking && !force) return asking;
  asked = Date.now();
  asking = (async () => {
    let s;
    if (SAMPLE && !IN_APP) { const [k, el] = SAMPLES[SAMPLE] || SAMPLES.install; s = { state: k, elevated: el || state.admin, winget: SAMPLE !== 'nowinget', page: PAGE }; }
    /* (macOS, Linux: asked before SH.caps arrives, the engine refuses it: that is not an error, there is no offer) */
    else { try { s = await SH.engine('lhm', 'status'); } catch (e) { if (String(e && e.message) !== t('Not available on this system')) console.error(e); s = null; } }
    const was = JSON.stringify(st); st = s || null; asking = null;
    if (JSON.stringify(st) !== was) paint(true);
    return st;
  })();
  return asking;
}
/* fills every slot on the page (only when what it shows changes, so focus and the controller's place stay) */
let painted;
function paint(force) {
  const k = current();
  if (!force && k === painted) return;  /* the tick: nothing changed, the page isn't searched (hosts call paint(true) when they draw a slot) */
  painted = k;
  for (const slot of $$('[data-ct-slot]')) {
    const want = k || '';
    if (!force && slot.dataset.ctOn === want) continue;
    if (slot.dataset.ctOn === want && slot.childElementCount === (want ? 1 : 0)) continue;
    const had = slot.contains(document.activeElement);
    slot.dataset.ctOn = want; slot.innerHTML = want ? html(want) : ''; slot.hidden = !want;
    if (had) { const b = $('.ct-acts .btn', slot); if (b) b.focus({ preventScroll: true }); }
  }
}
let last = 0;
SH.tele.on(() => { const n = performance.now(); if (n - last < 1000) return; last = n; paint(); });
SH.on('setting', d => { if (d && d.key === 'cpuTempOffer') paint(true); });

/* ---------- the buttons ---------- */
document.addEventListener('click', e => {
  const b = e.target.closest && e.target.closest('[data-ct-act]'); if (!b) return;
  e.preventDefault(); e.stopPropagation();
  const a = b.dataset.ctAct;
  if (a === 'install') install();
  else if (a === 'admin') SH.requireAdmin(st && st.installed ? t('to read the processor’s temperature through PawnIO.') : t('to install PawnIO and read the processor’s temperature.'));
  else if (a === 'site') openPage();
  else if (a === 'lhm') openPage('https://github.com/LibreHardwareMonitor/LibreHardwareMonitor');
  else if (a === 'hide') { SH.setSetting('cpuTempOffer', false); SH.toast(t('Hidden. You can turn it back on in Settings > General.')); }
});
async function openPage(url = PAGE) {
  const r = await SH.call('open_url', url);
  if (r === undefined) window.open(url, '_blank', 'noopener');
}

/* ---------- Quick install: the confirmation, then App Hangar's winget runner ---------- */
const mbTxt = v => v == null || isNaN(v) ? '' : (v < 10 ? SH.fmt1(v) : Math.round(v)) + ' MB';
function stepText(q) {
  if (!q) return t('Getting ready…');
  if (q.wait && q.st === 'down') return t('Waiting for another installation to finish…');
  if (q.note === 'uac') return t('Windows is asking for permission: look for the flashing shield in the taskbar');
  if (q.st === 'down') return q.mb ? t('Downloading, {got} of {total}', { got: mbTxt(q.mb * (q.p || 0)), total: mbTxt(q.mb) }) : q.p ? t('Downloading, {pct}%', { pct: Math.round(q.p * 100) }) : t('Getting ready…');
  if (q.st === 'inst') return t('Installing…');
  return t('Getting ready…');
}
function confirmBody(el) {
  el.innerHTML = `<p class="ms-p">${esc(t('PawnIO is a Windows kernel driver made by namazso. It’s free, but closed-source.'))}</p>
    <ul class="ms-list">
      <li>${esc(t('StellarHub uses it only to read the processor’s sensors, through LibreHardwareMonitor’s open-source library.'))}</li>
      <li>${esc(t('winget installs it from its official package (namazso.PawnIO), with administrator rights.'))}</li>
      <li>${esc(t('Windows may ask you to restart the PC to finish.'))}</li>
      <li>${esc(t('You can uninstall it whenever you like, like any other program.'))}</li>
    </ul>`;
}
function progBody(el) {
  el.innerHTML = `<div class="ct-prog" role="status" aria-live="polite"><span class="ct-step">${esc(stepText(prog))}</span><div class="bar"><span class="ct-bar"></span></div></div>`;
  setBar(el);
}
function setBar(el) {
  const b = el && $('.ct-bar', el), s = el && $('.ct-step', el); if (!b) return;
  const p = !prog ? 0 : prog.st === 'inst' ? .92 : (prog.p || 0) * .85;
  b.style.transform = `scaleX(${Math.max(.03, p).toFixed(3)})`; b.parentElement.classList.toggle('busy', !prog || prog.st === 'inst');
  const txt = stepText(prog); if (s.textContent !== txt) s.textContent = txt;
}
function install() {
  if (job) { showProgress(); return; }
  if (SH.closeComponent) SH.closeComponent(true);  /* the CPU sheet underneath would take Esc first */
  SH.minisheet.open({ id: 'cputemp', icon: 'shield', title: t('Install PawnIO?'), sub: t('Kernel driver by namazso'), body: confirmBody,
    actions: [{ label: t('Cancel'), ghost: true }, { label: t('Install PawnIO'), icon: 'download', pri: true, keep: true, run: h => start(h) }] });
}
function showProgress() {
  SH.minisheet.open({ id: 'cputemp', icon: 'download', title: t('Installing PawnIO'), body: progBody, actions: [{ label: t('Hide'), pri: true }] });
}
async function start(h) {
  if (job) return;
  if (!state.admin && st && !st.dry && IN_APP) { h.close(); SH.requireAdmin(t('to install PawnIO and read the processor’s temperature.')); return; }
  prog = null;
  h.update({ title: t('Installing PawnIO'), sub: '', actions: [{ label: t('Hide'), pri: true }] }); h.update(progBody);
  let r, err = null;
  try {
    /* sound 'task': the progress ticks, and an activity of its own (the dock) while the sheet is hidden */
    job = SH.job('lhm', 'install', [], { sound: 'task', label: t('Installing PawnIO'),
      onProgress(m) { prog = ((m.data || {}).items || [])[0] || prog; const cur = SH.minisheet.current; if (cur && cur.id === 'cputemp' && cur.open) setBar(cur.el); } });
    r = await job;
    if (r === undefined) r = await sampleInstall();
  } catch (e) { err = e; }
  job = null;
  done(r, err);
}
/* sample mode: what a good install looks like, nothing installed */
async function sampleInstall() {
  for (let i = 1; i <= 10; i++) { prog = { st: 'down', p: i / 10, mb: 1.4 }; const c = SH.minisheet.current; if (c && c.id === 'cputemp') setBar(c.el); await new Promise(r => setTimeout(r, 160)); }
  prog = { st: 'inst', p: 1 }; const c = SH.minisheet.current; if (c && c.id === 'cputemp') setBar(c.el);
  await new Promise(r => setTimeout(r, 900));
  const reboot = new URLSearchParams(location.search).get('ctresult') === 'reboot', fail = new URLSearchParams(location.search).get('ctresult') === 'fail';
  return fail ? { ok: false, st: 'fail', msg: t('The download failed. Check the internet connection and try again.') } : { ok: true, st: 'done', reboot, dry: true };
}
function done(r, err) {
  const cur = SH.minisheet.current, here = cur && cur.id === 'cputemp' && cur.open;
  let title, msg, kind;
  if (r && r.needAdmin) { if (here) cur.close(); SH.requireAdmin(t('to install PawnIO and read the processor’s temperature.')); return; }
  if (err && err.cancelled) { title = t('Install PawnIO?'); msg = t('Cancelled'); kind = 'warning'; }
  else if (err || !r || !r.ok) { title = t('PawnIO wasn’t installed'); msg = (r && (r.info && r.info.text || r.msg)) || (err && err.message) || t('the task failed'); kind = 'error'; }
  else if (r.reboot) { title = t('PawnIO is installed'); msg = t('Restart the PC to finish; the processor’s temperature then shows up in StellarHub.'); kind = 'warning'; }
  else { title = t('PawnIO is installed'); msg = r.dry ? t('Dry run: nothing was installed.') : t('The processor’s temperature shows up in a few seconds.'); kind = 'success'; }
  if (r && r.status) st = r.status;
  refresh(true);
  if (here) { cur.update({ title, sub: '', actions: [...(r && r.ok && r.reboot && SH.power ? [{ label: t('Restart…'), icon: 'power', run: () => SH.power.restartPrompt({ source: 'hangar' }) }] : []), { label: t('Close'), pri: true }] }); cur.update(el => { el.innerHTML = `<p class="ms-p ct-res ${kind}">${esc(msg)}</p>`; }); SH.sound(kind); }
  else SH.toast(`${title}. ${msg}`, { kind });
}

/* ---------- Settings > General ---------- */
SH.settingsRows.add('general', {
  html: () => { if (!SH.has('cpuTempOffer')) return ''; const on = state.settings.cpuTempOffer !== false, lab = t('Offer to turn on CPU temperature');
    return `<div class="set inline"><div class="lbl"><div>${lab}<span>${t('When Windows doesn’t report the processor’s temperature, Home and Live Monitor suggest PawnIO, a free driver StellarHub can read it through.')}</span></div></div><button class="toggle${on ? ' on' : ''}" data-key="cpuTempOffer" aria-label="${esc(lab)}"><i></i></button></div>`; },
});

/* Settings > About: where the direct reading comes from */
SH.settingsRows.add('about', {
  html: () => !SH.has('cpuTempOffer') ? '' : `<div class="set inline"><div class="lbl"><div>${t('Processor temperature')}<span>${t('Read through PawnIO (by namazso, installed only if you choose to) with LibreHardwareMonitorLib (MPL-2.0), which includes PawnIO’s modules (LGPL-2.1).')}</span></div></div><button class="btn sec" data-ct-act="lhm">${ic('external')}GitHub</button></div>`,
});

/* sample mode: no temperature at all, so the offer shows */
if (SAMPLE && !IN_APP) { try { Object.defineProperty(SH.tele.v, 'cpuTemp', { get: () => null, set() {}, configurable: true }); } catch (e) { console.error(e); } }

SH.cpuTemp = { decide, text, paint, refresh, install, get status() { return st; }, offering: () => !!current() };
})();
