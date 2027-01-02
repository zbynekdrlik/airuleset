"""#1659: the phone's page (owner 1.1.2027, mockup webterm-phone-v2), by touch in Chromium.

Five projects: `alfa` asks a question, `beta` works, `delta` stands in a dialog, `gama`
cannot be read, `echo` is a shell whose read takes longer than the page's tick.
"""
import asyncio
import functools
import glob
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import cli_webterm as w  # noqa: E402
import cli_webterm_dash_template as template  # noqa: E402
import cli_webterm_gateway as gateway  # noqa: E402
import cli_webterm_phone as phone  # noqa: E402
import cli_webterm_phone_use as use  # noqa: E402
import test_webterm_keybar_1159 as kb  # noqa: E402
import test_webterm_phone_1287 as base  # noqa: E402
import test_webterm_tab_layout_1269 as layout  # noqa: E402

INV = [dict(base.INVENTORY[0])] + [dict(base.INVENTORY[1], id=i, label=i, preferred=i)
                                   for i in ("beta", "gama", "delta", "echo")]
WAITS = {"alfa": 1, "beta": 2, "delta": 5, "gama": 0, "echo": 0}
RULE = "─" * 176


def _screen(above, prompt="❯\u00a0", busy=False, foot="  wk 82%  opus5.6  I 4▲ · P 1 · U 1 · W 0  ctx 275K"):
    mode = "  ⏵⏵ bypass permissions on · 2 shells" + (" · esc to interrupt" if busy else "") + " · ↓ to manage"
    return "\n".join([above, "", RULE, prompt, RULE, foot, mode])


ASK = ("**Otázka — projekt alfa (ukážka):** Export je na https://alfa.example.com/export. <b>x</b>\n\n"
       "• **Len tlačidlo (odporúčam)** — pribudne v prehľade\n"
       "• **Každé ráno e-mailom** — pošle sa sám\n"
       "• iné — napíš vlastnú odpoveď\n\n"
       "❓ ASKED: stačí tlačidlo?\n\n⏳ WORKING: beží skúška")
DIALOG = ("● Bash(rm x)\n\n  Do you want to proceed?\n  ❯ 1. Yes\n    2. Yes, and don't ask again\n    3. No\n\n"
          "  Esc to cancel")
# What a device says of itself and its touch points; can it be one that is held in a hand?
DEVICES = [
    ("Linux; Android 16; SM-S938B", 5, True),
    ("iPhone; CPU iPhone OS 26_2 like Mac OS X", 5, True),
    ("Macintosh; Intel Mac OS X 10_15_7", 5, True),          # an iPad
    ("X11; Linux x86_64", 5, True),                           # asked for the desktop page; a big tablet does by itself
    ("Macintosh; Intel Mac OS X 10_15_7", 0, False),
    ("Windows NT 10.0; Win64; x64", 10, False),
    ("X11; CrOS x86_64 14541.0.0", 10, False),
    ("X11; Linux x86_64", 0, False),
]
SCREENS = {
    "alfa": _screen("● stará obrazovka", prompt="❯\u00a0\x1b[2mTry \"fix lint\"\x1b[0m"),
    "beta": _screen("● krok\n\n✢ Leavening… (48m 3s · ↓ 8.7k tokens)", prompt="❯\u00a0rozpísané", busy=True),
    "delta": DIALOG,
    "echo": "user@box:~$ ls\nsubor.txt\nuser@box:~$",
}
TALK = {"alfa": [{"r": "u", "t": "urob export"}] + [{"r": "a", "t": "krok %d" % i} for i in range(40)] + [{"r": "a", "t": ASK}],
        "beta": [{"r": "a", "t": "robím na tom"}], "delta": [{"r": "a", "t": "chcem niečo spustiť"}]}

