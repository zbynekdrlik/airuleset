"""#1515 (owner 22.12.2026: "na tie modre texty sa mi neda kliknut"): a link behind words opens from
the web terminal. The real dashboard, gateway, ttyd and a tmux server with the managed block."""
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
import cli_tmux_provisioning as tp_mod  # noqa: E402
import cli_webterm as w  # noqa: E402
import cli_webterm_pwa as pwa  # noqa: E402
from test_webterm_first_view_fit_1164 import _free_port, _stop, _wait_http  # noqa: E402
from test_webterm_keybar_1159 import _find_chromium, _find_node_playwright  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
FEATURE = ["set-option", "-s", "terminal-features[90]", "*:hyperlinks"]

_DRIVER = r"""
const [,, PW, CH, BASE] = process.argv;
(async () => {
  const { chromium } = require(PW);
  const out = { dialogs: [], opened: [] };
  const b = await chromium.launch({ executablePath: CH, headless: true, args: ['--no-sandbox'] });
  const ctx = await b.newContext({ viewport: { width: 1500, height: 900 } });
  await ctx.route('**/example.com/**', (r) => r.fulfill({ body: 'ok' }));
  await ctx.request.post(BASE + '/login', { form: { username: 'u', password: 'p' }, maxRedirects: 0 });
  const p = await ctx.newPage();
  p.on('dialog', (d) => { out.dialogs.push(d.type() + ':' + d.message()); d.accept(); });
  await p.goto(BASE + '/', { waitUntil: 'load' });
  const f = await (await p.waitForSelector('#frames iframe')).contentFrame();
  const at = () => f.evaluate(() => {
    const t = window.term; if (!t) return null;
    for (let i = 0; i < t.rows; i++) {
      const s = (t.buffer.active.getLine(t.buffer.active.viewportY + i) || { translateToString: () => '' }).translateToString(true);
      if (s.includes('modry text')) return { row: i, col: s.indexOf('modry text') + 3, cols: t.cols, rows: t.rows };
    }
    return null;
  });
  let pos = null;
  for (let i = 0; i < 60 && !pos; i++) { pos = await at(); await p.waitForTimeout(250); }
  if (!pos) throw new Error('the words never appeared');
  await p.waitForTimeout(1500);                                   // the fit passes settle
  const box = await (await f.$('.xterm-screen')).boundingBox();
  const x = box.x + box.width * (pos.col + 0.5) / pos.cols, y = box.y + box.height * (pos.row + 0.5) / pos.rows;
  const popup = ctx.waitForEvent('page', { timeout: 6000 }).catch(() => null);
  await p.mouse.move(x - 12, y); await p.waitForTimeout(400);
  await p.mouse.move(x, y); await p.waitForTimeout(400);
  await p.mouse.click(x, y);
  const q = await popup;
  if (q) { await q.waitForURL(/example/, { timeout: 5000 }).catch(() => null); out.opened.push(q.url()); }
  await b.close();
  process.stdout.write(JSON.stringify(out));
})().catch((e) => { console.error('DRIVER-ERR', e && e.stack || e); process.exit(1); });
"""


class ManagedBlock(unittest.TestCase):
    def test_the_block_and_the_live_apply_set_the_feature_at_a_fixed_index(self):
        """A plain append would add one more entry at every deploy."""
        import shlex
        lines = [shlex.split(ln) for ln in tp_mod.render_tmux_history_block().splitlines() if "hyperlinks" in ln]
        self.assertEqual(lines, [FEATURE])
        self.assertEqual(tp_mod.TMUX_HYPERLINK_ARGVS, [FEATURE])


class ClickRealBrowser(unittest.TestCase):
    def test_a_click_on_the_words_opens_the_address_without_a_dialog(self):
        node, ttyd, tmux = (shutil.which(n) for n in ("node", "ttyd", "tmux"))
        pw, chromium = _find_node_playwright(), _find_chromium()
        if not (node and ttyd and tmux and pw and chromium):
            raise unittest.SkipTest("node + playwright + chromium + ttyd + tmux not all available")
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(d), True)
        (d / "say.sh").write_text("printf '\\033]8;;https://example.com/hidden\\033\\\\modry text za slovami"
                                  "\\033]8;;\\033\\\\\\n'; exec cat\n", encoding="utf-8")
        (d / "tmux.conf").write_text(tp_mod.render_tmux_history_block() + "\n", encoding="utf-8")
        inv = [{"id": "s0", "label": "s0", "kind": "owner", "local": False, "host": "10.0.0.1", "user": "s0"}]
        (d / "index.html").write_text(w.render_dashboard_html(inv, ttyd_base="/t"), encoding="utf-8")
        pwa.write_pwa_assets(d, "zbynek")
        (d / "cred").write_text("u:p\n", encoding="utf-8")
        (d / "driver.js").write_text(_DRIVER, encoding="utf-8")
        tp, gp = _free_port(), _free_port()
        sock = "links-%d" % tp
        env = {k: v for k, v in os.environ.items() if not k.startswith("TMUX")}
        env["TMUX_TMPDIR"] = str(d)
        self.addCleanup(subprocess.run, [tmux, "-L", sock, "kill-server"], env=env, capture_output=True)
        quiet = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
        self.addCleanup(_stop, subprocess.Popen(
            [ttyd, "-p", str(tp), "-i", "127.0.0.1", "-b", "/t", "-W", tmux, "-L", sock, "-f", str(d / "tmux.conf"),
             "new-session", "bash %s" % (d / "say.sh")], env=env, **quiet))
        self.addCleanup(_stop, subprocess.Popen(
            [sys.executable, str(REPO / "cli_webterm_gateway.py"), "--bind", "127.0.0.1", "--port", str(gp),
             "--dash-index", str(d / "index.html"), "--cred", str(d / "cred"), "--ttyd-port", str(tp)], **quiet))
        base = "http://127.0.0.1:%d" % gp
        _wait_http("http://127.0.0.1:%d/t/" % tp)
        _wait_http(base + "/login")
        r = subprocess.run([node, str(d / "driver.js"), pw, chromium, base], capture_output=True, text=True,
                           timeout=120, env=dict(os.environ))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), {"dialogs": [], "opened": ["https://example.com/hidden"]})


if __name__ == "__main__":
    unittest.main()
