"""What the page costs to start and to open a view on a slow 2-core PC (round 6, measured in headless Edge on an
Intel Core m3-6Y30).

- The first AudioContext of the page (the start sound's preload) starts Chromium's audio service: ~160-200 ms of the
  main thread, which ran inside the boot and held the first frame, and so the window, back. It runs in the task after
  that frame now.
- Under the loading screen (opaque) the sky is drawn once (it readies the canvas) and not again until the screen fades.
- Number and date formatters are made once (toLocaleString with options built a new one at every call, ~70-250 us).
- Home's live numbers are written in place: rewriting their HTML added an element at every sample, and core.js looked
  through the whole view again for scrolling areas each time.
- Settings opening (and each Tab press in a dialog) asks checkVisibility only of the controls it needs, not of all.
The functions run in Node, taken from the real files, with a small stand-in for the page."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UI = os.path.join(ROOT, "stellarhub", "ui")


def read(*p):
    with open(os.path.join(UI, *p), encoding="utf-8") as fh:
        return fh.read()


def block(src, start, end):
    i = src.index(start)
    return src[i:src.index(end, i) + len(end)]


def has_node():
    try:
        return subprocess.run(["node", "--version"], capture_output=True, shell=True).returncode == 0
    except OSError:
        return False


def node(code):
    d = tempfile.mkdtemp()
    try:
        f = os.path.join(d, "t.js")
        with open(f, "w", encoding="utf-8") as fh:
            fh.write(code)
        r = subprocess.run(["node", f], capture_output=True, text=True, encoding="utf-8", timeout=60)
        assert r.returncode == 0, r.stdout + r.stderr
        return json.loads(r.stdout.strip().splitlines()[-1])
    finally:
        shutil.rmtree(d, True)


class StartPath(unittest.TestCase):
    def test_the_audio_context_is_not_made_in_the_boot(self):
        snd = read("js", "sounds.js")
        boot = block(snd, "SH.on('boot', () => {", "\n});")
        # the start sound is preloaded in the task after the frame that shows the window, never in the boot itself
        self.assertIn("requestAnimationFrame(() => setTimeout(() => { if (soundsOn()) sound.preload(['app_start']); }, 0));", boot)
        self.assertNotIn("\n  if (soundsOn()) sound.preload(['app_start']);", boot)
        # and it is played when Python says the window is on screen, as before
        self.assertIn("else sound('app_start', { visible: true });", snd)

    def test_the_sky_is_drawn_once_under_the_loading_screen(self):
        shell = read("js", "shell.js")
        draw = block(shell, "function drawStars(dt, t) {", "\n}\n")
        guard = draw.index("if (skyBoot) {")
        # after the size checks, before anything is stepped or drawn
        self.assertLess(draw.index("sizeStars();"), guard)
        self.assertLess(guard, draw.index("mouse.x.step(dt)"))
        self.assertIn("if (skyBootDrawn) { starDirty = true; return; }", draw)
        self.assertIn("bootSky.isConnected && !bootSky.classList.contains('out')", draw)  # .out: bootDone, the fade starts
        self.assertIn("const bootSky = document.getElementById('boot');", shell)
        # bootDone still adds .out before it removes the screen
        done = block(shell, "function bootDone() {", "\n}\n")
        self.assertLess(done.index("classList.add('out')"), done.index("bootEl.remove()"))


class Fonts(unittest.TestCase):
    def test_the_fonts_home_needs_are_asked_for_with_the_page(self):
        """Home's entrance waits for document.fonts.ready: a font first asked for when Home is laid out (the display
        font's zero) was one more round trip to the app's server there."""
        html = read("index.html")
        head = html[:html.index("</head>")]
        for f in ("onest-latin", "unbounded-latin", "unbounded-zero"):
            self.assertIn(f'<link rel="preload" href="fonts/{f}.woff2" as="font" type="font/woff2" crossorigin>', head)
        self.assertIn("['onest-cyrillic', 'unbounded-cyrillic']", head)
        self.assertIn("if (l === 'ru' || l === 'uk')", head)
        css = read("css", "base.css")
        for f in ("onest-latin", "unbounded-latin", "unbounded-zero", "onest-cyrillic", "unbounded-cyrillic"):
            self.assertIn(f"url(../fonts/{f}.woff2)", css)  # the same files the stylesheet uses
            self.assertTrue(os.path.isfile(os.path.join(UI, "fonts", f + ".woff2")))
        # before the stylesheets, as the other two
        self.assertLess(head.index('href="fonts/unbounded-zero.woff2"'), head.index('<link rel="stylesheet" href="css/base.css">'))

    @unittest.skipUnless(has_node(), "needs Node")
    def test_cyrillic_only_for_russian_and_ukrainian(self):
        html = read("index.html")
        i = html.index("/* Russian and Ukrainian")
        js = html[html.index("(function ()", i):html.index("</script>", i)]
        res = node(r"""