# What the page reads out of a screen and a conversation: {name: [function, argument]}.
CASES = {
    "idle": ["screen", SCREENS["alfa"]],
    "busy": ["screen", SCREENS["beta"]],
    "hours": ["screen", _screen("● x (5s · y)…\n✻ Cooking… (1h 2m 3s · ↓ 1k)", busy=True)],
    "starting": ["screen", _screen("✻ Cooking…", busy=True)],
    "titled": ["screen", _screen("● x").replace("\n" + RULE + "\n❯", "\n" + RULE[:120] + " alfa ──\n❯")],
    "norepo": ["screen", _screen("● x", foot="  opus5.6  no-repo · U 12  disk 91%")],
    "dialog": ["screen", DIALOG],
    "list": ["screen", "● Zoznam:\n  1. jeden\n  2. dva\n$"],
    "ask": ["ask", TALK["alfa"]],
    "numbers": ["ask", [{"r": "a", "t": "- **1 (odporúčam)** — zosilniť o 11 dB. Ten ostane.\n- **3** — nič\n\n❓ NEEDS YOU: ktorú?"}]],
    "answered": ["ask", TALK["alfa"] + [{"r": "u", "t": "1"}]],
    "later": ["ask", TALK["alfa"] + [{"r": "a", "t": "Nasadené."}]],
    "again": ["ask", TALK["alfa"] + [{"r": "a", "t": "Čakám.\n\n❓ ASKED: stačí tlačidlo?"}]],
    "newer": ["ask", TALK["alfa"] + [{"r": "a", "t": "❓ ASKED: a akú farbu?"}]],
    "report": ["ask", [{"r": "a", "t": "Hotovo:\n- a\n- b\n\nTreba jedno rozhodnutie.\nEšte jedno.\nA toto.\n\n❓ ASKED: idem ďalej?"}]],
}

