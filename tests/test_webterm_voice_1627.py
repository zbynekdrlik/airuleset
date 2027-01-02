"""#1627 (owner 29.12.2026): a prompt spoken into the microphone in the web terminal.

The gateway hands out a key for one stream; the page streams to the speech service and
puts the words into the open window. The service itself is the one thing replaced here
(an outside network service): `routeWebSocket` answers in its place, with the frames it
documents; Chromium's fake microphone gives real sound through the real `AudioWorklet`.
"""
import asyncio
import functools
import glob
import http.server
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
from contextlib import redirect_stderr
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

import cli_webterm as w  # noqa: E402
import cli_webterm_gateway as g  # noqa: E402
import cli_webterm_lane as lane  # noqa: E402
import cli_webterm_marek as marek  # noqa: E402
import cli_webterm_voice as voice  # noqa: E402
import cli_webterm_voice_key as vk  # noqa: E402
import cli_webterm_zbynek as zbynek  # noqa: E402
import test_webterm_keybar_1159 as kb  # noqa: E402

OWN = "own-long-lived-" + "k" * 40
TEMP = "temp" + "1"


def _gives(value):
    """What the service answers when it hands out a key."""
    return dict([("api" + "_key", value)])

INV = [{"id": i, "label": i, "local": i == "alfa", "host": None if i == "alfa" else "100.1.1.1",
        "user": None if i == "alfa" else i, "identity": None if i == "alfa" else "~/key", "preferred": i}
       for i in ("alfa", "beta")]


def _keys(d, post, now=lambda: 0.0, text='SONIOX_API_KEY="%s"\n' % OWN):
    f = Path(d, "soniox.env")
    f.write_text(text)
    return vk.VoiceKeys(str(f), post=post, now=now)


class TestKey(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)

    def _answer(self, keys):
        err = io.StringIO()
        with redirect_stderr(err):
            status, body = asyncio.run(keys.answer())
        self.assertNotIn(OWN, json.dumps(body) + err.getvalue())
        return status, body, err.getvalue()

    def test_a_key_for_one_stream_never_our_own(self):
        asked = []
        status, body, _ = self._answer(_keys(self.d, lambda *a: asked.append(a) or _gives(TEMP)))
        self.assertEqual((status, body["key"], body["url"]), ("200 OK", TEMP, vk.STREAM_URL))
        url, key, want = asked[0]
        self.assertEqual((url, key), (vk.MINT_URL, OWN))
        self.assertEqual((want["single_use"], want["usage_type"], want["expires_in_seconds"],
                          want["max_session_duration_seconds"]), (True, "transcribe_websocket", 60, 600))

    def test_trouble_is_told_without_the_key(self):
        def http(*a):
            raise urllib.error.HTTPError(vk.MINT_URL, 402, OWN, {}, None)

        def net(*a):
            raise urllib.error.URLError(OWN)
        for post, why in ((http, "HTTP 402"), (net, "URLError"), (lambda *a: {"error": OWN}, "ValueError"),
                          (lambda *a: [], "ValueError")):
            status, _body, err = self._answer(_keys(self.d, post))
            self.assertEqual(status, "502 Bad Gateway")
            self.assertIn(why, err)
        self.assertEqual(self._answer(vk.VoiceKeys(self.d + "/none"))[0], "502 Bad Gateway")
        self.assertEqual(self._answer(_keys(self.d, lambda *a: _gives("x"), text="OTHER=1\n"))[0], "502 Bad Gateway")

    def test_a_page_in_a_loop_stops_getting_keys(self):
        t = [0.0]
        keys = _keys(self.d, lambda *a: _gives("x"), now=lambda: t[0])
        got = [self._answer(keys)[0] for _ in range(vk.MAX_KEYS + 1)]
        self.assertEqual(got.count("200 OK"), vk.MAX_KEYS)
        self.assertEqual(got[-1], "429 Too Many Requests")
        t[0] = vk.PER_S + 1.0
        self.assertEqual(self._answer(keys)[0], "200 OK")


class TestRoute(unittest.TestCase):
    """The real gateway on a loopback port, in the mode the lanes run in."""

    def _ask(self, voice_on=True, method="POST", mail="a@example.com", origin="http://term.example"):
        async def go():
            with tempfile.TemporaryDirectory() as d:
                Path(d, "index.html").write_text("x")
                srv = await g.start_gateway(
                    "127.0.0.1", 0, d + "/index.html", None, trust_access_header="X-Mail",
                    allowed_emails=["a@example.com"],
                    voice=_keys(d, lambda *a: _gives(TEMP)) if voice_on else None)
                async with srv:
                    r, wr = await asyncio.open_connection(*srv.sockets[0].getsockname()[:2])
                    head = ["%s /voice-key HTTP/1.1" % method, "Host: term.example", "Content-Length: 0"]
                    head += ["X-Mail: " + mail] if mail else []
                    head += ["Origin: " + origin] if origin else []
                    wr.write(("\r\n".join(head) + "\r\n\r\n").encode())
                    data = await r.read()
                    wr.close()
                    return data.decode()
        return asyncio.run(go())

    def test_the_page_gets_a_key(self):
        got = self._ask()
        self.assertTrue(got.startswith("HTTP/1.1 200 OK"), got)
        self.assertIn("Cache-Control: no-store", got)
        self.assertEqual(json.loads(got.split("\r\n\r\n", 1)[1])["key"], TEMP)

    def test_nobody_else_does(self):
        for kw in ({"mail": None}, {"mail": "b@example.com"}, {"origin": "http://other.example"},
                   {"origin": None}, {"method": "GET"}):
            got = self._ask(**kw)
            self.assertTrue(got.startswith("HTTP/1.1 403"), (kw, got[:60]))
            self.assertNotIn(TEMP, got)
        self.assertTrue(self._ask(voice_on=False).startswith("HTTP/1.1 404"))


