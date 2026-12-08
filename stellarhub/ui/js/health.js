/* StellarHub · Health over time (3.0.0). Three places only:
   - Home's System health card: a tap (click, Enter, Space, controller A) opens the history sheet (SH.minisheet); at
     most one chip next to its title, only when a rule really trends badly and was not acknowledged (Got it).
   - the history sheet: up to 6 groups (Disks, Free space, Temperatures, Startup, Battery, Stability), each line with
     its value, an inline SVG sparkline (no canvas, nothing that loops) and one plain sentence from the engine.
   - Settings > Data: the Health history row (switch healthHistory, Clear), through SH.settingsRows.add('data', ...).
   Engine: SH.engine('health', 'summary' | 'alert' | 'ack' | 'clear' | 'status'); the sentences come translated from
   Python (engine/health.py). Outside the app (browser sample mode) a made-up 60-day history stands in: ?health=empty
   shows the first days, ?health=calm a PC with nothing to say. */
'use strict';
(() => {
const { $, $$, ic, esc } = SH;
const t = SH.t;
const GROUPS = [['disks', t('Disks'), 'ssd'], ['space', t('Free space'), 'storage'], ['temps', t('Temperatures'), 'temp'],
  ['boot', SH.tc('health', 'Startup'), 'power'], ['bat', t('Battery'), 'battery'], ['stab', t('Stability'), 'shield']];
const RANGES = [['30d', t('30 days')], ['1y', t('1 year')]];
const MIN_DAYS = 7;
const STATUS = { good: t('good'), look: t('needs a look'), noav: t('no antivirus') };

/* ---------- the engine, or the sample outside the app ---------- */
let sample = null;   /* sample mode: { ack: Set, cleared } once the engine answered "not here" (never inside the app) */
const IN_APP = !!SH.inApp; // inside the app, not sample mode (core.js decides)
async function eng(fn, ...args) {
  if (!sample) {
    let r;
    try { r = await SH.engine('health', fn, ...args); } catch (e) { console.error(e); return null; }
    if (r !== undefined) return r;
    if (IN_APP) return null;
    sample = { ack: new Set(), cleared: false };
  }
  return SAMPLE[fn] ? SAMPLE[fn](...args) : null;
}

/* ---------- the sparkline: a polyline in a 120 x 28 box, the range on x, a calm scale on y ---------- */
const MIN_SPAN = { '%': 10, GB: 10, '°C': 10, s: 10, '': 4 };
function spark(sp, range) {
  if (!sp || !Array.isArray(sp.pts) || sp.pts.length < 2) return '';
  const W = 120, H = 28, P = 3, n = Math.max(2, sp.n || 30);
  const ys = sp.pts.map(p => +p[1]);
  let lo = Math.min(...ys), hi = Math.max(...ys);
  const need = Math.max(MIN_SPAN[sp.unit] ?? 4, sp.unit === 'GB' ? hi * .05 : 0);  /* a small change looks small */
  if (hi - lo < need) { const mid = (hi + lo) / 2; lo = mid - need / 2; hi = mid + need / 2; }
  if (lo < 0 && Math.min(...ys) >= 0) { hi -= lo; lo = 0; }
  /* x from the first recorded day to today: a PC with 2 months of history fills the line in the 1-year view too */
  const x0 = Math.min(sp.pts[0][0], n - 2), X = x => (P + ((x - x0) / (n - 1 - x0)) * (W - 2 * P)).toFixed(1), Y = v => (H - P - ((v - lo) / (hi - lo)) * (H - 2 * P)).toFixed(1);
  const line = sp.pts.map(p => `${X(p[0])},${Y(p[1])}`).join(' ');
  const first = sp.pts[0], last = sp.pts[sp.pts.length - 1];
  const area = `${X(first[0])},${H - P} ${line} ${X(last[0])},${H - P}`;
  const label = t('From {a} to {b} in {range}', { a: sp.a, b: sp.b, range: (RANGES.find(r => r[0] === range) || RANGES[0])[1] });
  return `<svg class="hl-sp" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="${esc(label)}">`
    + `<polygon class="hl-sa" points="${area}"/><polyline class="hl-sl" points="${line}"/><circle class="hl-sd" cx="${X(last[0])}" cy="${Y(last[1])}" r="2.2"/></svg>`;
}

/* ---------- the sheet ---------- */
let cur = null;      /* { h, range, s } while the sheet is open */
const daysSub = n => n === 1 ? t('1 day recorded on this PC') : t('{n} days recorded on this PC', { n });
function rowHTML(r, g, s) {
  const named = r.title && r.title !== g[1], alert = s.alert;
  const acts = [];
  if (r.action && (r.level === 'warn' || r.level === 'bad'))
    acts.push(`<button class="btn sm sec" data-hl-go="${esc(r.action.go)}" data-hl-tab="${esc(r.action.tab || '')}">${esc(r.action.label)}</button>`);
  if (alert && alert.row === r.id) acts.push(`<button class="btn sm ghost" data-hl-ack="${esc(alert.id)}">${ic('check')}${esc(t('Got it'))}</button>`);
  return `<div class="hl-r lv-${esc(r.level || 'ok')}" data-row="${esc(r.id)}">`
    + `<div class="hl-top"><span class="hl-n">${named ? esc(r.title) : ''}</span>${s.days >= MIN_DAYS ? spark(r.spark, s.range) : ''}<b class="hl-v">${esc(r.value || '')}</b></div>`
    + `${r.text ? `<p class="hl-t">${esc(r.text)}</p>` : ''}${r.note ? `<p class="hl-note">${esc(r.note)}</p>` : ''}`
    + `${acts.length ? `<div class="hl-a">${acts.join('')}</div>` : ''}</div>`;
}
function bodyHTML(s) {
  const out = [];
  if (s.days < MIN_DAYS) {
    out.push(SH.emptyState({ art: 'first', small: true, cls: 'hl-es', title: esc(t('Your PC’s health diary has started')),
      text: esc(t('Once a day StellarHub notes a few numbers, only on this PC. Trends show up here after a week.')) }));
    if (s.enabled !== false) out.push(`<div class="hl-col"><span class="chip">${esc(t('Collecting: {n} of 7 days', { n: s.days }))}</span></div>`);
  }
  for (const g of GROUPS) {
    const rows = (s.rows || []).filter(r => r.group === g[0]);
    if (!rows.length) continue;
    out.push(`<section class="hl-g" data-g="${g[0]}"><h3 class="hl-gh">${ic(g[2])}<span>${esc(g[1])}</span></h3>${rows.map(r => rowHTML(r, g, s)).join('')}</section>`);
  }
  for (const n of s.notes || []) out.push(`<p class="ms-p hl-notes">${esc(n)}</p>`);
  return out.join('');
}
function paint(body, s, entrance) {
  body.innerHTML = bodyHTML(s);
  if (entrance && SH.effInt() !== 'min' && SH.assemble) SH.assemble(body, 0, 35, '.hl-es, .hl-col, .hl-g, .hl-notes');
}
function headHTML(range) {
  return `<div class="seg hl-seg" role="tablist" aria-label="${esc(t('Health over time'))}"><span class="ind"></span>${RANGES.map(([v, n]) =>
    `<button role="tab" data-hl-range="${v}" aria-selected="${v === range}"${v === range ? ' class="on"' : ''}>${esc(n)}</button>`).join('')}</div>`;
}
async function load(range, entrance) {
  const c = cur; if (!c) return;
  const s = await eng('summary', range);
  if (cur !== c || !c.h.open || c.range !== range) return;   /* closed, or another range was picked meanwhile */
  c.s = s || { days: 0, rows: [], notes: [], range, alert: null };
  c.s.range = c.s.range || range;
  c.h.update({ sub: c.s.days ? daysSub(c.s.days) : '' });
  c.h.update(body => paint(body, c.s, entrance));
  card();   /* the chip on Home follows what the sheet shows */
}
/* Live Monitor's Health tab (Windows' event log) does not exist on macOS / Linux (caps monitor.health): its overview */
const monTab = () => SH.has('monitor.health') ? 'health' : 'overview';
function open(origin) {
  if (!SH.minisheet) { SH.go('monitor', { tab: monTab() }); return null; }
  const c = { range: '30d', s: null };
  c.h = SH.minisheet.open({
    id: 'health', icon: 'ssd', title: t('Health over time'), sub: '', origin,
    head(el) { el.innerHTML = headHTML(c.range); requestAnimationFrame(() => { const sg = $('.hl-seg', el); if (sg && SH.placeSeg) SH.placeSeg(sg, true); }); },
    body(el) { el.innerHTML = '<div class="hl-wait"><span class="sk"></span><span class="sk"></span><span class="sk"></span></div>'; },
    actions: [{ label: t('Open Live Monitor'), icon: 'monitor', run() { if (SH.sound.claim) SH.sound.claim(); setTimeout(() => SH.go('monitor', { tab: monTab() }), 160 * SH.motion()); } },
      { label: t('Close'), pri: true }],
    onClose() { if (cur === c) cur = null; },
  });
  cur = c;
  load(c.range, true);
  return c.h;
}
/* the sheet's own clicks (on the mini sheet's layer, after its own handler): the range, a row's action, Got it */
const layer = $('.ms-o') || document;
layer.addEventListener('click', e => {
  const c = cur; if (!c || !c.h.open || !c.h.el.contains(e.target)) return;
  const rb = e.target.closest('[data-hl-range]');
  if (rb) {
    if (rb.classList.contains('on')) return;
    const sg = rb.parentElement;
    $$('[data-hl-range]', sg).forEach(b => { const on = b === rb; b.classList.toggle('on', on); b.setAttribute('aria-selected', String(on)); });
    if (SH.placeSeg) SH.placeSeg(sg);
    c.range = rb.dataset.hlRange; load(c.range, false); return;
  }
  const go = e.target.closest('[data-hl-go]');
  if (go) {
    /* the module makes the sound (navigate), not the sheet closing on the way */
    if (SH.sound.claim) SH.sound.claim();
    const m = go.dataset.hlGo, tab = go.dataset.hlTab; c.h.close();
    setTimeout(() => SH.go(m, tab ? { tab } : undefined), 160 * SH.motion()); return;
  }
  const ak = e.target.closest('[data-hl-ack]');
  if (ak) {   /* Got it: a button, so its click sounds like one */
    const id = ak.dataset.hlAck; ak.disabled = true;
    eng('ack', id).then(ok => { if (!ok) { ak.disabled = false; return; } if (c.s) c.s.alert = null; ak.remove(); card(); });
  }
});

/* ---------- Home's System health card: the chip and the label ---------- */
let cardGen = 0;
async function card() {
  const el = $('.healthp[data-health]'); if (!el) return;
  const g = ++cardGen;
  const a = await eng('alert');
  if (g !== cardGen || !el.isConnected) return;
  const chip = $('#hChip', el);
  if (chip) {   /* appears silently */
    if (a && a.chip) { chip.textContent = a.chip; chip.className = `chip h-chip ${a.level === 'bad' ? 'bad' : 'warn'}`; chip.setAttribute('title', a.text || ''); chip.hidden = false; }
    else { chip.hidden = true; chip.textContent = ''; }
  }
  const st = STATUS[el.dataset.status] || t('not checked yet');
  el.setAttribute('aria-label', t('System health: {status}. {trend}', { status: st, trend: a && a.chip ? a.chip : t('No trends to look at') }));
}
SH.on('home:return', () => card());
SH.on('setting', ({ key }) => { if (key === 'healthHistory') eng('status').then(() => card()); });

/* ---------- Settings > Data: Health history ---------- */
SH.settingsRows.add('data', {
  html() {
    if (!SH.has('health')) return '';   /* 4.0.0: SH.caps */
    const on = SH.state.settings.healthHistory !== false;
    return `<div class="set inline hl-set"><div class="lbl"><div>${esc(t('Health history'))}<span>${esc(t('A few numbers a day about this PC’s health, kept only on this PC for about a year.'))}</span></div></div>`
      + `<div class="hl-ctl"><button class="btn sec" data-hl-clear>${ic('trash')}<span>${esc(SH.tc('health', 'Clear'))}</span></button><button class="toggle${on ? ' on' : ''}" data-key="healthHistory" aria-label="${esc(t('Health history'))}"><i></i></button></div></div>`;
  },
  mount(sec) {
    const b = $('[data-hl-clear]', sec); if (!b) return;
    const label = $('span', b);
    eng('status').then(st => { if (st && !st.days && !st.bytes && b.isConnected) b.disabled = true; });
    let sure = 0;
    b.addEventListener('click', async () => {
      if (b.disabled) return;
      /* it cannot be undone: a second click, like the Recycle Bin (unless the user turned that off) */
      if (SH.state.settings.confirmDanger !== false && !sure) {
        sure = setTimeout(() => { sure = 0; if (b.isConnected) label.textContent = SH.tc('health', 'Clear'); }, 4000);
        label.textContent = t('Click again to clear'); return;
      }
      clearTimeout(sure); sure = 0; b.disabled = true; label.textContent = SH.tc('health', 'Clear');
      const ok = await eng('clear');
      if (ok) { SH.sound('delete'); SH.toast(t('Health history cleared.')); card(); }
      else b.disabled = false;
    });
  },
});

/* ---------- sample mode (outside the app): a believable, steady 60-day history ---------- */
function wave(i, k) {   /* a steady pseudo-random number in [-1, 1] for day i and series k (engine/fakepc.py's) */
  let x = (Math.imul(i, 2654435761) + Math.imul(k, 40503)) >>> 0;
  x = (x ^ (x >>> 13)) >>> 0; x = Math.imul(x, 1274126177) >>> 0;
  return ((x >>> 8) & 0xFFFF) / 32767.5 - 1;
}
const sampleKind = () => { try { return new URLSearchParams(location.search).get('health') || ''; } catch { return ''; } };
const fmtGB = v => (Math.abs(v) < 10 ? SH.fmt1(v) : SH.fmtInt(Math.round(v))) + ' GB';
function sampleSummary(range) {
  const kind = sampleKind(), all = sample.cleared ? 0 : kind === 'empty' ? 3 : 60, calm = kind === 'calm';
  const n = range === '1y' ? 365 : 30, days = [];
  for (let i = 0; i < all; i++) { if (wave(i, 1) > .82 && i < all - 1) continue; days.push(i); }
  const enough = days.length >= MIN_DAYS, last = all - 1;
  const pts = f => days.filter(i => last - i < n).map(i => [n - all + i, f(i)]);
  const sp = (f, fmt, unit) => { const p = pts(f); return enough && p.length > 1 ? { pts: p, n, a: fmt(p[0][1]), b: fmt(p[p.length - 1][1]), unit } : null; };
  const month = f => { const p = pts(f).filter(x => x[0] >= n - 30); return p.length > 1 ? p[p.length - 1][1] - p[0][1] : 0; };
  const T = x => enough ? x : null;
  const wear = i => 4 + (i >= 41 ? 1 : 0);
  const freeC = i => Math.round((1033 - i * .32 + (i > 20 ? 6 : 0) + wave(i, 2) * 1.5) * 10) / 10;
  const freeD = i => Math.round((calm ? 412 - i * .1 + wave(i, 13) : i < 40 ? 260 - i * .2 : 252 - (i - 40) * 9.6) * 10) / 10;
  const cpuT = i => Math.round(49 + wave(i, 3) * 3), gpuT = i => Math.round(44 + wave(i, 4) * 3);
  const lastD = all ? freeD(last) : 0, dToFull = Math.max(1, Math.round(lastD / 9.6)), dWarn = !calm && enough;
  const rows = [];
  if (all) {
    const dn = 'Samsung SSD 990 PRO 2TB', mw = month(wear), mc = month(freeC);
    rows.push({ id: 'disk:f4c1a92e07', group: 'disks', icon: 'ssd', title: dn, value: SH.fmtPct(wear(last)), level: 'ok', action: null,
      text: T(mw >= 1 ? t('{disk} lost {n}% of its life this month. That’s normal.', { disk: dn, n: mw }) : t('{disk} lost less than 1% of its life this month.', { disk: dn })),
      spark: sp(wear, SH.fmtPct, '%') });
    rows.push({ id: 'vol:C:', group: 'space', icon: 'storage', title: 'C:', value: fmtGB(freeC(last)), level: 'ok', action: null,
      text: T(Math.abs(mc) < 2 ? t('{drive} has {free} GB free, about the same as a month ago.', { drive: 'C:', free: SH.fmtInt(freeC(last)) })
        : mc < 0 ? t('{drive} lost {gb} GB of free space this month.', { drive: 'C:', gb: SH.fmtInt(Math.round(-mc)) })
          : t('{drive} gained {gb} GB of free space this month.', { drive: 'C:', gb: SH.fmtInt(Math.round(mc)) })),
      spark: sp(freeC, fmtGB, 'GB') });
    rows.push({ id: 'vol:D:', group: 'space', icon: 'storage', title: 'D:', value: fmtGB(lastD), level: dWarn ? 'warn' : 'ok',
      text: T(dWarn ? t('At this pace, {drive} fills up in about {n} days.', { drive: 'D:', n: dToFull }) : t('{drive} has {free} GB free, about the same as a month ago.', { drive: 'D:', free: SH.fmtInt(Math.round(lastD)) })),
      action: dWarn ? { go: 'storage', tab: 'map', label: t('See what takes up space') } : null, spark: sp(freeD, fmtGB, 'GB') });
    const med = f => { const v = days.slice(-7).map(f).sort((a, b) => a - b); return v[v.length >> 1]; };
    rows.push({ id: 'temp:cpu', group: 'temps', icon: 'temp', title: t('Processor'), value: `${cpuT(last)} °C`, level: 'ok', action: null,
      text: T(t('Typical processor temperature: {t} °C, steady.', { t: med(cpuT) })), spark: sp(cpuT, v => `${v} °C`, '°C') });
    rows.push({ id: 'temp:gpu', group: 'temps', icon: 'temp', title: t('Graphics'), value: `${gpuT(last)} °C`, level: 'ok', action: null,
      text: T(t('Typical graphics temperature: {t} °C, steady.', { t: med(gpuT) })), spark: sp(gpuT, v => `${v} °C`, '°C') });
    const boot = i => Math.round((21 + wave(i, 12) * 2.5) * 10) / 10, bootDays = days.filter(i => i % 3 === 0 || i === last);
    const bp = bootDays.filter(i => last - i < n).map(i => [n - all + i, boot(i)]);
    const b5 = bootDays.slice(-5).map(boot).sort((a, b) => a - b), bmed = b5[b5.length >> 1];
    rows.push({ id: 'boot', group: 'boot', icon: 'power', title: SH.tc('health', 'Startup'), value: `${SH.fmtInt(Math.round(bmed))} s`, level: 'ok', action: null,
      text: T(t('Windows takes about {s} s to start, the same as last month.', { s: SH.fmtInt(Math.round(bmed)) })),
      spark: enough && bp.length > 1 ? { pts: bp, n, a: `${SH.fmt1(bp[0][1])} s`, b: `${SH.fmt1(bp[bp.length - 1][1])} s`, unit: 's' } : null });
    const errs = i => wave(i, 11) > .55 ? 1 : 0, e30 = days.filter(i => last - i < 30).reduce((a, i) => a + errs(i), 0);
    rows.push({ id: 'stab', group: 'stab', icon: 'shield', title: t('Stability'), value: '', level: 'ok', action: null,
      text: T(e30 ? t('{n} errors in the system log this month, about the usual.', { n: e30 }) : t('No unexpected shutdowns or errors this month.')),
      spark: sp(errs, v => SH.fmtInt(v), '') });
  }
  const alert = dWarn && !sample.ack.has('S1') ? { id: 'S1', level: 'warn', chip: t('{drive} filling up', { drive: 'D:' }), row: 'vol:D:',
    text: t('At this pace, {drive} fills up in about {n} days.', { drive: 'D:', n: dToFull }), action: { go: 'storage', tab: 'map', label: t('See what takes up space') } } : null;
  return { days: days.length, since: null, range, rows, notes: [], alert, enabled: SH.state.settings.healthHistory !== false };
}
const SAMPLE = {
  summary: range => sampleSummary(range === '1y' ? '1y' : '30d'),
  alert: () => SH.state.settings.healthHistory === false ? null : sampleSummary('30d').alert,
  ack: id => { sample.ack.add(id); return true; },
  clear: () => { sample.cleared = true; return true; },
  status: () => { const s = sampleSummary('30d'); return { enabled: s.enabled, days: s.days, bytes: s.days * 600 }; },
};

/* test routes (screenshots, like shell.js' #drivers/all): #health opens the sheet over Home, #health=1y on its 1-year
   range, #health=settings shows Settings > Data */
SH.on('boot', () => {
  let h = ''; try { h = decodeURIComponent(location.hash.slice(1)); } catch {}
  if (!/^health(=(1y|settings))?$/.test(h)) return;
  setTimeout(() => {
    if (h === 'health=settings') { SH.go('settings', { section: 'data' }); return; }
    open($('.healthp[data-health]'));
    if (h === 'health=1y') setTimeout(() => { const b = $('[data-hl-range="1y"]'); if (b) b.click(); }, 500);
  }, 2600);
});

SH.health = { open, card, _spark: spark, _body: bodyHTML };
})();
