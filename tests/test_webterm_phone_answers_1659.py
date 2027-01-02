"""#1659: an answer from the phone reaches the question it was given to, once, or comes back.

What the page knows is always a little old: a read over ssh takes a second, a phone
sleeps, Claude goes on meanwhile. Each case here sends something into that gap. The
project's state is set by the driver, the time is the browser's own clock, moved by hand.
"""
import functools
import glob
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import cli_webterm as w  # noqa: E402
import test_webterm_keybar_1159 as kb  # noqa: E402
import test_webterm_phone_1287 as base  # noqa: E402
import test_webterm_phone_page_1659 as page  # noqa: E402

IDLE, BUSY = page._screen("● x"), page._screen("✻ Cooking… (9s · ↓ 1k)", busy=True)
DRAFT = page._screen("● x", prompt="❯\u00a0rozpísané na PC")
ASK = "**Otázka — projekt x:** text\n\n• **Áno (odporúčam)** — a\n• **Nie** — b\n\n❓ ASKED: %s?"
DIALOG = "  %s\n  ❯ 1. Yes\n    2. No\n\n  Esc to cancel"
TYPE = "  Otázka\n    1. Jedna\n  ❯ 2. Type something.\n\n  Enter to select"

# The lists over a question: {name: [text, [what is sent + what it says]]}
LISTS = {
    "nested": ["1. Áno (odporúčam)\n   – trvá to hodinu\n   - a stojí 2 €\n2. Nie\n\n❓ ASKED: ktoré?", ["1Áno", "2Nie"]],
    "steps over it": ["1. vyčisti chladič\n2. zapoj kábel\n\n• Áno (odporúčam)\n• Nie\n   1. lebo\n\n❓ ASKED: urobíš to?", ["1Áno", "2Nie"]],
    "digit in a text": ["• hneď (odporúčam)\n• zajtra\n• 2–3 hodiny počkať\n\n❓ ASKED: kedy?", ["1hneď", "2zajtra", "32–3 hodiny počkať"]],
    "letters": ["• **A — zmazať** všetko (odporúčam)\n• **B — nechať**\n\n❓ ASKED: čo?", ["Azmazať všetko", "Bnechať"]],
    "facts": ["- databáza má 3 GB\n- nikto ju nečíta\n\n❓ ASKED: môžem zmazať starú databázu?", []],
    "steps": ["1. otvor nastavenia\n2. klikni na Uložiť\n\n❓ NEEDS YOU: dáš mi vedieť?", []],
    "one": ["• Áno (odporúčam)\n\n❓ ASKED: ideme?", []],
}