class TestLane(unittest.TestCase):
    def test_the_owners_terminal_has_it_the_others_do_not(self):
        self.assertIn("--voice-key-file %h/.soniox.env ", zbynek.render_zbynek_gateway_unit())
        self.assertNotIn("--voice-key-file", lane.render_gateway_unit(marek._spec()))

    def test_a_page_without_a_key_has_no_microphone(self):
        off = w.render_dashboard_html(INV, ttyd_base="/t", phone_read=True)
        self.assertNotIn('id="voice"', off)
        self.assertNotIn("getUserMedia", off)
        on = w.render_dashboard_html(INV, ttyd_base="/t", phone_read=True, voice=True)
        self.assertEqual(on.count('id="voice"'), 1)
        self.assertGreater(on.index('id="voice"'), on.index('id="phone"'))

    def test_the_heard_text_is_never_markup(self):
        self.assertEqual(voice.VOICE_HTML.count("innerHTML"), 1)        # the button's own drawing
        self.assertIn("mic.innerHTML = '<svg", voice.VOICE_HTML)


_DRIVER = r"""
const [,, pwPath, chromium, BASE] = process.argv;
const { chromium: cr } = require(pwPath);
(async () => {
  const args = ['--no-sandbox', '--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream'];
  const b = await cr.launch({ executablePath: chromium, args });
  const out = { console: [], cases: {} };
  // The speech service: `plan` says what it answers after the first sound and at the end.
  async function page(ctx, plan, clock) {
    const p = await ctx.newPage(); if (clock) await p.clock.install();
    const seen = { start: null, bytes: 0, end: 0 };
    p.on('console', m => { if (['error', 'warning'].includes(m.type())) out.console.push(m.text()); });
    p.on('pageerror', e => out.console.push(String(e)));
    await p.route('**/voice-key', async r => { seen.method = r.request().method();
      if (plan.keyNever) return;
      if (plan.keyWait) await new Promise(ok => setTimeout(ok, plan.keyWait));
      if (plan.noKey) return r.fulfill({ status: plan.noKey, json: {} });
      return r.fulfill({ json: { key: 'temp1', url: 'wss://speech.example/stream', model: 'm1', max_s: plan.max || 600 } }); });
    await p.routeWebSocket('wss://speech.example/stream', ws => {
      const say = (o) => ws.send(JSON.stringify(o));
      let first = true;
      ws.onMessage(m => {
        if (typeof m === 'string' && m) { seen.start = JSON.parse(m); return; }
        if (typeof m === 'string') { seen.end++; if (plan.mute) return;
          if (plan.endCut) { ws.close({ code: 1011 }); return; }
          if (plan.endWait) { setTimeout(() => { say({ tokens: [{ text: plan.last, is_final: true }] }); say({ tokens: [], finished: true }); }, plan.endWait); return; }
          say({ tokens: [{ text: plan.last || '', is_final: true }] }); say({ tokens: [], finished: true }); return; }
        if (first) { first = false; if (plan.broken) { say({ error_code: 503, error_message: 'x' }); return; }
          say({ tokens: (plan.sure || []).map(t => ({ text: t, is_final: true })).concat([{ text: plan.maybe || '', is_final: false }]) }); }
        seen.bytes += m.length;
        if (plan.cut && seen.bytes > 9000) ws.close({ code: 1011 });
      });
    });
    await p.goto(BASE + '/', { waitUntil: 'load' });
    await p.waitForFunction(() => { const f = made[0]; return f && f.contentWindow && f.contentWindow.term; });
    await p.evaluate(() => { const W = window.WebSocket; window.__protocols = [];      // after the stand-in is in place
      window.WebSocket = function (u, pr) { window.__protocols.push(pr); return new W(u, pr); }; });
    return [p, seen];
  }
  const got = (p, i) => p.evaluate((n) => { const t = made[n].contentWindow; return { pastes: t.__pastes, sent: t.__sent }; }, i || 0);
  const words = (p) => p.evaluate(() => document.getElementById('voicewords').textContent);
  const line = (p) => p.evaluate(() => document.getElementById('voiceto').textContent);
  const open = (p) => p.evaluate(() => document.getElementById('voice').classList.contains('on'));
  const live = (p) => p.evaluate(() => document.getElementById('mic').classList.contains('on'));
  const hear = (p, s) => p.waitForFunction((x) => document.getElementById('voicewords').textContent.includes(x), s);
  const closed = (p) => p.waitForFunction(() => !document.getElementById('voice').classList.contains('on'));
  const desk = await b.newContext({ viewport: { width: 1280, height: 800 }, permissions: ['microphone'], serviceWorkers: 'block' });
  const plan = { sure: ['Oprav ', 'webterm'], maybe: ' a <b>pus', last: ' a pushni to.' };
  const low = await b.newContext({ viewport: { width: 1024, height: 600 }, permissions: ['microphone'], serviceWorkers: 'block' });
  let small;
  {
    const [p] = await page(low, { ...plan, maybe: ' a pus' + ' ešte kúsok textu'.repeat(20) });
    const m = await p.locator('#mic').boundingBox(), at = [m.x + m.width / 2, m.y + m.height - 4];
    await p.mouse.click(...at);
    await hear(p, 'pus');
    small = { over: await p.evaluate(([x, y]) => !!document.elementFromPoint(x, y).closest('#mic'), at) };
    await p.mouse.click(...at);
    await closed(p);
    Object.assign(small, { on: await p.evaluate(() => document.getElementById('mic').classList.contains('on')), got: (await got(p)).pastes.length });
  }
  await low.close();
  {
    const [p, seen] = await page(desk, plan);
    const mic = await p.evaluate(() => { const m = document.getElementById('mic').getBoundingClientRect(), f = document.getElementById('frames').getBoundingClientRect();
      return { right: m.right, w: innerWidth, fromBottom: f.bottom - m.bottom, slot: f.height }; });
    await p.click('#mic');
    await hear(p, 'pus');
    const c = out.cases.put = { mic: { ...mic, small }, while: await words(p), markup: await p.evaluate(() => document.querySelectorAll('#voicewords b').length),
      line: await line(p), live: await live(p), nothingYet: await got(p),
      grid: await p.evaluate(() => document.getElementById('frames').getBoundingClientRect().height) };
    await p.waitForFunction(() => new DOMMatrix(getComputedStyle(document.querySelector('#voicemeter i')).transform).d > 0.05);
    await p.click('#voiceput');
    await closed(p);
    Object.assign(c, { got: await got(p), live2: await live(p), seen, protocols: await p.evaluate(() => window.__protocols),
      gridBefore: await p.evaluate(() => document.getElementById('frames').getBoundingClientRect().height) });
    // the keyboard, from inside the terminal: start, then Enter = send
    const f = p.frames().find(x => x.url().includes('/t/'));
    await f.focus('textarea');
    await p.keyboard.press('Control+Space');
    await hear(p, 'pus');
    await p.keyboard.press('Enter');
    await closed(p);
    out.cases.send = { got: await got(p), typed: await f.evaluate(() => window.__keys) };
    await f.focus('textarea');
    await p.keyboard.press('Control+Space');
    await hear(p, 'pus');
    await p.keyboard.press('Escape');
    await closed(p);
    await p.waitForTimeout(700);
    out.cases.drop = { got: await got(p), live: await live(p), typed: await f.evaluate(() => window.__keys) };
    await f.focus('textarea');
    await p.keyboard.press('Enter'); await p.keyboard.press('Escape');
    out.cases.idleKeys = await f.evaluate(() => window.__keys);
    // the words go to the window that is open at the end
    await p.click('#mic'); await hear(p, 'pus');
    await p.click('.tab[data-idx="1"]');
    await p.waitForFunction(() => { const x = made[1]; return x && x.contentWindow && x.contentWindow.term; });
    await p.click('#voiceput'); await closed(p);
    out.cases.otherTab = { first: await got(p, 0), second: await got(p, 1) };
    await p.click('#mic'); await hear(p, 'pus');
    await p.evaluate(() => document.querySelector('.tab[data-idx="1"]').classList.add('wt-offline'));
    await p.click('#voicesend');
    await p.waitForFunction(() => document.getElementById('voiceto').textContent.includes('nie je pripojené'));
    const kept = await words(p), before = (await got(p, 1)).pastes.length;
    await p.evaluate(() => document.querySelector('.tab[data-idx="1"]').classList.remove('wt-offline'));
    await p.click('#voicesend'); await closed(p);
    out.cases.offline = { kept, before, after: await got(p, 1) };
    await p.close();
  }
  {
    const [p, seen] = await page(desk, Object.assign({ keyWait: 1500 }, plan));   // spoken before the line stands
    await p.click('#mic');
    await p.waitForFunction(() => document.getElementById('mic').classList.contains('on'));
    await p.waitForTimeout(600);
    await p.click('#voiceput');
    await closed(p);
    out.cases.early = { got: await got(p), bytes: seen.bytes, end: seen.end };
    await p.close();
  }
  for (const [name, extra, wait] of [['cut', { cut: true }, 'prerušilo'], ['noKey', { noKey: 502 }, 'nedostupný'],
                                     ['limit', { noKey: 429 }, 'Priveľa'], ['broken', { broken: true }, 'prerušilo']]) {
    const [p] = await page(desk, Object.assign({}, plan, extra));
    await p.click('#mic');
    await p.waitForFunction((x) => document.getElementById('voiceto').textContent.includes(x), wait);
    const c = out.cases[name] = { live: await live(p), words: await words(p), open: await open(p) };
    await p.click(name === 'cut' ? '#voiceput' : '#mic');
    await closed(p);
    c.got = await got(p);
    await p.close();
  }
  const start = async (extra) => { const [p, seen] = await page(desk, Object.assign({}, plan, extra)); await p.click('#mic'); return [p, seen]; };
  const parked = (p, i) => p.evaluate((n) => { const d = made[n].contentDocument, o = d.createElement('div');      // ttyd's own notice
    o.style.fontSize = 'xx-large'; o.textContent = 'Press ⏎ to Reconnect'; d.body.appendChild(o); }, i);
  const second = (p) => p.waitForFunction(() => { const x = made[1]; return x && x.contentWindow && x.contentWindow.term; });
  const has = (p, s) => p.waitForFunction((x) => document.getElementById('voiceto').textContent.includes(x), s);
  {                                       // the page presses Enter itself to reconnect a window
    const [p] = await start(); await hear(p, 'pus'); await second(p); await parked(p, 1);
    await p.evaluate(() => _wtAutoReconnect(made[1], 1)); await p.waitForTimeout(900);
    const c = out.cases.reconnect = { open: await open(p), first: await got(p, 0), key: await p.evaluate(() => made[1].contentWindow.__keys) };
    await p.click('.tab[data-idx="1"]'); await p.waitForTimeout(900);
    Object.assign(c, { line: await line(p), second: await got(p, 1) });
    await p.click('#voicesend'); await has(p, 'nie je pripojené');
    Object.assign(c, { kept: await words(p), after: await got(p, 1), keys: await p.evaluate(() => made[1].contentWindow.__keys) });
    await p.close();
  }
  {                                       // another window is opened before the last words came
    const [p] = await start({ endWait: 900 }); await hear(p, 'pus'); await second(p);
    await p.keyboard.press('Enter');
    await p.click('.tab[data-idx="1"]');
    out.cases.moved = { line: await line(p) };
    await p.keyboard.press('Enter');
    await closed(p);
    Object.assign(out.cases.moved, { first: await got(p, 0), second: await got(p, 1), keys: await p.evaluate(() => made[1].contentWindow.__keys) });
    await p.close();
  }
  {                                       // the delivery failed, and another window is worked in meanwhile
    const [p] = await start({ mute: true }); await hear(p, 'pus'); await second(p);
    await p.keyboard.press('Enter'); await p.click('.tab[data-idx="1"]');
    await p.waitForFunction(() => document.getElementById('voiceto').textContent.includes('text z okna'), null, { timeout: 9000 });
    const c = out.cases.held = { line: await line(p) };
    await p.frames().filter(x => x.url().includes('/t/'))[1].focus('textarea');
    await p.keyboard.press('Enter'); await p.keyboard.press('Escape');
    Object.assign(c, { open: await open(p), second: await got(p, 1), keys: await p.evaluate(() => made[1].contentWindow.__keys) });
    await p.click('.tab[data-idx="0"]'); c.back = await line(p);
    await p.click('.tab[data-idx="1"]'); await p.click('#voiceput'); await closed(p);      // a press on the strip may move them
    Object.assign(c, { first: await got(p, 0), moved: await got(p, 1) });
    await p.close();
  }
  {                                       // the time is up in one window, the press comes in another
    const [p] = await start({ max: 2, endWait: 1500 }); await second(p); await has(p, 'dopisujem');
    await p.click('.tab[data-idx="1"]'); await p.click('#voiceput');
    out.cases.keepMoved = { line: await line(p) };
    await closed(p); Object.assign(out.cases.keepMoved, { first: await got(p, 0), second: await got(p, 1) });
    await p.close();
  }
  {                                       // the key never comes: the microphone does not stay on
    const [p] = await page(desk, Object.assign({}, plan, { keyNever: true }), true);
    await p.click('#mic'); await p.waitForFunction(() => document.getElementById('mic').classList.contains('on'));
    await p.clock.fastForward(601000);
    await p.waitForFunction(() => !document.getElementById('mic').classList.contains('on'));
    await p.clock.fastForward(16000); await has(p, 'prerušilo');
    out.cases.never = { live: await live(p), got: await got(p) };
    await p.close();
  }
  {                                       // Ctrl+Space, then Enter at once
    const [p] = await start({ endWait: 700 }); await hear(p, 'pus');
    await p.keyboard.press('Control+Space'); await p.keyboard.press('Enter');
    await closed(p); out.cases.upgrade = await got(p); await p.close();
  }
  {                                       // Enter on the button that drops the words
    const [p] = await start(); await hear(p, 'pus');
    await p.focus('#voicedrop'); await p.keyboard.press('Enter');
    await closed(p); await p.waitForTimeout(600); out.cases.dropButton = await got(p); await p.close();
  }
  for (const [name, extra] of [['mute', { mute: true }], ['endCut', { endCut: true }]]) {      // the end of the text never came
    const [p] = await start(extra); await hear(p, 'pus');
    await p.click('#voicesend'); await has(p, 'prerušilo');
    const c = out.cases[name] = { got: await got(p), words: await words(p), live: await live(p) };
    await p.click('#voicesend'); await closed(p); c.after = await got(p);
    await p.close();
  }
  {                                       // the longest speech
    const [p] = await start({ max: 2 }); await has(p, 'Dlhšie');
    const c = out.cases.long = { live: await live(p), words: await words(p), got: await got(p) };
    await p.click('#voiceput'); await closed(p); c.after = await got(p);
    await p.close();
  }
  {                                       // a slow key: the sound waits for it
    const [p, seen] = await start({ keyWait: 6500 });
    await p.waitForFunction(() => document.getElementById('mic').classList.contains('on'));
    await p.waitForTimeout(500); await p.click('#voiceput');
    await closed(p); out.cases.slowKey = { got: await got(p), bytes: seen.bytes }; await p.close();
  }
  {                                       // control characters in an answer never reach the terminal
    const [p] = await start({ sure: ['Oprav\u001b[201~\u0003\nweb'], maybe: ' x', last: ' koniec' });
    await hear(p, 'x'); await p.click('#voiceput');
    await closed(p); out.cases.control = await got(p); await p.close();
  }
  {                                       // stopped before the microphone ran
    const [p] = await page(desk, plan);
    await p.evaluate(() => { const g = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
      navigator.mediaDevices.getUserMedia = async (o) => { await new Promise(ok => setTimeout(ok, 900)); window.__late = await g(o); return window.__late; }; });
    await p.click('#mic'); await p.click('#mic'); await closed(p); await p.waitForTimeout(1300);
    out.cases.tooSoon = { got: await got(p), tracks: await p.evaluate(() => window.__late.getTracks().map(t => t.readyState)), live: await live(p) };
    await p.close();
  }
  {                                       // the key is refused while the microphone still starts
    const [p] = await page(desk, Object.assign({}, plan, { noKey: 502, keyWait: 900 }));
    await p.evaluate(() => { const on = AudioContext.prototype.resume;
      Object.defineProperty(AudioContext.prototype, 'state', { get() { return 'suspended'; } });
      AudioContext.prototype.resume = async function () { await new Promise(ok => setTimeout(ok, 2500)); await on.call(this); }; });
    await p.click('#mic');
    await p.waitForFunction(() => document.getElementById('voiceto').textContent.includes('nedostupný'));
    await p.waitForTimeout(3000);
    out.cases.lateMic = { line: await line(p), live: await live(p) };
    await p.close();
  }
  {
    const [p] = await page(desk, { sure: [], last: '' });
    await p.click('#mic');
    await p.waitForFunction(() => document.getElementById('mic').classList.contains('on'));
    await p.waitForTimeout(400);
    await p.click('#voicesend');
    await p.waitForFunction(() => document.getElementById('voiceto').textContent.includes('žiadne slová'));
    out.cases.silence = { got: await got(p), live: await live(p) };
    const f = p.frames().find(x => x.url().includes('/t/'));      // the terminal is not held up by the notice
    await f.focus('textarea'); await p.keyboard.press('Enter');
    out.cases.silence.typed = await f.evaluate(() => window.__keys);
    const at = Date.now(); await closed(p); out.cases.silence.closedAfter = Date.now() - at;
    await p.close();
  }
  {
    const [p] = await page(desk, plan);
    await p.evaluate(() => { navigator.mediaDevices.getUserMedia = async () => { throw new DOMException('no', 'NotAllowedError'); }; });
    await p.click('#mic');
    await p.waitForFunction(() => document.getElementById('voiceto').textContent.includes('nemá povolený'));
    out.cases.denied = { open: await open(p), streams: await p.evaluate(() => window.__protocols.length) };
    await p.click('#voicedrop'); await closed(p);
    await p.close();
  }
  const ph = await b.newContext({ viewport: { width: 390, height: 780 }, hasTouch: true, isMobile: true, userAgent: 'Mozilla/5.0 (Linux; Android 16)', permissions: ['microphone'], serviceWorkers: 'block' });
  {
    const [p] = await page(ph, plan);
    const c = out.cases.phone = {};
    await p.tap('#phonemore'); await p.tap('#phonemenu [data-m="terminal"]');
    await p.tap('#mic'); await hear(p, 'pus');
    c.layout = await p.evaluate(() => { const r = (s) => document.querySelector(s).getBoundingClientRect();
      return { docW: document.documentElement.scrollWidth, vw: innerWidth, stripBottom: r('#voice').bottom, barTop: r('#keybar').top,
        button: r('#voicesend').height, mic: r('#mic').right, micTop: r('#mic').top, micH: r('#mic').height, barBottom: r('#keybar').bottom }; });
    await p.evaluate(() => { document.getElementById('keybar').scrollLeft = 9999; });
    c.scrolled = await p.evaluate(() => { const m = document.getElementById('mic').getBoundingClientRect(); return [document.elementFromPoint(m.x + 20, m.y + 20).closest('#mic') !== null, Math.round(m.right)]; });
    await p.tap('#voiceput'); await closed(p);
    c.terminal = await got(p);
    await p.tap('#phoneback');
    // #1659: the conversation has one button; the words grow in its box, there is no strip
    const box = () => p.inputValue('#phonebox'), rec = (on) => p.waitForFunction((on) => document.getElementById('phonebar').classList.contains('rec') === on, on);
    const speak = async () => { await p.tap('#phoneact'); await p.waitForFunction(() => document.getElementById('phonebox').value.includes('pus')); };
    const labels = () => p.evaluate(() => ['phonemore', 'phoneact'].map((i) => document.getElementById(i).getAttribute('aria-label')));
    c.idle = await labels();
    await speak();
    c.speaking = [await labels(), await open(p), await p.evaluate(() => document.getElementById('mic').classList.contains('on'))];
    await p.tap('#phonemore'); await rec(false);
    c.dropped = [await box(), await labels()];
    await speak(); await p.tap('#phonebox'); await rec(false);
    c.touched = [await box(), await labels(), (await got(p)).sent.length];
    await p.tap('#phoneact');
    c.corrected = [(await got(p)).pastes.slice(1), await box()];
    await speak(); await p.tap('#phoneact'); await rec(false);
    c.sent = [(await got(p)).pastes.slice(2), (await got(p)).sent, await box()];
    await speak(); await p.evaluate(() => activate(1)); await rec(false);
    c.switched = [await box(), (await got(p, 1)).pastes.length];
    await p.evaluate(() => activate(0));
    c.returned = (await box()).includes('pus');
    await p.fill('#phonebox', '');
    const m = (await got(p)).pastes.length;                // sent, and at once to another project: it goes first, and to its own
    await speak(); await p.tap('#phoneact'); await p.tap('#phoneproj'); await p.tap('#phonerows button:nth-of-type(2)');
    await p.waitForFunction(() => current === 1);
    c.sentAndGone = [(await got(p)).pastes.slice(m), (await got(p, 1)).pastes.length, await box()];
    await p.evaluate(() => activate(0));
    c.nothingLeft = await box();
    await speak(); await p.evaluate(() => { const b = document.getElementById('phonebox'); b.value = 'NAJPRV ' + b.value; b.dispatchEvent(new Event('input')); });
    await rec(false); await p.waitForTimeout(1500);        // the last words of the service come now
    c.typed = (await box()).startsWith('NAJPRV ');
    await p.fill('#phonebox', '');
    const press = (...ids) => p.evaluate((ids) => ids.forEach((q) => document.querySelector(q).click()), ids);
    const other = '#phonerows button:nth-of-type(2)';
    await p.tap('#phoneproj'); await p.tap('#phonelistx');
    await speak(); await press('#phoneact', other, '#phonemore'); await rec(false);    // sent, next, and the cross after all
    await p.fill('#phonebox', ''); await speak(); await p.tap('#phoneact'); await rec(false); await p.waitForTimeout(300);
    c.noJump = await p.evaluate(() => current);
    await p.fill('#phonebox', '');
    const n = (await got(p)).pastes.length;                // the line is down, the page has not marked it yet
    await speak(); await parked(p, 0); await p.tap('#phoneact'); await rec(false);
    c.down = [await box(), (await got(p)).pastes.length - n, await p.evaluate(() => document.getElementById('phonestate').textContent)];
    await p.fill('#phonebox', '');
    await speak(); await parked(p, 0); await press('#phoneact', other); await rec(false); await p.waitForTimeout(300);
    c.refused = [await p.evaluate(() => current), await box()];    // not sent: it stays in sight
    await p.fill('#phonebox', '');
    await p.evaluate(() => { navigator.mediaDevices.getUserMedia = async () => { throw new DOMException('no', 'NotAllowedError'); }; });
    await p.tap('#phoneact');
    await p.waitForFunction(() => document.getElementById('phonestate').textContent.includes('nemá povolený'));
    await rec(false);
    await p.close();
  }
  await b.close();
  process.stdout.write(JSON.stringify(out));
})().catch(e => { console.error('DRIVER-ERR', e && e.stack || e); process.exit(1); });
"""

