"""#1287: the webterm phone text view (owner 3.11.2026, approach 1, mockup v1).

The tmux window stays 176x50 and the PC view stays as it is, so the read must
never touch a session, and every send goes through the tab's own xterm.
"""
import asyncio
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import cli_webterm as w  # noqa: E402
import cli_webterm_capture as cap  # noqa: E402
import cli_webterm_gateway as g  # noqa: E402
import cli_webterm_phone_draw as phone  # noqa: E402
import test_webterm_keybar_1159 as kb  # noqa: E402

INVENTORY = [
    {"id": "alfa", "label": "alfa", "local": True, "host": None, "user": None,
     "identity": None, "preferred": "zbynek"},
    {"id": "beta", "label": "beta", "local": False, "host": "100.1.1.1", "user": "beta",
     "identity": "~/key", "preferred": "beta"},
]


class TestForcedCommandRead(unittest.TestCase):
    """Drives the real attach body in sh, with a tmux stub that logs its argv."""

    def _run(self, verb, sessions="zbynek"):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(d), True)
        log = d / "tmux.log"
        stub = d / "tmux"
        stub.write_text('#!/bin/sh\necho "$*" >> %s\ncase "$1" in\n'
                        '  has-session) [ -n "%s" ]; exit $? ;;\n'
                        '  capture-pane) echo pane-text ;;\n'
                        "esac\nexit 0\n" % (log, sessions))
        stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
        env = dict(os.environ, PATH="%s:%s" % (d, os.environ["PATH"]), HOME=str(d))
        env.pop("SSH_ORIGINAL_COMMAND", None)
        if verb is not None:
            env["SSH_ORIGINAL_COMMAND"] = verb
        cmd = w._remote_command("zbynek")
        r = subprocess.run(["sh", "-c", cmd], env=env, capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, timeout=20)
        return r, log.read_text() if log.exists() else ""

    def test_the_verb_prints_the_pane_with_history(self):
        r, log = self._run(cap.WEBTERM_CAPTURE_VERB)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "pane-text")
        self.assertIn("capture-pane -p -e -J -S -%d -t =zbynek:" % cap.WEBTERM_CAPTURE_LINES, log)

    def test_the_read_touches_nothing_in_the_session(self):
        _, log = self._run(cap.WEBTERM_CAPTURE_VERB)
        for word in ("attach-session", "new-session", "set-option", "resize-window"):
            self.assertNotIn(word, log)

    def test_a_missing_session_is_a_failure_and_never_a_new_session(self):
        r, log = self._run(cap.WEBTERM_CAPTURE_VERB, sessions="")
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("new-session", log)

    def test_any_other_command_still_attaches(self):
        for verb in (None, "wt-capture; id", "cat /etc/passwd", "WT-CAPTURE"):
            _, log = self._run(verb)
            self.assertIn("attach-session", log, verb)
            self.assertNotIn("capture-pane", log, verb)


def _line(**kw):                        # as Claude Code writes it: no spaces
    return (json.dumps(kw, separators=(",", ":"), ensure_ascii=False) + "\n").encode()


USER = _line(type="user", message={"role": "user", "content": "ahoj"})
CLAUDE = _line(type="assistant", message={"role": "assistant", "content": [{"type": "text", "text": "čau"}]})


QUEUED = _line(attachment={"type": "queued_command", "prompt": "1", "commandMode": "prompt", "origin": {"kind": "human"}},
               type="attachment")