_DRIVER = r"""
const [,, pwPath, chromium, BASE, CASES, DEVICES] = process.argv;
const { chromium: cr } = require(pwPath);
(async () => {
  const b = await cr.launch({ executablePath: chromium, args: ['--no-sandbox'] });
  const out = { console: [], cases: {} };
  const watch = (p) => { p.on('console', m => { if (['error', 'warning'].includes(m.type())) out.console.push(m.text()); }); p.on('pageerror', e => out.console.push(String(e))); };
  const ph = await b.newContext({ viewport: { width: 390, height: 780 }, hasTouch: true, isMobile: true, userAgent: 'Mozilla/5.0 (Linux; Android 16)' });
  const p = await ph.newPage(); watch(p);
  const text = (s) => p.evaluate((s) => document.querySelector(s).innerText, s);
  const shown = (s) => p.evaluate((s) => getComputedStyle(document.querySelector(s)).display !== 'none', s);
  const got = (i) => p.evaluate((i) => { const t = made[i].contentWindow; return [t.__pastes, t.__sent]; }, i);
  const has = (s, t) => p.waitForFunction(([s, t]) => document.querySelector(s).textContent.includes(t), [s, t]);
  await p.goto(BASE + '/', { waitUntil: 'load' });
  await p.waitForFunction(() => made.length !== 0 && CFG.sessions.every((s, i) => made[i] && made[i].contentWindow && made[i].contentWindow.term));
  await p.waitForSelector('#phoneans button');
  await p.waitForSelector('#phoneproj.has-u');       // another project waits too
  const openProject = async (q) => { await p.tap('#phoneproj'); await p.fill('#phoneq', q); await p.tap('#phonerows button'); };
  for (const [k, [what, arg]] of Object.entries(JSON.parse(CASES))) out.cases[k] = await p.evaluate(([what, arg]) =>
    what === 'ask' ? phoneAsk(arg) : phoneScreen(phoneAnsiLines(arg)), [what, arg]);

  out.first = { name: await text('#phoneproj'), next: await p.locator('#phonenext').count(), stat: await text('#phonestat'),
    options: await p.evaluate(() => [...document.querySelectorAll('#phoneans button')].map((e) => e.innerText.replace(/\s+/g, ' '))),
    tabs: await shown('#tabbar'), keys: await shown('#keybar'), screen: await text('#phonescreen'), msgs: await p.locator('#phonehist .m').count(),
    last: await p.evaluate(() => document.querySelector('#phonehist .m:last-child').textContent),
    link: await p.evaluate(() => { const a = document.querySelector('#phonehist a'); return [a.href, a.target, a.rel]; }),
    more: await p.getAttribute('#phonemore', 'aria-label'), act: await p.getAttribute('#phoneact', 'aria-label') };
  out.layout = await p.evaluate(() => { const r = (s) => document.querySelector(s).getBoundingClientRect(), l = document.getElementById('phonelog');
    return { over: document.documentElement.scrollWidth - innerWidth, vh: innerHeight, head: r('#phonehead').top, bar: r('#phonebar').bottom,
      font: parseFloat(getComputedStyle(l).fontSize), log: l.clientHeight, atEnd: l.scrollHeight - l.scrollTop - l.clientHeight,
      targets: ['#phoneact', '#phoneproj', '#phoneans button', '#phonebox'].map((s) => r(s).height),
      meta: document.querySelector('meta[name=viewport]').content }; });

  await p.evaluate(() => { document.getElementById('phonelog').scrollTop = 0; });
  await p.waitForSelector('#phonedown.on');
  await p.waitForTimeout(1800);
  out.kept = await p.evaluate(() => document.getElementById('phonelog').scrollTop);
  await p.tap('#phonedown');

  await p.fill('#phonebox', 'a\nb\nc\nd');
  out.grown = await p.evaluate(() => document.getElementById('phonebox').clientHeight);
  await p.fill('#phonebox', 'nedopísané');
  await openProject('bet');
  await has('#phonehist', 'robím na tom');
  await has('#phonestat', 'pracuje');
  out.beta = { name: await text('#phoneproj'), stat: await text('#phonestat'), box: await p.inputValue('#phonebox'),
    more: await p.getAttribute('#phonemore', 'aria-label'), options: await p.locator('#phoneans button').count() };
  await p.tap('#phonemore');
  out.beta.stopped = await got(1);
  await p.tap('#phonestat button');
  out.terminal = { phone: await shown('#phone'), keys: await shown('#keybar'), tabs: await shown('#tabbar'), head: await shown('#phonehead') };
  await p.tap('#phoneback');
  out.terminal.back = await shown('#phone');
  await openProject('delt');
  await has('#phonescreen', 'Do you want');
  await p.waitForSelector('#phoneans button');
  await p.fill('#phonebox', 'text do dialógu');
  await p.tap('#phoneact');
  out.dialog = { name: await text('#phoneproj'), refused: [await got(3), await p.inputValue('#phonebox'), await text('#phonestate')],
    options: await p.evaluate(() => [...document.querySelectorAll('#phoneans button')].map((e) => e.innerText.replace(/\s+/g, ' '))) };
  await p.tap('#phoneans button:nth-child(3)');
  out.dialog.sent = await got(3);

  await openProject('alf');
  await has('#phonehist', 'krok 39');
  out.again = { name: await text('#phoneproj'), box: await p.inputValue('#phonebox') };
  await p.fill('#phonebox', '');
  await p.tap('#phoneans button:nth-child(3)');
  out.own = { focus: await p.evaluate(() => document.activeElement.id), got: await got(0) };
  await p.tap('#phoneans button:nth-child(1)');
  await p.waitForSelector('#phonesaid .m');
  out.answer = { got: await got(0), said: await text('#phonesaid'), options: await p.locator('#phoneans button').count() };
  await p.fill('#phonebox', 'ahoj <b>');
  await p.tap('#phoneact');
  out.typed = { got: await got(0), box: await p.inputValue('#phonebox') };
  await p.evaluate(() => document.querySelector('.tab[data-idx="0"]').classList.add('wt-offline'));
  await p.fill('#phonebox', 'zostaň');
  await p.tap('#phoneact');
  out.offline = { box: await p.inputValue('#phonebox'), got: await got(0), state: await text('#phonestate') };
  await p.evaluate(() => document.querySelector('.tab[data-idx="0"]').classList.remove('wt-offline'));

  await p.tap('#phoneproj');
  out.list = await p.evaluate(() => [...document.querySelectorAll('#phonerows > *')].map((e) => e.innerText.trim() + (e.matches('.has-u') ? ' *' : '')));
  out.mark = await p.evaluate(() => { const s = getComputedStyle(document.querySelector('#phonerows .has-u'), '::after'); return [s.backgroundColor, s.width]; });
  await p.fill('#phoneq', 'GÁM');
  out.found = await p.evaluate(() => [...document.querySelectorAll('#phonerows button')].map((e) => e.textContent));
  await p.tap('#phonerows button');
  await has('#phonestate', 'nedá načítať');
  out.failed = { name: await text('#phoneproj'), log: await text('#phonelog'), list: await shown('#phonelist') };
  await p.tap('#phoneproj');
  await p.fill('#phoneq', 'ech');
  await p.tap('#phonerows button');
  await has('#phonescreen', 'subor.txt');              // its read takes two ticks
  await p.tap('#phonemore');
  out.menu = await p.evaluate(() => [...document.querySelectorAll('#phonemenu > *')].map((e) => e.textContent));
  await p.addStyleTag({ content: '.tab { min-width: 220px; }' });      // as with sixty of them
  await p.tap('#phonemenu [data-m="terminal"]');
  await p.waitForTimeout(100);
  out.inSight = await p.evaluate(() => { const t = document.querySelector('.tab.active'), r = t.getBoundingClientRect(), s = t.parentElement.getBoundingClientRect();
    return [CFG.sessions[+t.dataset.idx].id, r.left >= s.left && r.left < s.right - 100]; });
  out.menuTerminal = await shown('#keybar');
  await p.tap('#keybar button[data-k="up"]');
  await p.tap('#phoneback');
  await p.tap('#phoneproj'); await p.fill('#phoneq', 'alf'); await p.tap('#phonerows button');
  await has('#phonehist', 'krok 39');
  await p.setViewportSize({ width: 390, height: 420 });
  await p.waitForTimeout(150);
  out.keyboard = await p.evaluate(() => { const l = document.getElementById('phonelog'); return [l.scrollHeight - l.scrollTop - l.clientHeight, l.clientHeight]; });
  await p.evaluate(() => wtUseSend());
  await p.waitForTimeout(300);
  await ph.close();

  const computer = async (b, opts) => {
    const d = await (await b.newContext(opts)).newPage(); watch(d);
    await d.goto(BASE + '/', { waitUntil: 'load' });
    await d.waitForSelector('.tab.has-u');
    return d.evaluate((devices) => ({
      off: ['#phone', '#phonehead', '#phonelist', '#keybar'].map((s) => getComputedStyle(document.querySelector(s)).display),
      tabs: [...document.querySelectorAll('#tabbar .tab, #tabmore')].filter((e) => e.getBoundingClientRect().width > 0).length,
      red: [...document.querySelectorAll('.tab.has-u')].map((e) => CFG.sessions[+e.dataset.idx].id),
      on: !!window.wtPhoneOn, meta: document.querySelector('meta[name=viewport]').content,
      reads: performance.getEntriesByType('resource').filter(e => e.name.includes('/phone-')).length,
      touch: matchMedia(KEYBAR_MEDIA).matches, hand: devices.map((d) => wtHandheld(...d)) }), JSON.parse(DEVICES));
  };
  // how often the numbers are asked for: each answer's `ts` names its reading. The page's
  // service worker would pass a route by, so the page's own fetch answers.
  const cl = await (await b.newContext()).newPage(); watch(cl);
  await cl.clock.install();
  await cl.addInitScript(() => { const real = window.fetch; window.T = { asked: [], ts: 1, step: 'load' };
    window.fetch = (url, o) => { if (url !== '/u-status') return real(url, o);
      T.asked.push(T.step); return Promise.resolve(new Response(JSON.stringify({ u: { beta: T.ts > 1 ? 1 : 0 }, ts: T.ts }))); }; });
  await cl.goto(BASE + '/', { waitUntil: 'load' });
  const later = async (step, ms, ts) => {
    await cl.evaluate(([step, ts]) => { T.step = step; if (ts) T.ts = ts; }, [step, ts]);
    await cl.clock.runFor(ms); await cl.evaluate(() => 0); };
  const hide = (on) => cl.evaluate((on) => { Object.defineProperty(document, 'hidden', { value: on, configurable: true });
    document.dispatchEvent(new Event('visibilitychange')); }, on);
  const red = () => cl.evaluate(() => [...document.querySelectorAll('.tab.has-u')].map((e) => CFG.sessions[+e.dataset.idx].id));
  await later('at once', 100);
  await later('15 s', 15000);
  await later('a slow reading', 15000);
  out.red = [await red()];
  await later('it is there', 15000, 2);
  out.red.push(await red());
  await later('a minute', 14000);
  await later('the same', 62000);
  await hide(true);
  await later('hidden', 180000);
  await later('seen again', 1);
  await hide(false);
  out.asked = await cl.evaluate(() => T.asked);
  await cl.close();
  out.desktop = await computer(b, { viewport: { width: 1280, height: 800 } });
  // a big Android tablet asks for the desktop page by itself
  const big = await (await b.newContext({ viewport: { width: 1280, height: 800 }, hasTouch: true, isMobile: true, userAgent: 'Mozilla/5.0 (X11; Linux x86_64)' })).newPage(); watch(big);
  await big.goto(BASE + '/', { waitUntil: 'load' });
  await big.waitForSelector('#phoneans button');
  out.tablet = await big.evaluate(() => [wtTouch(), !!window.wtPhoneOn]);
  await big.close();
  await b.close();
  // the owner's notebook: its Chrome knows of no pointer but the finger on the screen
  const nb = await cr.launch({ executablePath: chromium, args: ['--no-sandbox', '--touch-events=enabled',
    '--blink-settings=primaryPointerType=2,primaryHoverType=1,availablePointerTypes=2,availableHoverTypes=1'] });
  out.notebook = await computer(nb, { viewport: { width: 1536, height: 730 },
    userAgent: 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36' });
  await nb.close();
  process.stdout.write(JSON.stringify(out));
})().catch(e => { console.error('DRIVER-ERR', e && e.stack || e); process.exit(1); });
"""


