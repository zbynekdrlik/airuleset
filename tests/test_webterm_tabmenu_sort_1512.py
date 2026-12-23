"""#1512 (owner 22.12.2026: "zoradenie nema ziadnu logiku"): the menu of hidden terminals is sorted
by name, or by last use at the press of a button. #1535 (owner 23.12.2026: "vedla jeho mena aj sipocku
doprava dolava"): arrows beside an open hidden terminal step through all of them in that order.
A real browser against the real gateway."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cli_webterm as w  # noqa: E402
import cli_webterm_pwa as pwa  # noqa: E402
from test_webterm_first_view_fit_1164 import _free_port, _stop, _wait_http  # noqa: E402
from test_webterm_keybar_1159 import _find_chromium, _find_node_playwright  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
NAMES = ["ar", "obs", "node10", "vstack", "node2", "Bazos", "čaj", "restreamer"]
BY_NAME = ["Bazos", "čaj", "node2", "node10", "obs", "restreamer", "vstack"]      # a tab is cut to 8 letters, a row is not

_DRIVER = r"""
const [,, PW, CH, BASE] = process.argv;
(async () => {
  const { chromium } = require(PW);
  const out = { consoleHits: [] };
  const b = await chromium.launch({ executablePath: CH, headless: true, args: ['--no-sandbox'] });
  const ctx = await b.newContext({ viewport: { width: 1600, height: 900 } });
  await ctx.request.post(BASE + '/login', { form: { username: 'u', password: 'p' }, maxRedirects: 0 });
  const open = async () => {
    const p = await ctx.newPage();
    p.on('console', m => { if (['error', 'warning'].includes(m.type()) && !/\[ttyd\] maybe unknown|GL Driver|GPU stall|task queue exceeded allotted deadline/.test(m.text())) out.consoleHits.push(m.text()); });
    p.on('pageerror', e => out.consoleHits.push('pageerror:' + e.message));
    p.on('dialog', d => d.accept());
    await p.goto(BASE + '/', { waitUntil: 'load' });
    await p.waitForFunction(() => document.body.dataset.wtLayout === 'ready', null, { timeout: 30000 });
    return p;
  };
  const menu = (p) => p.locator('#tabmenu .mrow .mopen').allTextContents();
  const pick = async (p, name) => { await p.click('#tabmore'); await p.click('#tabmenu .mopen:text-is("' + name + '")'); };
  let p = await open();
  for (const n of ['restream', 'vstack', 'node10', 'obs', 'čaj', 'node2', 'Bazos'])
    await p.click('#tabs .tab:has(.al:text-is("' + n + '"))', { button: 'right' });
  await p.click('#tabmore');
  out.byName = await menu(p);
  out.visible = await p.locator('#tabmenu .msort button').allInnerTexts();
  await p.click('#tabmore');
  await pick(p, 'obs');
  await pick(p, 'node2');
  await p.click('#tabmore');
  out.stillByName = await menu(p);
  await p.click('#tabmenu .msort button[data-sort="recent"]');
  out.openAfterSwitch = await p.locator('#tabmenu').isVisible();
  out.recent = await menu(p);
  out.pressed = await p.locator('#tabmenu .msort button[aria-pressed="true"]').allInnerTexts();
  await p.close();
  p = await open();
  await p.click('#tabmore');
  out.recentAfterReload = await menu(p);
  await p.click('#tabmenu .msort button[data-sort="name"]');
  out.nameAgain = await menu(p);
  await p.click('#tabmore');
  // #1535: the arrows
  const arrows = (p) => p.locator('#tabprev:visible, #tabnext:visible').count();
  const shown = (p) => p.evaluate(() => {              // the bar's name and the frame really on screen agree
    const f = [...document.querySelectorAll('#frames iframe')].filter((x) => getComputedStyle(x).display !== 'none');
    const name = document.querySelector('#tabmore .al').textContent;
    return f.length === 1 && f[0] === made[current] && CFG.sessions[current].alias === name ? name : 'MISMATCH ' + name; });
  const step = async (p, dir, n) => {
    const names = [], x = new Set();
    for (let i = 0; i < n; i++) {
      await p.click('#tab' + dir);
      names.push(await shown(p)); x.add(Math.round((await p.locator('#tab' + dir).boundingBox()).x));
    }
    return { names, places: x.size };
  };
  out.arrowsOnBarTab = await arrows(p);
  await pick(p, 'obs');
  out.arrowsOnHidden = await arrows(p);
  out.next = await step(p, 'next', 4);
  out.prev = await step(p, 'prev', 5);
  await p.click('#tabmore');
  await p.click('#tabmenu .msort button[data-sort="recent"]');
  out.recentBefore = await menu(p);
  await p.click('#tabmore');
  out.stepRecent = await step(p, 'next', 7);
  await p.click('#tabmore');
  out.recentWhileStepping = await menu(p);
  await p.click('#tabmore');
  out.stoppedAt = (await step(p, 'next', 1)).names[0];
  await pick(p, 'vstack');
  await p.click('#tabmore');
  out.recentAfterStepping = (await menu(p)).slice(0, 2);
  await p.click('#tabmenu .msort button[data-sort="name"]');
  await p.click('#tabmore');
  await p.click('#tabs .tab:not([hidden])');
  out.arrowsBackOnBarTab = await arrows(p);
  await p.setViewportSize({ width: 390, height: 780 });
  await pick(p, 'obs');
  out.phone = await step(p, 'next', 1);
  out.phoneFits = await p.evaluate(() => {
    const r = document.getElementById('tabnext').getBoundingClientRect();
    return r.right <= innerWidth && r.width >= 30 && r.height >= 30; });
  await p.setViewportSize({ width: 1600, height: 900 });
  await p.click('#tabmore');
  for (const n of await menu(p)) await p.click('#tabmenu .mrow:has(.mopen:text-is("' + n + '")) .mpin');
  out.closedWhenEmpty = !(await p.locator('#tabmenu').isVisible());
  out.arrowsWhenEmpty = await arrows(p);
  await p.click('#tabmore');
  out.emptyStaysClosed = !(await p.locator('#tabmenu').isVisible());
  await b.close();
  process.stdout.write(JSON.stringify(out));
})().catch(e => { console.error('DRIVER-ERR', e && e.stack || e); process.exit(1); });
"""


class TestTabMenuSortRealBrowser(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        node, ttyd = shutil.which("node"), shutil.which("ttyd")
        pw, chromium = _find_node_playwright(), _find_chromium()
        if not (node and ttyd and pw and chromium):
            raise unittest.SkipTest("node + playwright + chromium + ttyd not all available")
        d = Path(tempfile.mkdtemp())
        cls.addClassCleanup(shutil.rmtree, str(d), True)
        inv = [{"id": "s%d" % i, "label": n + " (dev1)", "kind": "owner", "local": False, "host": "10.0.0.%d" % (i + 1),
                "user": n} for i, n in enumerate(NAMES)]
        (d / "index.html").write_text(w.render_dashboard_html(inv, ttyd_base="/t"), encoding="utf-8")
        pwa.write_pwa_assets(d, "zbynek")
        (d / "cred").write_text("u:p\n", encoding="utf-8")
        (d / "driver.js").write_text(_DRIVER, encoding="utf-8")
        tp, gp = _free_port(), _free_port()
        quiet = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
        cls.addClassCleanup(_stop, subprocess.Popen(
            [ttyd, "-p", str(tp), "-i", "127.0.0.1", "-b", "/t", "-a", "-W", "bash", "-c", "exec cat"], **quiet))
        cls.addClassCleanup(_stop, subprocess.Popen(
            [sys.executable, str(REPO / "cli_webterm_gateway.py"), "--bind", "127.0.0.1", "--port", str(gp),
             "--dash-index", str(d / "index.html"), "--cred", str(d / "cred"), "--ttyd-port", str(tp)], **quiet))
        base = "http://127.0.0.1:%d" % gp
        _wait_http("http://127.0.0.1:%d/t/" % tp)
        _wait_http(base + "/login")
        r = subprocess.run([node, str(d / "driver.js"), pw, chromium, base], capture_output=True, text=True,
                           timeout=300, env=dict(os.environ))
        if r.returncode != 0:
            raise AssertionError("browser driver failed:\n%s\n%s" % (r.stdout, r.stderr))
        cls.out = json.loads(r.stdout.strip().splitlines()[-1])

    def test_the_menu_is_sorted_by_name(self):
        self.assertEqual(self.out["byName"], BY_NAME)
        self.assertEqual(self.out["stillByName"], BY_NAME)

    def test_a_button_puts_the_last_used_first_and_the_choice_survives_a_reload(self):
        recent = ["node2", "obs", "Bazos", "čaj", "node10", "restreamer", "vstack"]
        self.assertTrue(self.out["openAfterSwitch"])
        self.assertEqual(self.out["recent"], recent)
        self.assertEqual(self.out["pressed"], ["naposledy"])
        self.assertEqual(self.out["recentAfterReload"], recent)
        self.assertEqual(self.out["nameAgain"], BY_NAME)

    def test_arrows_show_only_beside_an_open_hidden_terminal(self):
        self.assertEqual([self.out[k] for k in ("arrowsOnBarTab", "arrowsOnHidden", "arrowsBackOnBarTab", "arrowsWhenEmpty")],
                         [0, 2, 0, 0])

    def test_arrows_step_in_the_menu_order_and_around_the_end(self):
        """The bar cuts a name to 8 letters. An arrow stays in its place, so it can be clicked again and again."""
        self.assertEqual(self.out["next"], {"names": ["restream", "vstack", "Bazos", "čaj"], "places": 1})
        self.assertEqual(self.out["prev"], {"names": ["Bazos", "vstack", "restream", "obs", "node10"], "places": 1})

    def test_stepping_by_last_use_reaches_every_terminal(self):
        order = [n[:8] for n in self.out["recentBefore"]]
        at = order.index("obs")                                # the last one that was opened through the menu
        self.assertEqual(at, 0)
        i = order.index("node10")                              # where the steps back ended
        self.assertEqual(self.out["stepRecent"]["names"], order[i + 1:] + order[:i + 1])
        self.assertEqual(self.out["recentWhileStepping"], self.out["recentBefore"])
        self.assertEqual([n[:8] for n in self.out["recentAfterStepping"]], ["vstack", self.out["stoppedAt"]])

    def test_arrows_work_on_a_phone_sized_page(self):
        self.assertEqual(self.out["phone"]["names"], ["restream"])
        self.assertTrue(self.out["phoneFits"])

    def test_an_empty_menu_stays_closed(self):
        self.assertTrue(self.out["closedWhenEmpty"])
        self.assertTrue(self.out["emptyStaysClosed"])

    def test_console_is_clean(self):
        self.assertEqual(self.out["consoleHits"], [])


if __name__ == "__main__":
    unittest.main()