class TestHistoryRead(unittest.TestCase):
    """The history verb, through the real attach body, on a fake transcript."""

    def _hist(self, verb, data=b"", cwd="/home/x/devel/proj"):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(d), True)
        proj = d / ".claude/projects" / "".join(ch if ch.isalnum() else "-" for ch in cwd)
        proj.mkdir(parents=True)
        (proj / "old.jsonl").write_bytes(b"old\n")
        os.utime(proj / "old.jsonl", (1, 1))
        (proj / "new.jsonl").write_bytes(data)
        stub = d / "tmux"
        stub.write_text('#!/bin/sh\necho "$*" >> %s/tmux.log\n'
                        'case "$1" in display) echo %s;; esac\nexit 0\n' % (d, cwd))
        stub.chmod(0o755)
        env = dict(os.environ, PATH="%s:%s" % (d, os.environ["PATH"]), HOME=str(d),
                   SSH_ORIGINAL_COMMAND=verb)
        r = subprocess.run(["sh", "-c", w._remote_command("zbynek")], env=env,
                           capture_output=True, stdin=subprocess.DEVNULL, timeout=20)
        log = (d / "tmux.log").read_text() if (d / "tmux.log").exists() else ""
        return r, log

    def test_first_read_is_the_newest_transcript(self):
        r, log = self._hist("wt-history 0", USER + CLAUDE)
        self.assertEqual(r.stdout, b"new.jsonl %d 0\n" % len(USER + CLAUDE) + USER + CLAUDE)
        self.assertNotIn("attach-session", log)

    def test_an_offset_reads_only_new_bytes(self):
        r, _ = self._hist("wt-history %d" % len(USER), USER + CLAUDE)
        self.assertEqual(r.stdout, b"new.jsonl %d %d\n" % (len(USER + CLAUDE), len(USER)) + CLAUDE)

    def test_a_long_tail_is_capped(self):
        # #1659: 30 MB are gone through, and only the lines that can be a message are sent
        tool = _line(type="user", message={"role": "user", "content": [
            {"tool_use_id": "t", "type": "tool_result", "content": [{"type": "text", "text": "x" * 100000}]}]})
        data = USER + tool * (cap.WEBTERM_HISTORY_FIRST_BYTES // len(tool) + 1) + CLAUDE
        start = len(data) - cap.WEBTERM_HISTORY_FIRST_BYTES
        r, _ = self._hist("wt-history 0", data)
        self.assertEqual(r.stdout, b"new.jsonl %d %d\n" % (len(data), start) + CLAUDE)

    def test_only_what_can_be_a_message_is_sent(self):
        talk = _line(type="assistant", message={"role": "assistant", "content": [
            {"type": "text", "text": 'about "tool_use_id":, `tool_use_id`: and {"type":"instructions"} and\n{"type":"api-request"}'}]})
        rest = (_line(type="api-request-blob", body={"role": "user", "content": "x"}, text={"type": "text"})
                + _line(attachment={"type": "instructions", "blocks": [{"type": "text"}]}, type="attachment")
                + _line(attachment={"type": "queued_command", "commandMode": "task-notification"}, type="attachment") + _line(type="assistant", message={
                    "role": "assistant", "content": [{"type": "tool_use", "id": "t", "input": {}}]}))
        r, _ = self._hist("wt-history 0", rest + USER + rest + talk + rest + QUEUED)
        self.assertEqual(r.stdout.partition(b"\n")[2], USER + talk + QUEUED)

    def test_an_unfinished_line_is_left_for_the_read_that_finds_it_whole(self):
        # never cut: its rest would be no message. Its writer may also have died: what is whole is served
        r, _ = self._hist("wt-history 0", USER + CLAUDE[:20])
        self.assertEqual(r.stdout, b"new.jsonl %d 0\n" % len(USER) + USER)
        r, _ = self._hist("wt-history %d" % len(USER), USER + CLAUDE)
        self.assertEqual(r.stdout.partition(b"\n")[2], CLAUDE)
        r, _ = self._hist("wt-history 0", CLAUDE[:20])
        self.assertEqual(r.stdout, b"new.jsonl 0 0\n")

    def test_a_bad_offset_is_refused_and_attaches_nothing(self):
        for verb in ("wt-history ", "wt-history 1;id", "wt-history -1", "wt-history 1 2"):
            r, log = self._hist(verb, b"abc\n")
            self.assertEqual(r.returncode, 2, verb)
            self.assertEqual(r.stdout, b"", verb)
            self.assertNotIn("attach-session", log, verb)


class TestHistoryParse(unittest.TestCase):
    def _line(self, **kw):
        return (json.dumps(kw) + "\n").encode()

    def test_keeps_what_was_typed_and_written(self):
        h = cap.History()
        data = (self._line(type="user", origin={"kind": "human"}, message={"content": "ahoj"})
                + self._line(type="assistant", message={"content": [
                    {"type": "thinking", "thinking": "x"}, {"type": "text", "text": "čau"}]})
                + self._line(type="assistant", message={"content": [{"type": "tool_use"}]})
                + self._line(type="user", message={"content": [{"type": "tool_result"}]})
                + self._line(type="user", origin={"kind": "channel"}, message={"content": "peer"})
                + self._line(type="user", isMeta=True, message={"content": "meta"})
                + self._line(type="user", isCompactSummary=True, message={"content": "This session is being continued"})
                + self._line(type="user", message={"content": "<command-name>x"})
                + self._line(type="assistant", isSidechain=True,
                             message={"content": [{"type": "text", "text": "sub"}]}))
        self.assertTrue(h.feed(b"a.jsonl %d 0\n" % len(data) + data))
        self.assertEqual(h.msgs, [{"r": "u", "t": "ahoj"}, {"r": "a", "t": "čau"}])

    def test_reads_continue_where_the_last_one_ended(self):
        h = cap.History()
        h.feed(b"a.jsonl 50 0\n" + self._line(type="user", message={"content": "jeden"}))
        h.feed(b"a.jsonl 90 50\n" + self._line(type="user", message={"content": "dva"}))
        self.assertEqual([m["t"] for m in h.msgs], ["jeden", "dva"])
        self.assertEqual((h.first, h.offset), (0, 90))

    def test_what_was_typed_while_claude_worked_is_a_message_too(self):
        # #1659: it stands in the transcript only as an attachment; a third of the owner's words
        h = cap.History()
        other = b"".join(_line(attachment=dict({"type": "queued_command", "prompt": "x", "commandMode": "prompt"}, **kw), type="attachment")
                         for kw in ({"origin": {"kind": "channel"}, "isMeta": True}, {"commandMode": "task-notification"},
                                    {"origin": {"kind": "channel"}}, {"prompt": None}))
        self.assertTrue(h.feed(b"a.jsonl 9 0\n" + other + QUEUED))
        self.assertEqual(h.msgs, [{"r": "u", "t": "1"}])

    def test_a_wrapped_paste_is_a_message(self):
        # Claude Code wraps a paste of four lines or 800 characters; the page sends everything as a paste
        h = cap.History()
        wrapped = '\n\n<pasted_content id="7f">\na\nb < c\nd\n</pasted_content id="7f">'
        self.assertTrue(h.feed(b"a.jsonl 9 0\n" + _line(type="user", message={"content": wrapped})
                               + _line(attachment={"type": "queued_command", "prompt": "pozri " + wrapped, "commandMode": "prompt"}, type="attachment")
                               + _line(type="user", message={"content": "<command-name>/clear</command-name>"})))
        self.assertEqual([m["t"] for m in h.msgs], ["a\nb < c\nd", "pozri \n\n\na\nb < c\nd"])

    def test_a_new_session_is_another_conversation(self):
        h = cap.History()
        h.feed(b"a.jsonl 10 0\n" + self._line(type="user", message={"content": "a"}))
        was = h.of
        h.feed(b"b.jsonl 10 0\n" + self._line(type="user", message={"content": "b"}))
        self.assertEqual((h.first, h.msgs), (0, [{"r": "u", "t": "b"}]))
        self.assertNotEqual(h.of, was)

    def test_a_longer_new_session_is_read_from_its_start(self):
        asked = []

        async def read(sid, offset):
            asked.append(offset)
            name, size = ("a", 500) if len(asked) == 1 else ("b", 900)
            return b"%s.jsonl %d %d\n" % (name.encode(), size, offset) + self._line(type="user", message={"content": "%s%d" % (name, offset)})
        r = cap.PhoneReader("inv", g._TAB_ID_RE, history=read)

        async def go():
            first = json.loads(await r.history_body("/phone-history?id=alfa&since=0"))
            r._hist["alfa"].read_at = float("-inf")
            return first, json.loads(await r.history_body("/phone-history?id=alfa&since=1&of=" + first["of"]))
        first, second = asyncio.run(go())
        self.assertEqual(asked, [0, 500, 0])
        self.assertEqual((second["from"], [m["t"] for m in second["msgs"]]), (0, ["b0"]))
        self.assertNotEqual(second["of"], first["of"])

    def test_two_sessions_in_turn_never_repeat_a_message(self):
        names = iter("abaabb")

        async def read(sid, offset):
            return b"%s.jsonl %d %d\n" % (next(names).encode(), 500, offset) + self._line(type="user", message={"content": "m%d" % offset})
        r = cap.PhoneReader("inv", g._TAB_ID_RE, history=read)

        async def go():
            out = []
            for _ in range(3):
                out.append(json.loads(await r.history_body("/phone-history?id=alfa&since=0")))
                r._hist["alfa"].read_at = float("-inf")
            return out
        for body in asyncio.run(go()):
            self.assertEqual([m["t"] for m in body["msgs"]].count("m0"), 1)

    def test_a_tail_keeps_every_whole_line(self):
        h = cap.History()           # the piece it starts in may have been left out at the source already
        h.feed(b"a.jsonl 99 50\n" + self._line(type="user", message={"content": "ok"}))
        self.assertEqual(h.msgs, [{"r": "u", "t": "ok"}])
        h = cap.History()
        h.feed(b"a.jsonl 99 50\n" + b'ent": "x"}}\n' + self._line(type="user", message={"content": "ok"}))
        self.assertEqual(h.msgs, [{"r": "u", "t": "ok"}])

    def test_a_bad_header_is_a_failure(self):
        self.assertFalse(cap.History().feed(b"garbage\n"))

    def test_the_route_serves_from_since(self):
        async def read(sid, offset):
            line = (json.dumps({"type": "user", "message": {"content": "m"}}) + "\n").encode()
            return b"a.jsonl %d 0\n" % (2 * len(line)) + 2 * line
        r = cap.PhoneReader("inv", g._TAB_ID_RE, history=read)

        async def both():
            every = json.loads(await r.history_body("/phone-history?id=alfa&since=1"))      # a page that counts in another one
            return every, json.loads(await r.history_body("/phone-history?id=alfa&since=1&of=" + every["of"]))
        every, rest = asyncio.run(both())
        self.assertEqual((every["ok"], every["from"], len(every["msgs"])), (True, 0, 2))
        self.assertEqual(rest, {"ok": True, "of": every["of"], "from": 1, "msgs": [{"r": "u", "t": "m"}]})
        bad = asyncio.run(r.history_body("/phone-history?id=../x&since=0"))
        self.assertEqual(json.loads(bad), {"ok": False})


class TestCaptureArgv(unittest.TestCase):
    def test_remote_uses_the_tab_key_without_a_pty(self):
        argv, env = cap.build_capture_argv(INVENTORY[1])
        self.assertEqual(env, {})
        self.assertEqual(argv[-2:], ["beta@100.1.1.1", cap.WEBTERM_CAPTURE_VERB])
        self.assertIn("-T", argv)
        self.assertNotIn("-t", argv)
        self.assertIn(os.path.expanduser("~/key"), argv)

    def test_local_runs_the_body_with_the_verb(self):
        argv, env = cap.build_capture_argv(INVENTORY[0])
        self.assertEqual(argv[:2], ["sh", "-c"])
        self.assertEqual(env, {"SSH_ORIGINAL_COMMAND": cap.WEBTERM_CAPTURE_VERB})

    def test_the_child_becomes_the_ssh_so_a_timeout_kills_it(self):
        # review 🔴: a python parent died on the timeout and left ssh holding the pipe.
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(d), True)
        inv = d / "inv.json"
        inv.write_text(json.dumps(INVENTORY))
        with mock.patch.object(os, "execvpe", side_effect=SystemExit(0)) as ex:
            with self.assertRaises(SystemExit):
                cap.capture_main(["beta"], inventory_path=str(inv))
        self.assertEqual(ex.call_args[0][0], "ssh")

    def test_an_id_outside_the_inventory_is_refused(self):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(d), True)
        inv = d / "inv.json"
        inv.write_text(json.dumps(INVENTORY))
        self.assertEqual(cap.capture_main(["gamma"], inventory_path=str(inv)), 2)
        self.assertEqual(cap.capture_main([], inventory_path=str(inv)), 2)


