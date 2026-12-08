/* StellarHub · the graphics card Home shows, on a PC with two or more dedicated cards (issue #10: an RX 7900 XTX and an
   RX 6900 XT, where Home only ever showed one). Pure rules first (no DOM; tests/test_gpu_select.py runs them in Node),
   then, in the main window, SH.gpuSel: the list, the choice (setting homeGpu, the card's id; '' = the main card) and
   each other card's last minute of usage for the component sheet's chart.

   The cards come from pc_info's gpu component: the main one (the one the sample's own gpu fields are of, telemetry's
   card_order) and its other dedicated cards (gpu.others, kind 'discrete'). Each is known by its place on the PCI bus,
   never by its name or its position in a list (two cards of the same model have the same name). Their live values come
   from the sample's gpus list (every dedicated card, the main one first). With one card nothing changes anywhere. */
(function (root) {
  'use strict';
  const nil = x => x === null || x === undefined || Number.isNaN(x);
  const key = loc => (Array.isArray(loc) && loc.length ? loc.join(':') : '');

  /* [{id, name, vram, loc, main}], the main card first. live: the sample, for a PC whose saved sheet predates the
     list of other cards (it still shows them, from the sample's gpus) */
  function cards(gpu, live) {
    const out = [];
    if (gpu) {
      out.push({ id: key(gpu.loc) || 'main', name: gpu.title || '', vram: gpu.vram || null, loc: gpu.loc || null, main: true });
      (gpu.others || []).filter(o => o && o.kind === 'discrete').forEach((o, i) =>
        out.push({ id: key(o.loc) || `other${i}`, name: o.name || '', vram: o.vram || null, loc: o.loc || null, driver: o.driver || '', main: false }));
    }
    const g = live && Array.isArray(live.gpus) ? live.gpus : [];
    if (out.length < 2 && g.length > 1) {
      const main = out[0] || {};
      return g.map((c, i) => ({ id: key(c.loc) || (i ? `other${i - 1}` : main.id || 'main'), name: c.name || (i ? '' : main.name || ''),
        vram: c.vramTotal || (i ? null : main.vram || null), loc: c.loc || null, main: i === 0 }));
    }
    return out;
  }

  /* a card's entry in the sample's gpus: by PCI place, else by name when exactly one other card has it */
  function entry(card, v) {
    const all = (v && Array.isArray(v.gpus)) ? v.gpus : [];
    if (card.loc) { const at = all.find(c => c && c.loc && String(c.loc) === String(card.loc)); if (at) return at; }
    const same = all.slice(1).filter(c => c && c.name === card.name);
    return same.length === 1 ? same[0] : null;
  }

  /* the sample as Home shows it: the chosen card's values in the sample's own gpu fields (gpu, gpuTemp...). The main
     card (or no choice) is the sample itself, untouched */
  function view(v, card) {
    if (!v || !card || card.main) return v;
    const c = entry(card, v) || {};
    const val = x => (nil(x) ? null : x);
    return Object.assign({}, v, {
      gpu: val(c.gpu), gpuTemp: val(c.temp), gpuPower: val(c.power), gpuClock: val(c.clock), fanGpu: val(c.fan),
      vram: val(c.vram), vramTotal: val(c.vramTotal) ?? card.vram ?? null, gpuState: c.state || null,
      gpuHotspot: val(c.hotspot), gpuMemTemp: val(c.memTemp), gpuVolt: val(c.volt), gpuMemClock: val(c.memClock),
    });
  }

  /* the position of the card whose id is `want`, the main card (0) when it is not there (a card taken out) */
  function index(list, want) { const i = list.findIndex(c => c.id === want); return i < 0 ? 0 : i; }
  /* the id of the card `step` places away (wrapping), for the switch button and the controller */
  function next(list, want, step) {
    if (!list.length) return '';
    const n = list.length, i = index(list, want);
    return list[(((i + (step || 1)) % n) + n) % n].id;
  }
  /* "RX 7900 XTX" from "AMD Radeon RX 7900 XTX", "GeForce RTX 4090" from "NVIDIA GeForce RTX 4090" */
  const short = s => String(s || '').replace(/\(R\)|\(TM\)/gi, '').replace(/^(AMD|ATI)\s+Radeon\s+/i, '').replace(/^NVIDIA\s+/i, '')
    .replace(/^Intel\s+/i, '').replace(/\s+GPU$/i, '').replace(/\s{2,}/g, ' ').trim();

  const rule = { key, cards, entry, view, index, next, short };
  if (typeof module !== 'undefined' && module.exports) module.exports = rule;
  if (!root || !root.SH) return;
  const SH = root.SH;
  SH.gpuRule = rule;
  if (!SH.tele || !SH.state) return;

  /* ---------- the main window ---------- */
  const gpuComp = () => (SH.PC && Array.isArray(SH.PC.components) ? SH.PC.components.find(c => c.id === 'gpu') : null);
  const list = () => cards(gpuComp(), SH.tele.v);
  const chosen = (l = list()) => (l.length > 1 ? l[index(l, SH.state.settings.homeGpu || '')] : l[0]) || null;
  const hist = {};
  SH.gpuSel = {
    list, chosen, short,
    multi: () => list().length > 1,
    /* Settings > Home > Show every graphics card, with more than one */
    all: () => !!SH.state.settings.homeGpuAll && list().length > 1,
    /* the sample with the chosen card's values in its gpu fields (or a given card's) */
    view: (v = SH.tele.v, card) => view(v, card === undefined ? chosen() : card),
    live: (card, v = SH.tele.v) => view(v, card),
    pick(id) { if ((SH.state.settings.homeGpu || '') === id) return; SH.setSetting('homeGpu', id); },
    cycle(step) { const l = list(); if (l.length > 1) this.pick(next(l, (chosen(l) || {}).id, step || 1)); },
    /* usage over the last 120 samples of a card that is not the main one (the main one's is SH.tele.hist.gpu) */
    hist: id => hist[id] || null,
  };
  SH.tele.on(v => {
    if (!v || !Array.isArray(v.gpus) || v.gpus.length < 2) return;
    list().forEach(c => {
      if (c.main) return;
      const h = hist[c.id] || (hist[c.id] = Array(120).fill(0));
      const x = (entry(c, v) || {}).gpu; h.push(nil(x) ? 0 : x); h.shift();
    });
  });
})(typeof window !== 'undefined' ? window : globalThis);