class _Handler(base._Handler):
    used = {}

    def do_GET(self):
        sid = self.path.split("id=", 1)[-1].split("&", 1)[0]
        if self.path.startswith("/phone-history"):
            since = int(self.path.split("since=", 1)[1].split("&")[0])
            return self._json({"ok": sid in TALK, "of": "x", "from": since, "msgs": TALK.get(sid, [])[since:]})
        if self.path.startswith("/phone-read"):
            if sid == "echo":
                time.sleep(2)
            return self._json({"ok": True, "text": SCREENS[sid]} if sid in SCREENS else {"ok": False})
        if self.path.startswith("/u-status"):
            return self._json({"u": WAITS})
        return super().do_GET()

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        if self.path == "/phone-use":
            self.used.update(use.parse(body))
        self.send_response(204)
        self.end_headers()


class TestPhonePage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        node = shutil.which("node")
        pw = os.environ.get("WEBTERM_TEST_PLAYWRIGHT") or kb._find_node_playwright()
        chromium = (kb._find_chromium()
                    or next(iter(sorted(glob.glob("/opt/ms-playwright/chromium-*/chrome-linux64/chrome"))), None))
        if not (node and pw and chromium):
            raise unittest.SkipTest("node + playwright + chromium not all available")
        d = Path(tempfile.mkdtemp())
        cls.addClassCleanup(shutil.rmtree, str(d), True)
        (d / "index.html").write_text(
            w.render_dashboard_html(INV, ttyd_base="/t", phone_read=True, lane_u_status=True), encoding="utf-8")
        kb.pwa.write_pwa_assets(d, "zbynek")
        (d / "t").mkdir()
        (d / "t" / "index.html").write_text(base._STUB, encoding="utf-8")
        (d / "driver.js").write_text(_DRIVER, encoding="utf-8")
        srv = http.server.ThreadingHTTPServer(
            ("127.0.0.1", 0), functools.partial(_Handler, directory=str(d)))
        cls.addClassCleanup(srv.server_close)
        cls.addClassCleanup(srv.shutdown)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        r = subprocess.run([node, str(d / "driver.js"), pw, chromium,
                            "http://127.0.0.1:%d" % srv.server_address[1], json.dumps(CASES),
                            json.dumps([[{"userAgent": "Mozilla/5.0 (%s)" % ua, "maxTouchPoints": n}]
                                        for ua, n, _ in DEVICES])],
                           capture_output=True, text=True, timeout=150)
        if r.returncode:
            raise AssertionError("driver failed:\n%s\n%s" % (r.stdout, r.stderr))
        cls.out = json.loads(r.stdout.strip().splitlines()[-1])

    # ---- what the page reads ----
    def _see(self, name, *keys):
        return [self.out["cases"][name][k] for k in keys]

    def test_a_prompt_between_two_rules_is_not_drawn(self):
        self.assertEqual(self._see("idle", "framed", "busy", "draft"), [True, False, ""])   # a dim suggestion is no draft
        self.assertEqual(self._see("idle", "counts"), [["I 4", "U 1", "W 0"]])
        self.assertEqual(self._see("norepo", "counts"), [["U 12"]])
        self.assertTrue(self.out["cases"]["titled"]["framed"])

    def test_work_and_its_time(self):
        self.assertEqual(self._see("busy", "busy", "took", "draft"), [True, "48 min", "rozpísané"])
        self.assertEqual(self._see("hours", "took"), ["1 h 2 min"])
        self.assertEqual(self._see("starting", "busy", "took"), [True, ""])

    def test_a_dialog_has_choices_and_a_list_has_none(self):
        self.assertFalse(self.out["cases"]["dialog"]["framed"])
        self.assertEqual([(c["n"] + c["t"], c["on"]) for c in self.out["cases"]["dialog"]["choices"]],
                         [("1Yes", True), ("2Yes, and don't ask again", False), ("3No", False)])
        self.assertEqual(self._see("list", "framed", "choices"), [False, []])

    def test_the_open_question(self):
        ask = self.out["cases"]["ask"]
        self.assertEqual((ask["ask"], ask["far"]), ("stačí tlačidlo?", False))
        self.assertEqual(ask["list"], [{"n": "1", "t": "Len tlačidlo", "best": True},
                                       {"n": "2", "t": "Každé ráno e-mailom", "best": False},
                                       {"n": "3", "t": "iné", "best": False}])
        self.assertEqual(self.out["cases"]["numbers"]["list"],
                         [{"n": "1", "t": "zosilniť o 11 dB", "best": True}, {"n": "3", "t": "nič", "best": False}])

    def test_a_number_can_only_answer_the_newest_question(self):
        for case in ("answered", "newer", "report"):
            self.assertIsNone(self.out["cases"][case], case)
        for case in ("later", "again"):
            self.assertEqual(len(self.out["cases"][case]["list"]), 3, case)
            self.assertTrue(self.out["cases"][case]["far"], case)

    # ---- the page ----
    def test_it_opens_with_the_conversation(self):
        f = self.out["first"]
        self.assertEqual((f["name"].strip(), f["next"]), ("alfa", 0))        # no button that jumps to others
        self.assertEqual((f["tabs"], f["keys"], f["screen"]), (False, False, ""))
        self.assertEqual(f["msgs"], len(TALK["alfa"]))
        self.assertIn("<b>x</b>", f["last"])
        self.assertEqual(f["stat"].split(), ["I", "4", "U", "1", "W", "0"])
        self.assertEqual(f["options"], ["1 Len tlačidlo odporúčam", "2 Každé ráno e-mailom", "3 iné"])
        self.assertEqual((f["more"], f["act"]), ("Viac", "Poslať"))          # no dictation on this page
        self.assertEqual(f["link"], ["https://alfa.example.com/export", "_blank", "noopener"])

    def test_it_fits_the_phone(self):
        lay = self.out["layout"]
        self.assertLessEqual(lay["over"], 0)
        self.assertEqual(lay["head"], 0)
        self.assertAlmostEqual(lay["bar"], lay["vh"], delta=1)
        self.assertGreaterEqual(lay["font"], 13)
        self.assertGreaterEqual(min(lay["targets"]), 44)
        self.assertGreater(lay["log"], lay["vh"] * 0.45)
        self.assertLess(lay["atEnd"], 2)
        self.assertIn("user-scalable=no", lay["meta"])

    def test_a_tick_keeps_the_place_in_the_conversation(self):
        self.assertEqual(self.out["kept"], 0)

    def test_the_box_grows(self):
        self.assertGreater(self.out["grown"], 90)

    def test_while_claude_works(self):
        b = self.out["beta"]
        self.assertEqual((b["name"].strip(), b["more"], b["options"]), ("beta", "Zastaviť", 0))
        self.assertEqual(b["stat"].split("\n")[0].strip(), "pracuje 48 min ›")
        self.assertIn("› rozpísané", b["stat"])
        self.assertEqual(b["stopped"], [[], ["\x1b"]])

    def test_an_unsent_text_stays_with_its_project(self):
        self.assertEqual(self.out["beta"]["box"], "")
        self.assertEqual((self.out["again"]["name"].strip(), self.out["again"]["box"]), ("alfa", "nedopísané"))

    def test_the_whole_terminal_and_back(self):
        self.assertEqual(self.out["terminal"], {"phone": False, "keys": True, "tabs": True, "head": False, "back": True})
        self.assertTrue(self.out["menuTerminal"])
        self.assertEqual(self.out["inSight"], ["echo", True])

    def test_a_dialog_takes_a_choice_and_never_a_text(self):
        d = self.out["dialog"]
        self.assertEqual(d["name"].strip(), "delta")
        self.assertEqual(d["refused"], [[[], []], "text do dialógu", "Najprv vyber jednu z možností."])
        self.assertEqual(d["options"], ["1 Yes", "2 Yes, and don't ask again", "3 No"])
        self.assertEqual(d["sent"], [[], ["3"]])

    def test_an_option_answers(self):
        self.assertEqual(self.out["own"], {"focus": "phonebox", "got": [[], []]})      # "iné" is written by hand
        self.assertEqual(self.out["answer"], {"got": [["1"], ["\r"]], "said": "› \n1", "options": 0})

    def test_a_text_is_sent_through_the_projects_terminal(self):
        self.assertEqual(self.out["typed"], {"got": [["1", "ahoj <b>"], ["\r", "\r"]], "box": ""})

    def test_a_dead_connection_keeps_the_text(self):
        off = self.out["offline"]
        self.assertEqual((off["box"], off["got"]), ("zostaň", self.out["typed"]["got"]))
        self.assertIn("nie je pripojené", off["state"])

    def test_the_list_has_those_that_wait_first(self):
        # alfa was just answered: its count is minutes old, so it does not wait any more
        self.assertEqual(self.out["list"], ["Čakajú na teba", "beta *", "delta *", "Ostatné", "alfa", "echo", "gama"])
        self.assertEqual(self.out["mark"], ["rgb(231, 72, 86)", "10px"])          # the red of the tabs
        self.assertEqual(self.out["found"], ["gama"])

    def test_a_project_that_cannot_be_read_shows_nothing_of_another(self):
        f = self.out["failed"]
        self.assertEqual((f["name"].strip(), f["log"].strip(), f["list"]), ("gama", "", False))

    def test_the_menu(self):
        self.assertEqual(self.out["menu"], ["Zastaviť", "Vložiť skopírované", "Celý terminál"])

    def test_the_keyboard_keeps_the_newest_text_in_view(self):
        gap, height = self.out["keyboard"]
        self.assertLess(gap, 2)
        self.assertGreater(height, 60)

    def test_the_use_is_counted_by_name_only(self):
        used = _Handler.used
        self.assertEqual({k: used.get(k) for k in ("stop", "working", "choice", "option", "list", "open", "terminal", "key-up", "text")},
                         {"stop": 1, "working": 1, "choice": 1, "option": 1, "list": 6, "open": 6,
                          "terminal": 1, "key-up": 1, "text": 2})

    def test_a_computer_has_the_terminal_and_all_its_tabs(self):
        # #1670 (the owner, 2.1.2027): also a notebook whose browser knows only the finger
        self.assertTrue(self.out["notebook"]["touch"])
        for name in ("desktop", "notebook"):
            d = self.out[name]
            self.assertEqual(d["off"], ["none"] * 4, name)
            self.assertEqual((d["tabs"], d["on"], d["reads"]), (len(INV) + 1, False, 0), name)
            self.assertEqual(d["red"], ["alfa", "beta", "delta"], name)
            self.assertNotIn("user-scalable", d["meta"], name)

    def test_a_new_question_shows_within_about_a_minute(self):
        self.assertEqual(self.out["asked"], ["load", "15 s", "a slow reading", "it is there"] + ["the same"] * 5 + ["seen again"])
        self.assertEqual(self.out["red"], [[], ["beta"]])
        # every question of the page finds numbers old enough to start a new reading
        poll = int(re.search(r"U_POLL_MS = (\d+)", Path(template.__file__).read_text(encoding="utf-8")).group(1)) / 1000
        self.assertLess(gateway.U_STATUS_STALE_S, poll - 10)
        self.assertLessEqual(gateway.U_STATUS_SPAWN_GUARD_S, gateway.U_STATUS_STALE_S)

    def test_a_phone_is_known_by_its_system(self):
        for d, got in zip(DEVICES, self.out["desktop"]["hand"]):
            self.assertEqual(got, d[2], d)
        self.assertEqual(self.out["tablet"], [True, True])

    def test_console_is_clean(self):
        self.assertEqual([c for c in self.out["console"] if "GL Driver" not in c and "GPU stall" not in c], [])