class _Writer:
    def __init__(self):
        self.sent = b""

    def write(self, data):
        self.sent += data

    async def drain(self):
        pass


class TestGatewayRoute(unittest.TestCase):
    HDR = "Cf-Access-Authenticated-User-Email"

    def _gw(self, inventory="inv.json", result=b"text"):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(d), True)
        self.calls = []

        async def capture(sid):
            self.calls.append(sid)
            if isinstance(result, Exception):
                raise result
            return result
        return g.Gateway(str(d / "index.html"), None, "127.0.0.1", 1, "/t", [],
                         trust_access_header=self.HDR, inventory=inventory,
                         phone_capture=capture)

    def _get(self, gw, target, authed=True, method="GET"):
        headers = [(self.HDR, "owner@example.com")] if authed else []
        writer = _Writer()
        asyncio.run(gw._route_phone_read(writer, target, method, headers))
        return writer.sent

    def test_an_unauthenticated_read_is_denied(self):
        gw = self._gw()
        self.assertIn(b"403", self._get(gw, "/phone-read?id=alfa", authed=False).split(b"\r\n")[0])
        self.assertEqual(self.calls, [])

    def test_no_inventory_means_no_route(self):
        gw = self._gw(inventory=None)
        self.assertIn(b"404", self._get(gw, "/phone-read?id=alfa").split(b"\r\n")[0])

    def test_only_get(self):
        self.assertIn(b"404", self._get(self._gw(), "/phone-read?id=alfa", method="POST").split(b"\r\n")[0])

    def test_returns_the_pane(self):
        sent = self._get(self._gw(), "/phone-read?id=alfa")
        self.assertEqual(json.loads(sent.split(b"\r\n\r\n", 1)[1]), {"ok": True, "text": "text"})

    def test_a_bad_id_never_reaches_the_capture(self):
        gw = self._gw()
        for q in ("", "?id=", "?id=../x", "?id=a%20b", "?id=a&id=b", "?id=-x"):
            sent = self._get(gw, "/phone-read" + q)
            self.assertEqual(json.loads(sent.split(b"\r\n\r\n", 1)[1]), {"ok": False}, q)
        self.assertEqual(self.calls, [])

    def test_a_failed_read_is_ok_false_and_not_an_error(self):
        sent = self._get(self._gw(result=None), "/phone-read?id=alfa")
        self.assertIn(b"200", sent.split(b"\r\n")[0])
        self.assertEqual(json.loads(sent.split(b"\r\n\r\n", 1)[1]), {"ok": False})
        sent = self._get(self._gw(result=asyncio.TimeoutError()), "/phone-read?id=alfa")
        self.assertEqual(json.loads(sent.split(b"\r\n\r\n", 1)[1]), {"ok": False})

    def test_a_burst_costs_one_capture(self):
        gw = self._gw()

        async def burst():
            await asyncio.gather(*[gw.phone.text("alfa") for _ in range(5)])
        asyncio.run(burst())
        self.assertEqual(self.calls, ["alfa"])

    def test_a_failing_tab_is_not_retried_at_poll_speed(self):
        gw = self._gw(result=None)

        async def twice():
            await gw.phone.text("alfa")
            gw.phone._cache["alfa"] = (gw.phone._cache["alfa"][0] - 5, None)
            await gw.phone.text("alfa")
        asyncio.run(twice())
        self.assertEqual(self.calls, ["alfa"])

    def test_spawns_are_capped_across_tabs(self):
        peak = [0, 0]

        async def capture(sid):
            peak[0] += 1
            peak[1] = max(peak)
            await asyncio.sleep(0.01)
            peak[0] -= 1
            return b"x"
        gw = self._gw()
        gw.phone.capture = capture

        async def burst():
            await asyncio.gather(*[gw.phone.text("t%d" % i) for i in range(12)])
        asyncio.run(burst())
        self.assertEqual(peak[1], cap.PHONE_READ_MAX_SPAWNS)

    def test_the_id_maps_stay_bounded(self):
        gw = self._gw()

        async def many():
            for i in range(cap.PHONE_READ_MAX_IDS + 5):
                await gw.phone.text("t%d" % i)
        asyncio.run(many())
        self.assertLessEqual(len(gw.phone._locks), cap.PHONE_READ_MAX_IDS + 1)
        self.assertLessEqual(len(gw.phone._cache), cap.PHONE_READ_MAX_IDS + 1)

    def test_units_pass_their_own_inventory(self):
        self.assertIn("--inventory " + str(w.WEBTERM_INVENTORY_PATH),
                      w._render_webterm_gateway_unit("127.0.0.1", access_mode=True))