const runs = [];
for (const [q, stored, nav] of [['', 'ru', 'en-US'], ['', 'uk', 'en'], ['?lang=ru', 'en', 'en'], ['', 'auto', 'ru-RU'], ['', null, 'uk-UA'],
                                 ['', 'en', 'ru-RU'], ['', null, 'en-US'], ['?lang=es', 'ru', 'ru'], ['', 'ja', 'ja']]) {
  const added = [];
  globalThis.location = { search: q }; globalThis.localStorage = { getItem: () => stored };
  Object.defineProperty(globalThis, 'navigator', { value: { languages: [nav], language: nav }, configurable: true, writable: true });  /* Node has its own */
  globalThis.document = { createElement: () => ({}), head: { appendChild: k => added.push(k.href) } };
  eval(""" + json.dumps(js) + r""");
  runs.push(added);
}
console.log(JSON.stringify(runs));
""")
        cyr = ["fonts/onest-cyrillic.woff2", "fonts/unbounded-cyrillic.woff2"]
        self.assertEqual(res, [cyr, cyr, cyr, cyr, cyr, [], [], [], []])


@unittest.skipUnless(has_node(), "needs Node")
class Formatters(unittest.TestCase):
    def test_kept_formatters_give_the_same_text(self):
        core = read("js", "core.js")
        src = block(core, "const intlKept = new Map();", "const fmtInt = v => intlFmt('n', LOCALE).format(Math.round(+v));")
        pct = block(core, "function fmtPct(v, dec = 0) {", "\n}")
        res = node("""