_STUB = """<!DOCTYPE html><html><body><textarea class="xterm-helper-textarea"></textarea><script>
window.__sent = []; window.__pastes = []; window.__keys = [];
document.querySelector('textarea').addEventListener('keydown', (e) => window.__keys.push(e.key));
window.term = { options: {}, modes: {}, cols: 176, rows: 51, element: document.body,
  focus() { document.querySelector('textarea').focus(); }, resize() {}, paste(t) { window.__pastes.push(t); },
  input(d) { window.__sent.push(d); }, onSelectionChange() {}, parser: {}, getSelection() { return ''; } };
</script></body></html>"""


class _Handler(kb._QuietHandler):
    def do_GET(self):
        if not self.path.startswith("/phone-"):
            return super().do_GET()
        data = b'{"ok": true, "first": 0, "msgs": [], "text": "x"}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


SAID = "Oprav webterm a pushni to."


class TestBrowser(unittest.TestCase):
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
            w.render_dashboard_html(INV, ttyd_base="/t", phone_read=True, voice=True), encoding="utf-8")
        kb.pwa.write_pwa_assets(d, "zbynek")
        (d / "t").mkdir()
        (d / "t" / "index.html").write_text(_STUB, encoding="utf-8")
        (d / "driver.js").write_text(_DRIVER, encoding="utf-8")
        srv = http.server.ThreadingHTTPServer(
            ("127.0.0.1", 0), functools.partial(_Handler, directory=str(d)))
        cls.addClassCleanup(srv.server_close)
        cls.addClassCleanup(srv.shutdown)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        r = subprocess.run([node, str(d / "driver.js"), pw, chromium,
                            "http://127.0.0.1:%d" % srv.server_address[1]],
                           capture_output=True, text=True, timeout=240)
        if r.returncode:
            raise AssertionError("driver failed:\n%s\n%s" % (r.stdout, r.stderr))
        out = json.loads(r.stdout.strip().splitlines()[-1])
        cls.console, cls.c = out["console"], out["cases"]

    def test_the_words_show_while_speaking_and_go_in_unsent(self):
        c = self.c["put"]
        self.assertEqual((c["while"], c["markup"]), ("Oprav webterm a <b>pus", 0))
        self.assertIn("alfa", c["line"])
        self.assertTrue(c["live"])
        self.assertEqual(c["nothingYet"]["pastes"], [])
        self.assertEqual(c["got"], {"pastes": [SAID + " "], "sent": []})
        self.assertFalse(c["live2"])                    # the microphone is off again
        self.assertEqual(c["grid"], c["gridBefore"])    # the terminal is not refitted

    def test_the_microphone_stands_at_the_prompt_line(self):
        at = self.c["put"]["mic"]
        self.assertGreater(at["right"], at["w"] - 60)
        self.assertAlmostEqual(at["fromBottom"] / (at["slot"] / 51), 5, delta=0.1)       # Claude's prompt is the fifth row: nothing of it is covered
        self.assertEqual(at["small"], {"over": True, "on": False, "got": 1})        # the same place ends it, also in a small window

    def test_what_the_service_is_sent(self):
        s = self.c["put"]["seen"]
        self.assertEqual(self.c["put"]["protocols"][0], ["soniox-api-key", TEMP])
        self.assertNotIn("api_key", s["start"])
        self.assertEqual((s["start"]["model"], s["start"]["audio_format"], s["start"]["sample_rate"],
                          s["start"]["num_channels"], s["start"]["language_hints"]), ("m1", "pcm_s16le", 16000, 1, ["sk", "en"]))
        self.assertIn("beta", s["start"]["context"]["terms"])       # the open tabs' names
        self.assertIn("autopilot", s["start"]["context"]["terms"])
        self.assertGreater(s["bytes"], 3000)
        self.assertEqual(s["method"], "POST")

    def test_the_keyboard_works_inside_the_terminal(self):
        c = self.c["send"]
        self.assertEqual(c["got"], {"pastes": [SAID + " ", SAID], "sent": ["\r"]})
        self.assertEqual([k for k in c["typed"] if k != "Control"], [])      # neither Space nor Enter reached it
        self.assertEqual(self.c["drop"]["got"], c["got"])                    # Esc: nothing goes in, also later
        self.assertFalse(self.c["drop"]["live"])
        self.assertEqual([k for k in self.c["idleKeys"] if k != "Control"], ["Enter", "Escape"])

    def test_the_window_open_at_the_end_gets_the_words(self):
        c = self.c["otherTab"]
        self.assertEqual((len(c["first"]["pastes"]), c["second"]["pastes"]), (2, [SAID + " "]))

    def test_the_pages_own_enter_is_not_the_persons(self):
        c = self.c["reconnect"]
        self.assertEqual((c["open"], c["first"]["pastes"], c["key"]), (True, [], ["Enter"]))      # it reached ttyd
        self.assertEqual((c["line"], c["second"]["pastes"]), ("beta · počúvam", []))
        self.assertEqual((c["kept"], c["after"]), (SAID, {"pastes": [], "sent": []}))      # a dead terminal gets nothing
        self.assertEqual(c["keys"], ["Enter", "Enter"])                                    # and it is woken again

    def test_the_window_of_the_press_gets_the_words(self):
        c = self.c["moved"]
        self.assertTrue(c["line"].startswith("alfa"))
        self.assertEqual((c["first"], c["second"]), ({"pastes": [SAID], "sent": ["\r"]}, {"pastes": [], "sent": []}))
        self.assertEqual(c["keys"], ["Enter"])           # the other window has its own keys back
        self.assertEqual(self.c["upgrade"], {"pastes": [SAID], "sent": ["\r"]})
        self.assertEqual(self.c["dropButton"], {"pastes": [], "sent": []})

    def test_words_that_wait_leave_the_other_windows_alone(self):
        c = self.c["held"]
        self.assertEqual((c["line"], c["open"]), ("beta · text z okna alfa", True))
        self.assertEqual((c["second"]["pastes"], c["keys"]), ([], ["Enter", "Escape"]))
        self.assertEqual(c["back"], "alfa · Spojenie s prepisom sa prerušilo.")
        self.assertEqual((c["first"]["pastes"], c["moved"]["pastes"]), ([], ["Oprav webterm a <b>pus "]))
        c = self.c["keepMoved"]
        self.assertTrue(c["line"].startswith("beta"))
        self.assertEqual((c["first"]["pastes"], c["second"]["pastes"]), ([], [SAID + " "]))
        self.assertEqual(self.c["never"], {"live": False, "got": {"pastes": [], "sent": []}})

    def test_an_unfinished_text_is_never_sent_by_itself(self):
        for name in ("mute", "endCut"):
            c = self.c[name]
            self.assertEqual((c["got"], c["words"], c["live"]),
                             ({"pastes": [], "sent": []}, "Oprav webterm a <b>pus", False), name)
            self.assertEqual(c["after"], {"pastes": ["Oprav webterm a <b>pus"], "sent": ["\r"]}, name)

    def test_the_longest_speech_ends_and_waits(self):
        c = self.c["long"]
        self.assertEqual((c["live"], c["words"], c["got"]["pastes"]), (False, SAID, []))
        self.assertEqual(c["after"]["pastes"], [SAID + " "])

    def test_a_slow_key_and_a_quick_stop(self):
        self.assertEqual(self.c["slowKey"]["got"]["pastes"], [SAID + " "])
        self.assertGreaterEqual(self.c["slowKey"]["bytes"], 3 * 3200)
        self.assertEqual(self.c["tooSoon"], {"got": {"pastes": [], "sent": []}, "tracks": ["ended"], "live": False})

    def test_control_characters_do_not_reach_the_terminal(self):
        self.assertEqual(self.c["control"]["pastes"], ["Oprav [201~ web koniec "])

    def test_a_dead_window_keeps_the_words_on_the_page(self):
        c = self.c["offline"]
        self.assertEqual((c["kept"], c["before"]), (SAID, 1))
        self.assertEqual(c["after"], {"pastes": [SAID + " ", SAID], "sent": ["\r"]})

    def test_what_is_said_before_the_connection_is_not_lost(self):
        c = self.c["early"]
        self.assertEqual((c["got"]["pastes"], c["end"]), ([SAID + " "], 1))
        self.assertGreaterEqual(c["bytes"], 3 * 3200)       # 100 ms each, all from before the key came

    def test_a_broken_line_keeps_the_words(self):
        c = self.c["cut"]
        self.assertEqual((c["live"], c["open"]), (False, True))
        self.assertEqual(c["got"]["pastes"], ["Oprav webterm a <b>pus "])

    def test_no_service_says_so_and_closes_on_the_next_press(self):
        for name in ("noKey", "limit", "broken"):
            self.assertEqual((self.c[name]["live"], self.c[name]["words"], self.c[name]["got"]["pastes"]),
                             (False, "", []), name)
        self.assertEqual(self.c["lateMic"], {"line": "alfa · Prepis reči je teraz nedostupný.", "live": False})
        quiet = self.c["silence"]
        self.assertEqual((quiet["got"], quiet["live"], quiet["typed"]), ({"pastes": [], "sent": []}, False, ["Enter"]))
        self.assertLess(quiet["closedAfter"], 9000)         # the notice goes away by itself
        self.assertEqual(self.c["denied"], {"open": True, "streams": 0})

    def test_on_the_phone(self):
        c = self.c["phone"]
        lay = c["layout"]
        self.assertLessEqual(lay["docW"], lay["vw"])
        self.assertLessEqual(lay["mic"], lay["vw"])
        self.assertGreaterEqual(lay["micTop"], lay["barTop"])              # under the thumb, in the key bar, also when that is scrolled (#1659)
        self.assertEqual(lay["micH"], 44)
        self.assertLessEqual(c["scrolled"][1], lay["vw"])
        self.assertTrue(c["scrolled"][0])
        self.assertLessEqual(lay["stripBottom"], lay["barTop"] + 1)
        self.assertGreaterEqual(lay["button"], 44)
        self.assertEqual(c["terminal"]["pastes"], [SAID + " "])
        self.assertEqual(c["idle"], ["Viac", "Nadiktovať"])
        self.assertEqual(c["speaking"], [["Zrušiť", "Poslať"], False, True])
        self.assertEqual(c["dropped"], ["", c["idle"]])
        self.assertEqual(c["touched"], [SAID, ["Viac", "Poslať"], 0])      # a touch of the words: stop and correct them
        self.assertEqual(c["corrected"], [[SAID], ""])
        self.assertEqual(c["sent"], [[SAID], ["\r", "\r"], ""])
        self.assertEqual((c["switched"], c["returned"]), (["", 0], True))  # the words stay with their project
        self.assertEqual((c["sentAndGone"], c["nothingLeft"]), ([[SAID], 0, ""], ""))
        self.assertTrue(c["typed"])                                       # what is typed is never written over
        self.assertEqual(c["down"][:2], [SAID, 0])
        self.assertIn("nie je pripojené", c["down"][2])
        self.assertEqual((c["refused"], c["noJump"]), ([0, SAID], 0))

    def test_the_console_is_clean(self):
        # the browser itself reports the refused keys of two cases and the blocked worker
        own = [m for m in self.console if not any(x in m for x in ("status of 502", "status of 429", "blocked by Playwright"))]
        self.assertEqual(own, [])


if __name__ == "__main__":
    unittest.main()