class TestUse(unittest.TestCase):
    def test_only_names_and_counts_are_taken(self):
        self.assertEqual(use.parse(b'{"voice-send": 3, "key-up": 1}'), {"voice-send": 3, "key-up": 1})
        for bad in (b"", b"[]", b"{}", b'{"a b": 1}', b'{"send": 0}', b'{"send": "x"}', b'{"send": true}', b'{"send": 1.5}',
                    b'{"<b>": 1}', b'{"send": 99999999}', json.dumps({"a" * i: 1 for i in range(1, 99)}).encode()):
            self.assertIsNone(use.parse(bad), bad)

    def test_the_days_add_up_and_old_ones_go(self):
        with tempfile.TemporaryDirectory() as d:
            use.add(d, {"send": 2}, day="2027-01-02")
            use.add(d, {"send": 1, "list": 4}, day="2027-01-02")
            self.assertEqual(use.read(d), {"2027-01-02": {"send": 3, "list": 4}})
            for i in range(use.KEEP_DAYS + 5):
                use.add(d, {"send": 1}, day="2028-%03d" % i)
            self.assertEqual(len(use.read(d)), use.KEEP_DAYS)
            self.assertEqual(os.listdir(d), [use.PHONE_USE_FILE])
            (Path(d) / use.PHONE_USE_FILE).write_text("broken")
            self.assertEqual(use.read(d), {})


