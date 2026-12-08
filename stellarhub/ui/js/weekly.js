/* StellarHub · Weekly report (3.0.0). Once a week the engine (engine/weekly.py) writes a short report and says so:
   SH.emit('weekly', { kind: 'ready', id, toast }). Here: the toast with View when the window was on screen (hidden in the
   tray, the engine sent a Windows notification instead, whose click asks SH.emit('opensheet', { kind: 'weekly' })), the
   one row in Home > Recently, the sheet (SH.minisheet), the Weekly report switch in Settings > General and the palette's
   "Open the last weekly report" (only while there is one). Nothing else, anywhere.
   The report keeps its lines as { k, v }: they are written here, in the language of the moment.
   Outside the app (sample mode) it shows a made-up week; ?weekly=sheet | warn | quiet | toast | settings shows it by itself. */
'use strict';
(() => {
const { esc, ic } = SH;
const t = SH.t;
const IN_APP = !!SH.inApp; // inside the app, not sample mode (core.js decides)
let last = null;   /* the last report, for the palette's `when` and the toast */

/* ---------- sample mode: a week made up, so the sheet can be seen and tested in a browser ---------- */
const Q = (() => { try { return new URLSearchParams(location.search).get('weekly') || ''; } catch { return ''; } })();
function sample() {
  const iso = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  const to = new Date(2026, 10, 29), from = new Date(2026, 10, 23);
  const quiet = Q === 'quiet', warn = Q === 'warn';
  return { id: '2026-W48', from: iso(from), to: iso(to), at: Math.round(to.getTime() / 1000), seen: false,
    lines: quiet ? [] : [{ k: 'freed', v: 4.2 }, { k: 'upd', v: { apps: 6, drv: 1 } }, { k: 'rm', v: 2 }, { k: 'fixed', v: 3 }, { k: 'runs', v: 5 }],
    health: warn ? { level: 'warn', text: null } : { level: 'ok', text: null },
    tip: warn ? { k: 'alert', v: { id: 'S1', level: 'warn' } } : { k: 'junk', v: 2.6 } };
}

async function fetchLatest() {
  let r;
  try { r = IN_APP ? await SH.engine('weekly', 'latest') : sample(); } catch { r = null; }
  last = r && r.id ? r : null;
  return last;
}

/* ---------- the texts ---------- */
const n = v => SH.fmtInt(v);
function day(iso) {
  const [y, m, d] = String(iso || '').split('-').map(Number);
  if (!y || !m || !d) return '';
  return new Date(y, m - 1, d).toLocaleDateString(SH.i18n.locale, { day: 'numeric', month: 'short' });
}
const range = r => t('{from} – {to}', { from: day(r.from), to: day(r.to) });
function lineText(l) {
  const v = l && l.v;
  switch (l && l.k) {
    case 'freed': return t('Freed {gb} GB of space.', { gb: SH.fmt1(v) });
    case 'upd': {
      const a = +(v && v.apps) || 0, d = +(v && v.drv) || 0;
      if (a && d) return a === 1 ? (d === 1 ? t('Updated 1 app and 1 driver.') : t('Updated 1 app and {m} drivers.', { m: n(d) }))
        : (d === 1 ? t('Updated {n} apps and 1 driver.', { n: n(a) }) : t('Updated {n} apps and {m} drivers.', { n: n(a), m: n(d) }));
      if (a) return a === 1 ? t('Updated 1 app.') : t('Updated {n} apps.', { n: n(a) });
      return d === 1 ? t('Updated 1 driver.') : d ? t('Updated {n} drivers.', { n: n(d) }) : '';
    }
    case 'rm': return v === 1 ? t('Removed 1 program.') : t('Removed {n} programs.', { n: n(v) });
    case 'fixed': return v === 1 ? t('Fixed 1 problem.') : t('Fixed {n} problems.', { n: n(v) });
    case 'runs': return v === 1 ? t('Scheduled tasks ran once.') : t('Scheduled tasks ran {n} times.', { n: n(v) });
  }
  return '';
}
/* health.headline(7)'s whole line ("Health: one thing to look at. {what}": a plain text, or a message { t, v } translated
   here). A steady week is always said in the language of the moment, and when the tip is that same alert the line keeps
   to its first sentence, so the alert's words are not said twice (the tip says them, with its button). */
function healthText(h, tip) {
  if (!h) return '';
  const warn = h.level === 'warn' || h.level === 'bad';
  if (!warn) return t('Health: steady.');
  if (tip && tip.k === 'alert') return t('Health: one thing to look at.');
  const own = typeof h.text === 'string' ? h.text : h.text && typeof h.text.t === 'string' ? t(h.text.t, h.text.v) : '';
  return own || t('Health: one thing to look at.');
}
const TIPS = {
  alert: v => ({ text: (v && v.text) || t('Health over time found something worth a look.'), label: t('Take a look'), icon: 'alert', health: true }),
  updates: v => ({ text: t('Programs to update: {n}.', { n: n(v) }), label: t('See updates'), icon: 'updater', go: 'updater', tab: 'overview' }),
  junk: v => ({ text: t('About {gb} GB can be cleaned.', { gb: SH.fmt1(v) }), label: t('Clean up'), icon: 'broom', go: 'optimizer', tab: 'clean' }),
  restore: () => ({ text: t('There’s no recent restore point. Create one in a minute.'), label: t('Create a restore point'), icon: 'restore', go: 'settings', section: 'backups' }),
  boot: () => ({ text: t('Startup got slower. See which apps start with Windows.'), label: t('Review startup apps'), icon: 'bolt', go: 'optimizer', tab: 'startup' }),
  routines: () => ({ text: t('StellarHub can clean up every week by itself.'), label: t('Set it up'), icon: 'autopilot', go: 'autopilot', tab: 'routines' }),
};
const tipOf = r => r.tip && TIPS[r.tip.k] ? TIPS[r.tip.k](r.tip.v) : null;

function bodyHTML(r) {
  const lines = (r.lines || []).map(lineText).filter(Boolean);
  const h = healthText(r.health, r.tip), tip = tipOf(r);
  return (lines.length ? `<ul class="ms-list wk-lines">${lines.map(s => `<li>${esc(s)}</li>`).join('')}</ul>`
    : `<p class="ms-p wk-quiet">${esc(t('A quiet week: nothing needed your attention.'))}</p>`)
    + (h ? `<p class="wk-health" data-level="${esc(r.health.level)}">${esc(h)}</p>` : '')
    + (tip ? `<div class="wk-tip"><span class="wk-ti">${ic(tip.icon)}</span><p>${esc(tip.text)}</p><button class="btn sec sm" data-wk-tip>${esc(tip.label)}</button></div>` : '');
}

/* ---------- the sheet ---------- */
function turnOff() {
  SH.setSetting('weeklyReport', false);
  SH.toast(t('Weekly reports are off. You can turn them on again in Settings > General.'), { ms: 9000,
    action: { label: t('Undo'), sound: 'undo', run: () => SH.setSetting('weeklyReport', true) } });
}
/* the tip's button: the module (or Settings section) it is about; the health alert opens Health over time's sheet in place
   of this one when that is there, else Live Monitor's health */
function runTip(tip, h) {
  if (tip.health) {
    if (SH.health && typeof SH.health.open === 'function') { SH.health.open(); return; }
    SH.emit('opensheet', { kind: 'health' });
    if (!h.open) return;   /* replaced by the health sheet */
    tip = { go: 'monitor', tab: SH.has && !SH.has('monitor.health') ? 'overview' : 'health' };   /* 4.0.0: no such tab on macOS / Linux */
  }
  SH.sound.claim();   /* the view it opens makes the sound */
  h.close();
  setTimeout(() => SH.go(tip.go, tip.section ? { section: tip.section } : { tab: tip.tab }), 160 * SH.motion());
}
function open(r, origin) {
  if (!r || !SH.minisheet) return null;
  return SH.minisheet.open({ id: 'weekly', icon: 'calendar', title: t('Your week'), sub: range(r), origin,
    body(el, h) {
      el.innerHTML = bodyHTML(r);
      const b = el.querySelector('[data-wk-tip]'), tip = tipOf(r);
      if (b && tip) b.addEventListener('click', () => runTip(tip, h));
    },
    actions: [{ label: t('Don’t send weekly reports'), ghost: true, run: turnOff }, { label: t('Close'), pri: true }],
    onClose() {
      if (r.seen || !IN_APP) return;
      r.seen = true;
      SH.engine('weekly', 'dismiss', r.id).catch(() => {});
    } });
}
async function openLatest(origin) { const r = await fetchLatest(); return r ? open(r, origin) : null; }

/* ---------- a new report: the toast (the window was on screen) and the row in Home > Recently ---------- */
function logRow(r) {
  if ((SH.state.settings.activity || []).some(e => e && e.x && e.x.k === 'report' && e.x.id === r.id)) return;
  SH.logActivity(t('Weekly report ready'), { sub: range(r), ic: 'calendar', go: 'weekly', x: { k: 'report', id: r.id } });
}
function announce(r, toast) {
  logRow(r);
  if (toast) SH.toast(t('Your week with StellarHub'), { group: 'weekly', ms: 12000, action: { label: SH.tc('weekly', 'View'), run: () => open(r) } });
}
SH.on('weekly', async d => {
  if (!d || d.kind !== 'ready') return;
  const r = await fetchLatest();
  if (r && r.id === d.id) announce(r, d.toast !== false);
});
/* the Windows notification was clicked: the engine showed the window and wants the sheet */
SH.on('opensheet', d => { if (d && d.kind === 'weekly') openLatest(); });
/* the Recently row (data-go="weekly"): the sheet, not a module (Home's own handler would look for one) */
document.addEventListener('click', e => {
  const b = e.target.closest && e.target.closest('[data-go="weekly"]'); if (!b) return;
  e.preventDefault(); e.stopPropagation();
  openLatest(b);
}, true);

/* ---------- Settings > General, the palette ---------- */
SH.settingsRows.add('general', {
  html: () => SH.has && !SH.has('weekly') ? '' : SH.settingsKit.tog('weeklyReport', t('Weekly report'), t('Once a week, a short summary of what StellarHub did and how your PC’s health is trending.')),
});
SH.actions.add([{ t: t('Open the last weekly report'), ic: 'calendar', when: () => !!last, run: () => openLatest() }]);

SH.apiReady.then(fetchLatest);
if (!IN_APP && Q) {
  /* toast: the toast and the row in Home > Recently; settings: Settings > General; else the sheet */
  const go = () => setTimeout(async () => {
    const r = await fetchLatest();
    if (Q === 'settings') SH.go('settings', { section: 'general' });
    else if (Q === 'toast') { announce(r, true); const b = document.querySelector('#nxSeg [data-v="recent"]'); if (b) b.click(); }
    else open(r);
  }, 900);
  if (SH.booted) go(); else SH.on('boot', go);
}
SH.weekly = { open: openLatest, text: { line: lineText, health: healthText, tip: tipOf, range } };
})();