_DRIVER = r"""
const [,, pwPath, chromium, BASE, DATA] = process.argv;
const { chromium: cr } = require(pwPath);
const { IDLE, BUSY, DRAFT, ASK, DIALOG, TYPE, LISTS } = JSON.parse(DATA);
(async () => {
  const b = await cr.launch({ executablePath: chromium, args: ['--no-sandbox'] });
  const out = { console: [] };
  const ctx = await b.newContext({ viewport: { width: 390, height: 780 }, hasTouch: true, isMobile: true, userAgent: 'Mozilla/5.0 (Linux; Android 16)', serviceWorkers: 'block' });
  let state = {};
  const ask = (q) => ASK.replace('%s', q);
  let held = 0;
  const open = async () => {
    const p = await ctx.newPage();
    p.on('console', m => { if (['error', 'warning'].includes(m.type()) && !/blocked by Playwright/.test(m.text())) out.console.push(m.text()); });
    p.on('pageerror', e => out.console.push(String(e)));
    await p.clock.install({ time: new Date('2027-01-02T10:00:00Z') });
    await p.addInitScript(() => { const f = window.fetch; window.asks = 0; window.fetch = (...a) => { asks++; return f(...a).finally(() => { asks--; }); }; });
    await p.route(/\/phone-(read|history)/, async (route) => {
      const u = new URL(route.request().url()), s = state[u.searchParams.get('id')] || {}, talk = u.pathname === '/phone-history';
      const body = talk ? (s.noTalk ? { ok: false } : (() => { const all = s.talk || [], of = s.of || 'one';
        const from = u.searchParams.get('of') === of ? +u.searchParams.get('since') : 0; return { ok: true, of: of, from: from, msgs: all.slice(from) }; })())
        : (s.screen ? { ok: true, text: s.screen } : { ok: false });
      const wait = talk ? s.slowTalk : s.slowScreen;
      if (wait) { held++; await wait; held--; }
      await route.fulfill({ contentType: 'application/json', body: JSON.stringify(body) }).catch(() => {});
    });
    await p.goto(BASE + '/', { waitUntil: 'load' });
    await p.waitForFunction(() => CFG.sessions.every((s, i) => made[i] && made[i].contentWindow && made[i].contentWindow.term));
    return p;
  };
  const real = (ms) => new Promise((r) => setTimeout(r, ms));
  // each tick waits for its answers, however busy the machine is; those a test holds back are not waited for
  const pass = async (p, ms) => { for (let t = 0; t < ms; t += 1500) { await p.clock.runFor(1500);
    for (let k = 0; k < 200; k++) { await real(25); if (await p.evaluate(() => asks) <= held) break; } } };
  const look = (p) => p.evaluate(() => ({ buttons: [...document.querySelectorAll('#phoneans button')].map((e) => e.innerText.replace(/\s+/g, ' ')),
    said: [...document.querySelectorAll('#phonesaid .m')].map((e) => e.lastChild.textContent), talk: [...document.querySelectorAll('#phonehist .m')].map((e) => e.textContent),
    box: document.getElementById('phonebox').value, state: document.getElementById('phonestate').textContent }));
  const got = (p, i) => p.evaluate((i) => { const t = made[i].contentWindow; return [t.__pastes, t.__sent]; }, i);
  const go = (p, i) => p.evaluate((i) => activate(i), i);
  const gate = () => { let free; const g = new Promise((r) => { free = r; }); g.free = free; return g; };
  const A = (t) => ({ r: 'a', t: t }), U = (t) => ({ r: 'u', t: t });

  {                                       // answered while Claude works; Claude writes on, then takes it
    state = { alfa: { screen: BUSY, talk: [A(ask('prvá'))] } };
    const p = await open(); await pass(p, 6000);
    const c = out.queued = { before: (await look(p)).buttons };
    await p.tap('#phoneans button'); c.pressed = await look(p);
    state.alfa.talk.push(A('ešte niečo')); await pass(p, 30000); c.later = await look(p);
    state.alfa.talk.push(U('1')); await pass(p, 7500); c.taken = await look(p);
    state.alfa.talk.push(A(ask('prvá'))); await pass(p, 7500); c.askedAgain = (await look(p)).buttons;
    c.got = await got(p, 0);
    await p.close();
  }
  {                                       // back in a project whose dialog and question are others now
    state = { alfa: { screen: IDLE, talk: [A(ask('prvá'))] }, beta: { screen: DIALOG.replace('%s', 'Prvý?'), talk: [] } };
    const p = await open(); await pass(p, 6000);
    await go(p, 1); await pass(p, 3000); const c = out.back = { first: (await look(p)).buttons };
    await go(p, 0); await pass(p, 3000);
    state.beta = { screen: DIALOG.replace('%s', 'Zmazať všetko?').replace('Yes', 'Delete all'), slowScreen: gate() };
    await go(p, 1); await pass(p, 3000); c.unread = (await look(p)).buttons;
    await p.fill('#phonebox', 'text'); await p.tap('#phoneact'); c.early = [await look(p), await got(p, 1)];
    state.beta.slowScreen.free(); await real(50); await pass(p, 1500); c.read = (await look(p)).buttons;
    state.alfa = { screen: IDLE, talk: [A(ask('prvá')), U('1'), A(ask('druhá'))], slowTalk: gate() };
    await go(p, 0); await pass(p, 3000); c.unreadTalk = (await look(p)).buttons;
    state.alfa.slowTalk.free(); await real(50); await pass(p, 1500); c.readTalk = (await look(p)).buttons;
    const hide = (on) => p.evaluate((on) => { Object.defineProperty(document, 'hidden', { configurable: true, get: () => on }); document.dispatchEvent(new Event('visibilitychange')); }, on);
    await hide(true); state.alfa.slowScreen = gate(); await hide(false); await real(50); c.woken = (await look(p)).buttons;
    state.alfa.slowScreen.free(); await real(50); await pass(p, 1500); c.awake = (await look(p)).buttons;
    const stop = () => p.evaluate(() => document.getElementById('phonemore').dataset.is);
    state.alfa.screen = BUSY; await pass(p, 1500); c.stop = [await stop()];       // Esc would close the dialog of another one
    await go(p, 1); await pass(p, 1500); state.alfa.slowScreen = gate(); await go(p, 0); c.stop.push(await stop());
    state.alfa.slowScreen.free();
    await p.close();
  }
  {                                       // the same dialog twice, and one that wants a text
    state = { alfa: { screen: DIALOG.replace('%s', 'Smiem?'), talk: [] } };
    const p = await open(); await pass(p, 3000);
    await p.tap('#phoneans button'); const c = out.twice = { pressed: (await look(p)).buttons };
    await pass(p, 6000); c.next = (await look(p)).buttons;
    state.alfa.screen = TYPE; await pass(p, 1500);
    await p.fill('#phonebox', 'vlastná odpoveď'); await p.tap('#phoneact'); c.got = await got(p, 0);
    state.alfa.screen = IDLE; await pass(p, 30000); c.after = await look(p);
    await p.close();
  }
  {                                       // a slow read of the conversation
    const slow = gate();
    state = { alfa: { screen: IDLE, talk: [1, 2, 3].map((i) => A('správa ' + i)), slowTalk: slow } };
    const p = await open(); await pass(p, 9000);
    state.alfa.slowTalk = null; state.alfa.talk.push(A('správa 4'), A('správa 5'));
    slow.free(); await real(50); await pass(p, 15000);
    state.alfa.talk.push(A('správa 6')); await pass(p, 7500);
    out.slow = (await look(p)).talk;
    await p.close();
  }
  {                                       // the line is half dead: what was sent arrives nowhere
    state = { alfa: { screen: IDLE, talk: [A('hotovo')] } };
    const p = await open(); await pass(p, 6000); const c = out.lost = {};
    await p.fill('#phonebox', 'ahoj'); await p.tap('#phoneact'); c.sent = await look(p);
    await p.fill('#phonebox', 'ďalšie'); await pass(p, 24000); c.lost = await look(p);
    state.alfa.screen = DIALOG.replace('%s', 'Ktorý model?'); await pass(p, 3000); c.overDialog = (await look(p)).said; state.alfa.screen = IDLE; await pass(p, 1500);
    await p.tap('#phonesaid .m'); c.back = await look(p);
    await p.fill('#phonebox', '/clear'); await p.tap('#phoneact'); await pass(p, 24000); c.command = await look(p);
    state.alfa.talk.push(A(ask('ktorú'))); await pass(p, 7500);
    await p.tap('#phoneans button'); c.hidden = (await look(p)).buttons; await pass(p, 24000); c.option = await look(p);
    state.alfa.talk.push(U('1')); await pass(p, 7500); c.late = await look(p);   // it was only slow
    await p.fill('#phonebox', 'ls'); state.alfa.screen = '$ x'; await pass(p, 1500); await p.tap('#phoneact'); await pass(p, 24000); c.shell = (await look(p)).said;
    await p.close();
  }
  {                                       // it waits behind Claude's work: short turns, a phone that slept, own words
    state = { alfa: { screen: BUSY, talk: [A(ask('čo'))] } };
    const p = await open(); await pass(p, 6000); const c = out.waits = {};
    await p.fill('#phonebox', 'nie, počkaj'); await p.tap('#phoneact'); c.own = await look(p); await pass(p, 15000);
    state.alfa.screen = DIALOG.replace('%s', 'Smiem?'); await pass(p, 15000); c.dialog = (await look(p)).said; state.alfa.screen = BUSY; await pass(p, 1500); c.worksOn = await look(p);
    state.alfa.screen = IDLE; await pass(p, 3000); c.rests = await look(p);
    state.alfa.talk.push(U('nie, počkaj')); await pass(p, 7500); c.taken = await look(p);
    await p.fill('#phonebox', 'druhá'); await p.tap('#phoneact'); state.alfa.screen = BUSY; state.alfa.slowScreen = gate();
    await p.clock.runFor(30000); await p.evaluate(() => document.dispatchEvent(new Event('visibilitychange'))); await pass(p, 3000); c.woken = await look(p);
    state.alfa.slowScreen.free(); await real(50); await pass(p, 30000); c.works = await look(p);
    state.alfa.screen = null; await go(p, 1); await go(p, 0); await pass(p, 1500);
    await p.fill('#phonebox', 'text'); await p.tap('#phoneact'); c.unreadable = (await look(p)).state;
    await p.close();
  }
  {                                       // another conversation, one that cannot be read, an unsent text on the PC, a reload
    state = { alfa: { screen: IDLE, talk: [A(ask('stará')), A('koniec')] } };
    const p = await open(); await pass(p, 6000); const c = out.other = {};
    state.alfa.of = 'two'; state.alfa.talk = [A('nový rozhovor')]; await pass(p, 7500); c.cleared = await look(p);
    state.alfa.noTalk = true; await pass(p, 7500); c.failed = (await look(p)).state;
    state.alfa = { screen: DRAFT, of: 'two', talk: [A('nový rozhovor'), A(ask('nová'))] }; await pass(p, 7500);
    await p.tap('#phoneans button'); c.draft = [(await look(p)).state, await got(p, 0)];
    await p.fill('#phonebox', 'rozpísané\nv telefóne'); await p.reload({ waitUntil: 'load' }); await real(100); c.kept = (await look(p)).box;
    c.lists = await p.evaluate((L) => Object.fromEntries(Object.entries(L).map(([k, [t]]) => [k, ((phoneAsk([{ r: 'a', t: t }]) || {}).list || []).map((o) => o.n + o.t)])), LISTS);
    c.links = await p.evaluate(() => { const d = document.createElement('div'); phoneText('(https://a.sk/x). https://a.sk/y_(z) https://a.sk/' + '.'.repeat(50000), d);
      return [...d.querySelectorAll('a')].map((a) => a.textContent.slice(0, 30)); });
    await p.close();
  }
  {                                       // four long options, ten lines in the box, the keyboard up
    state = { alfa: { screen: IDLE, talk: [A(['dlhá '.repeat(20) + '(odporúčam)', 'dlhá '.repeat(20), 'tri', 'štyri'].map((t) => '• ' + t).join('\n') + '\n\n❓ ASKED: ktorú?')] } };
    const p = await open(); await pass(p, 6000);
    await p.fill('#phonebox', 'riadok\n'.repeat(10)); out.small = [];
    for (const [width, height] of [[390, 444], [360, 370], [320, 315]]) {
      await p.setViewportSize({ width, height }); await real(80);
      out.small.push(await p.evaluate(() => { const r = document.getElementById('phoneact').getBoundingClientRect(); return [r.bottom <= innerHeight, r.right <= innerWidth, r.height]; }));
    }
    await p.close();
  }
  await b.close();
  process.stdout.write(JSON.stringify(out));
})().catch(e => { console.error('DRIVER-ERR', e && e.stack || e); process.exit(1); });
"""