const out = x => console.log(JSON.stringify(x));
const bad = [];
for (const [LOCALE, lang] of [['en-US', 'en'], ['es-ES', 'es'], ['fr-FR', 'fr'], ['ru-RU', 'ru'], ['ja-JP', 'ja'], ['zh-CN', 'zh'], ['pt-BR', 'pt'], ['it-IT', 'it'], ['uk-UA', 'uk']]) {
  const PCT_SP = '';
  eval(%s + %s + `
  const old1 = v => (+v).toLocaleString(LOCALE, { minimumFractionDigits: 1, maximumFractionDigits: 1 });
  const oldInt = v => Math.round(+v).toLocaleString(LOCALE);
  const oldPct = (v, dec = 0) => { v = +v; if (!isFinite(v)) return '—'; const d = dec === 'auto' ? (v < 10 ? 1 : 0) : dec;
    return (d ? v.toLocaleString(LOCALE, { minimumFractionDigits: d, maximumFractionDigits: d }) : oldInt(v)) + PCT_SP + '%%'; };
  for (const v of [0, -0, 0.04, 1.25, 12.345, 999.95, 1234.5, 1234567.891, -3.3, NaN, '7.2', null, undefined, 1e21]) {
    if (fmt1(v) !== old1(v)) bad.push(['fmt1', LOCALE, v, fmt1(v), old1(v)]);
    if (fmtInt(v) !== oldInt(v)) bad.push(['fmtInt', LOCALE, v, fmtInt(v), oldInt(v)]);
    for (const dec of [0, 1, 2, 'auto']) if (fmtPct(v, dec) !== oldPct(v, dec)) bad.push(['fmtPct', LOCALE, v, dec]);
  }
  const opts = [{ month: 'short', day: 'numeric', year: 'numeric' }, { year: 'numeric', month: 'numeric', day: 'numeric' }, { year: 'numeric', month: '2-digit', day: '2-digit' },
    { day: 'numeric', month: 'short' }, { weekday: 'long', day: 'numeric', month: 'long' }];
  for (const d of [new Date(2026, 9, 14), new Date(2001, 0, 1, 23, 59), new Date(1999, 11, 31), new Date(NaN)])
    for (const o of opts) if (fmtLocalDate(d, o) !== d.toLocaleDateString(LOCALE, o)) bad.push(['date', LOCALE, String(d), o, fmtLocalDate(d, o), d.toLocaleDateString(LOCALE, o)]);
  const dt = new Date(2026, 2, 3, 7, 5); const o = { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' };
  if (fmtLocalDate(dt, o) !== dt.toLocaleString(LOCALE, o)) bad.push(['datetime', LOCALE]);
  if (fmtLocalDate(+dt, { hour: '2-digit', minute: '2-digit' }) !== dt.toLocaleTimeString(LOCALE, { hour: '2-digit', minute: '2-digit' })) bad.push(['time', LOCALE]);
  if (intlFmt('n', LOCALE, { minimumFractionDigits: 1, maximumFractionDigits: 1 }) !== intlFmt('n', LOCALE, NF1)) bad.push(['kept', LOCALE]);
  `);
}
out(bad);
""" % (json.dumps(src), json.dumps(pct)))
        self.assertEqual(res, [])

    def test_lists_use_the_kept_formatter(self):
        self.assertIn("const fmtDate = d => d ? SH.fmtLocalDate(d, DATE_OPTS, (SH.i18n && SH.i18n.locale) || 'en-US') : '—';", read("js", "modules", "remover.js"))
        dr = read("js", "modules", "drivers.js")
        self.assertIn("SH.fmtLocalDate(dt, DATE_LONG, LOCALE)", dr)
        self.assertIn("SH.fmtLocalDate(new Date(+y, +mo - 1, +d), DATE_DIGITS, LOCALE)", dr)
        self.assertLess(dr.index("const DATE_LONG"), dr.index("const fmtDate ="))
        self.assertIn("const fmtDate = t => SH.fmtLocalDate(new Date(t), DATE_OPTS, SH.i18n.locale);", read("js", "modules", "storage.js"))
        self.assertIn("fmtLocalDate,", read("js", "core.js"))


FAKE_DOM = r"""
class Text { constructor(d) { this.nodeType = 3; this.data = String(d); this.parent = null; } get textContent() { return this.data; } }
let added = 0;
class El {
  constructor(tag) { this.tagName = tag.toUpperCase(); this.nodeType = 1; this.childNodes = []; }
  get firstChild() { return this.childNodes[0] || null; }
  get firstElementChild() { return this.childNodes.find(n => n.nodeType === 1) || null; }
  get lastElementChild() { return [...this.childNodes].reverse().find(n => n.nodeType === 1) || null; }
  get textContent() { return this.childNodes.map(n => n.textContent).join(''); }
  set textContent(v) { this.childNodes = v === '' ? [] : [new Text(v)]; }
  append(...ns) { for (const n of ns) { const x = typeof n === 'string' ? new Text(n) : n; if (x.nodeType === 1) added++; this.childNodes.push(x); } }
  replaceChildren(...ns) { this.childNodes = []; this.append(...ns); }
  set innerHTML(h) { /* a <small> only, as Home writes */ this.childNodes = []; const m = /^(.*?)<small>(.*)<\/small>$/.exec(h);
    if (m) { const s = new El('small'); s.append(m[2]); this.append(m[1], s); } else this.append(h); }
  get html() { return this.childNodes.map(n => n.nodeType === 3 ? n.data : `<${n.tagName.toLowerCase()}>${n.textContent}</${n.tagName.toLowerCase()}>`).join(''); }
}
const document = { createTextNode: d => new Text(d), createElement: t => new El(t) };
"""


@unittest.skipUnless(has_node(), "needs Node")
class HomeVitals(unittest.TestCase):
    def test_written_in_place_with_the_same_markup(self):
        home = read("js", "home.js")
        fn = block(home, "function setVv(el, a, b) {", "\n}\n")
        self.assertIn("setVv(r.vv, a, b)", home)
        self.assertNotIn("r.vv.innerHTML", home)
        res = node(FAKE_DOM + "const dash = '—';\n" + fn + r"""