class TestUseRoute(unittest.TestCase):
    """`POST /phone-use` on a real gateway, with the harness of the layout's route."""
    _harness, _teardown, _post = (getattr(layout.TestTabLayoutRoute, n) for n in ("_harness", "_teardown", "_post"))

    def test_only_the_page_itself_adds_to_the_counts(self):
        async def go():
            h = await self._harness()
            try:
                good = b'{"send": 2}'
                for want, body, kw in ((b"204", good, {}), (b"204", good, {}), (b"400", b'{"<b>": 1}', {}),
                                       (b"403", good, {"origin": b"https://evil.example"}), (b"403", good, {"origin": None}),
                                       (b"415", good, {"ctype": b"text/plain"}), (b"413", b"{}", {"length": use.MAX_PHONE_USE_BODY + 1})):
                    self.assertIn(want, (await self._post(h, body, path=b"/phone-use", **kw)).split(b"\r\n")[0], (body, kw))
                self.assertNotIn(b"204", await self._post(h, good, path=b"/phone-use", cookie=False))
                self.assertEqual(list(use.read(h.tmp).values()), [{"send": 4}])
                self.assertEqual((Path(h.tmp) / use.PHONE_USE_FILE).stat().st_mode & 0o777, 0o600)
            finally:
                await self._teardown(h)
        asyncio.run(go())


class TestLeaf(unittest.TestCase):
    def test_it_is_a_constant_leaf_and_never_builds_markup(self):
        for name in ("cli_webterm_phone.py", "cli_webterm_phone_draw.py"):
            self.assertNotRegex((ROOT / name).read_text(encoding="utf-8"), r"(?m)^(import|from|def|class) ")
        for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "DOMParser"):
            self.assertNotIn(bad, phone.PHONE_HTML)


if __name__ == "__main__":
    unittest.main()