class TestAnswers(unittest.TestCase):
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
            w.render_dashboard_html(page.INV[:2], ttyd_base="/t", phone_read=True), encoding="utf-8")
        kb.pwa.write_pwa_assets(d, "zbynek")
        (d / "t").mkdir()
        (d / "t" / "index.html").write_text(base._STUB, encoding="utf-8")
        (d / "driver.js").write_text(_DRIVER, encoding="utf-8")
        srv = http.server.ThreadingHTTPServer(
            ("127.0.0.1", 0), functools.partial(kb._QuietHandler, directory=str(d)))
        cls.addClassCleanup(srv.server_close)
        cls.addClassCleanup(srv.shutdown)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        data = {"IDLE": IDLE, "BUSY": BUSY, "DRAFT": DRAFT, "ASK": ASK, "DIALOG": DIALOG, "TYPE": TYPE, "LISTS": LISTS}
        r = subprocess.run([node, str(d / "driver.js"), pw, chromium,
                            "http://127.0.0.1:%d" % srv.server_address[1], json.dumps(data)],
                           capture_output=True, text=True, timeout=170)
        if r.returncode:
            raise AssertionError("driver failed:\n%s\n%s" % (r.stdout[-2000:], r.stderr))
        cls.out = json.loads(r.stdout.strip().splitlines()[-1])

    YES_NO = ["1 Áno odporúčam", "2 Nie"]

    def test_an_answer_given_while_claude_works_stays_given(self):
        c = self.out["queued"]
        self.assertEqual(c["before"], self.YES_NO)
        self.assertEqual((c["pressed"]["buttons"], c["pressed"]["said"]), ([], ["1"]))
        self.assertEqual((c["later"]["buttons"], c["later"]["said"]), ([], ["1"]))     # half a minute on, Claude wrote more
        self.assertEqual((c["taken"]["buttons"], c["taken"]["said"]), ([], []))
        self.assertEqual(c["askedAgain"], self.YES_NO)
        self.assertEqual(c["got"], [["1"], ["\r"]])

    def test_nothing_read_before_the_page_was_opened_can_be_answered(self):
        c = self.out["back"]
        self.assertEqual(c["first"], ["1 Yes", "2 No"])
        self.assertEqual(c["unread"], [])
        self.assertEqual(c["early"][1], [[], []])
        self.assertEqual(c["early"][0]["box"], "text")
        self.assertIn("načítava", c["early"][0]["state"])
        self.assertEqual(c["read"], ["1 Delete all", "2 No"])
        self.assertEqual((c["unreadTalk"], c["readTalk"]), ([], self.YES_NO))
        self.assertEqual((c["woken"], c["awake"]), ([], self.YES_NO))
        self.assertEqual(c["stop"], ["stop", "more"])

    def test_the_same_dialog_again_can_be_answered_again(self):
        c = self.out["twice"]
        self.assertEqual((c["pressed"], c["next"]), ([], ["1 Yes", "2 No"]))

    def test_a_dialog_that_wants_a_text_takes_it(self):
        c = self.out["twice"]
        self.assertEqual(c["got"], [["vlastná odpoveď"], ["1", "\r"]])
        self.assertEqual((c["after"]["box"], c["after"]["said"]), ("", []))            # and it is not taken for a lost message

    def test_every_message_stands_once(self):
        self.assertEqual(self.out["slow"], ["● správa %d" % i for i in range(1, 7)])

    def test_a_message_that_did_not_arrive_comes_back(self):
        c = self.out["lost"]
        self.assertEqual((c["sent"]["said"], c["sent"]["box"]), (["ahoj"], ""))
        self.assertEqual((len(c["lost"]["said"]), c["lost"]["box"]), (1, "ďalšie"))    # what is being written stays
        self.assertIn("Neprišla", c["lost"]["said"][0])
        self.assertEqual(c["overDialog"], c["lost"]["said"])
        self.assertEqual((c["back"]["said"], c["back"]["box"]), ([], "ahoj\nďalšie"))
        self.assertEqual((c["command"]["said"], c["command"]["box"]), ([], ""))        # a command leaves no message
        self.assertEqual((c["hidden"], c["option"]["buttons"], len(c["option"]["said"])), ([], self.YES_NO, 1))
        self.assertEqual((c["late"]["buttons"], c["late"]["said"]), ([], []))
        self.assertEqual(c["shell"], [])

    def test_a_message_that_waits_for_claude_is_not_lost(self):
        c = self.out["waits"]
        self.assertEqual(c["dialog"], ["nie, počkaj"])                                 # a dialog stands over the prompt
        for name in ("own", "worksOn", "rests"):
            self.assertEqual((c[name]["buttons"], c[name]["said"]), ([], ["nie, počkaj"]), name)
        self.assertEqual((c["taken"]["said"], c["taken"]["buttons"]), ([], []))
        for name in ("woken", "works"):
            self.assertEqual(c[name]["said"], ["druhá"], name)
        self.assertIn("nedá načítať", c["unreadable"])

    def test_another_conversation_replaces_the_old_one(self):
        c = self.out["other"]["cleared"]
        self.assertEqual((c["talk"], c["buttons"]), (["● nový rozhovor"], []))
        self.assertIn("nedá načítať", self.out["other"]["failed"])

    def test_an_answer_is_not_glued_to_what_stands_in_the_prompt(self):
        state, got = self.out["other"]["draft"]
        self.assertIn("rozpísaný", state)
        self.assertEqual(got, [[], []])

    def test_an_unsent_text_survives_a_reload(self):
        self.assertEqual(self.out["other"]["kept"], "rozpísané\nv telefóne")

    def test_only_a_choice_gets_buttons_and_each_sends_its_own_sign(self):
        self.assertEqual(self.out["other"]["lists"], {k: want for k, (_, want) in LISTS.items()})

    def test_addresses_end_where_they_end(self):
        self.assertEqual(self.out["other"]["links"], ["https://a.sk/x", "https://a.sk/y_(z)", "https://a.sk/"])

    def test_the_button_stays_on_a_small_screen(self):
        self.assertEqual(self.out["small"], [[True, True, 48]] * 3)

    def test_console_is_clean(self):
        self.assertEqual([c for c in self.out["console"] if "GL Driver" not in c and "GPU stall" not in c], [])


if __name__ == "__main__":
    unittest.main()