const seq = [['—'], [12, '%'], [13, '%'], ['4,2', 'of 16 GB'], ['—'], [7, '% charging'], [7, '%'], [8, '%']];
const a = new El('span'), b = new El('span'); a.textContent = dash; b.textContent = dash;
const bad = []; let addedAfterFirst = 0;
seq.forEach(([x, y], i) => {
  b.innerHTML = x === dash ? dash : `${x}<small>${y}</small>`;
  const before = added; setVv(a, x, y); if (i > 1 && seq[i - 1][0] !== dash) addedAfterFirst += added - before;
  if (a.html !== b.html) bad.push([i, a.html, b.html]);
});
console.log(JSON.stringify({ bad, addedAfterFirst }));
""")
        self.assertEqual(res["bad"], [])
        self.assertEqual(res["addedAfterFirst"], 0)  # a new number never adds an element


@unittest.skipUnless(has_node(), "needs Node")
class DialogFocus(unittest.TestCase):
    def test_same_first_focus_and_tab_cycle_as_checking_every_control(self):
        gp = read("js", "gamepad.js")
        helpers = block(gp, "const tabCands = root =>", "return list[i]; return null; };")
        self.assertIn("const l = tabCands(top), f = firstShown(l.filter(el => el.classList.contains('pri'))) || firstShown(l);", gp)
        tab = block(gp, "  const cands = tabCands(modal), first = firstShown(cands);", "first.focus(); }\n")
        res = node(r"""
let checks = 0;
const visible = el => { checks++; return el.vis; };
let ALL = [];
const $$ = (sel, root) => ALL;
""" + helpers + r"""
const oldTabbables = () => ALL.filter(el => !el.disabled && el.vis && !el.inert);
let seed = 7; const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
const bad = []; let checksNew = 0, checksOld = 0;
for (let n = 0; n < 400; n++) {
  const len = Math.floor(rnd() * 30);
  ALL = Array.from({ length: len }, (_, i) => ({ i, vis: rnd() < .7, disabled: rnd() < .1, inert: rnd() < .05, pri: rnd() < .1,
    classList: { contains(c) { return c === 'pri' && this.o.pri; } }, closest(s) { return this.inert ? {} : null; } }));
  ALL.forEach(e => { e.classList.o = e; });
  // first focus
  const l0 = oldTabbables(), f0 = l0.find(el => el.classList.contains('pri')) || l0[0] || null;
  checks = 0; const l = tabCands(null), f = firstShown(l.filter(el => el.classList.contains('pri'))) || firstShown(l); checksNew += checks; checksOld += ALL.filter(e => !e.disabled && !e.inert).length;
  if ((f0 && f0.i) !== (f && f.i)) bad.push(['first', n]);
  // Tab from each element (and from none), both directions
  for (const a of [null, ...ALL]) for (const shiftKey of [false, true]) {
    const run = (impl) => { let prevented = false, focused = null; const e = { key: 'Tab', shiftKey, preventDefault() { prevented = true; } };
      const document = { activeElement: a }; const modal = {};
      for (const x of ALL) x.focus = () => { focused = x.i; };
      impl(e, document, modal); return [prevented, focused]; };
    const oldImpl = (e, document) => { const list = oldTabbables(); if (!list.length) { e.preventDefault(); return; }
      const a = document.activeElement, i = list.indexOf(a);
      if (i < 0) { e.preventDefault(); list[e.shiftKey ? list.length - 1 : 0].focus(); }
      else if (e.shiftKey && i === 0) { e.preventDefault(); list[list.length - 1].focus(); }
      else if (!e.shiftKey && i === list.length - 1) { e.preventDefault(); list[0].focus(); } };
    const newImpl = new Function('e', 'document', 'modal', 'tabCands', 'firstShown', 'lastShown', 'visible', `(() => {
""" + tab.replace("\\", "\\\\").replace("`", "\\`") + r"""
    })()`);
    const o = run(oldImpl), w = run((e, d, m) => newImpl(e, d, m, tabCands, firstShown, lastShown, visible));
    if (JSON.stringify(o) !== JSON.stringify(w)) bad.push(['tab', n, a && a.i, shiftKey, o, w]);
  }
}
console.log(JSON.stringify({ bad: bad.slice(0, 5), nbad: bad.length, checksNew, checksOld }));
""")
        self.assertEqual(res["nbad"], 0, res["bad"])
        self.assertLess(res["checksNew"], res["checksOld"] / 2)


if __name__ == "__main__":
    unittest.main()