class TestLeaf(unittest.TestCase):
    def test_pane_text_is_never_markup(self):
        # round 2 draws colour spans and markdown nodes: textContent only, never markup
        self.assertNotIn("innerHTML", phone.PHONE_DRAW_HTML)
        self.assertIn("sp.textContent = t", phone.PHONE_DRAW_HTML)

    def test_off_unless_the_gateway_has_the_route(self):
        html = w.render_dashboard_html(INVENTORY, ttyd_base="/t")
        self.assertIn('"phone_read": false', html.replace('"phone_read":false', '"phone_read": false'))
        self.assertIn("if (!CFG.phone_read", html)


_STUB = """<!DOCTYPE html><html><body><textarea class="xterm-helper-textarea"></textarea><script>
window.__sent = []; window.__pastes = [];
window.term = { options: {}, modes: {}, cols: 176, rows: 51, element: document.body,
  focus() {}, resize() {}, paste(t) { window.__pastes.push(t); },
  input(d) { window.__sent.push(d); }, onSelectionChange() {}, parser: {}, getSelection() { return ''; } };
</script></body></html>"""


class _Handler(kb._QuietHandler):
    def do_GET(self):
        if self.path.startswith("/phone-history"):
            sid = self.path.split("id=", 1)[1].split("&", 1)[0]
            since = int(self.path.split("since=", 1)[1].split("&")[0])
            msgs = [{"r": "u", "t": "otázka <i>%s</i>" % sid}, {"r": "a", "t": "odpoveď " + sid}]
            return self._json({"ok": True, "of": "x", "from": since, "msgs": msgs[since:]})
        if not self.path.startswith("/phone-read"):
            return super().do_GET()
        sid = self.path.split("id=", 1)[1]
        if sid == INV3[2]["id"]:
            body = {"ok": False}
        else:
            idx = [e["id"] for e in INV3].index(sid)
            wide = "x" * 174
            body = {"ok": True, "text": "tab%d\n<b>raw</b>\n%s\npokračovanie\n%s\n%s\n%s\n\n\n" % (
                idx, wide, "slovo " * 60, "─" * 176, "\n".join("riadok %d" % i for i in range(120)))}
        self._json(body)

    def _json(self, body):
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


INV3 = [dict(INVENTORY[0]), dict(INVENTORY[1]), dict(INVENTORY[1], id="gama", preferred="gama")]


if __name__ == "__main__":
    unittest.main()
