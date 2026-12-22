"""#1522: a project account's autopilot holds until I, U and W are all 0. With
only U and W left it keeps ONE background `stream-wait`, which refuses to wait
while a W ticket is owed a push or waits on a ticket that is already closed.
"""
import io
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import airuleset  # noqa: E402
import cli_quals_cmd  # noqa: E402
import cli_stream_wait as sw  # noqa: E402

W = "%d\t2026-12-01T10:00:00Z\timplement\t%s\t%s"
LIST = "# columns: number  created  action  title"


class _Core(unittest.TestCase):
    """A full-authority box; `self.out` = {flag: printed text} of core-quals."""

    def setUp(self):
        self.out = {"count": "0", "list_dispatchable": "", "waiting": "", "ops_wait": ""}
        self.refs, self.waits = {}, []

        def core(args):
            text = self.out[next(k for k in self.out if getattr(args, k, False))]
            if text is None:
                raise SystemExit(1)
            print(text)

        def wait(fetch, interval, max_s, **kw):
            self.waits.append((interval, max_s))
            return "heartbeat", [], {"polls": 1, "errors": 0, "holds": 0}
        for target, name, value in (
                (airuleset, "resolve_authority", lambda **k: "full"),
                (airuleset, "_repo_root", lambda: "/r"),
                (cli_quals_cmd, "cmd_core_quals", core),
                (sw, "closed_blockers", lambda numbers, root: dict(self.refs)),
                (sw, "wait_for_change", wait), (sw, "_default_backoff", lambda: 0),
                (sw, "close_owed_rows", mock.Mock(side_effect=AssertionError("a stream's job")))):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    def _run(self, **kw):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = sw.run(SimpleNamespace(**dict({"interval": 300, "max": None, "left": False}, **kw)))
        return rc, out.getvalue() + err.getvalue()


class Waiting(_Core):
    def test_only_u_and_w_left_waits_up_to_six_hours(self):
        self.out["ops_wait"] = W % (7, "ops-wait", "vendor reply")
        self.out["waiting"] = "9\t2026-12-01T10:00:00Z\timplement\tanswer\tquestion"
        rc, _text = self._run()
        self.assertEqual((rc, self.waits), (0, [(300, 6 * 3600)]))

    def test_work_in_i_refuses(self):
        self.out["list_dispatchable"] = "5\tfix the thing"
        rc, text = self._run()
        self.assertEqual((rc, self.waits), (3, []))
        self.assertIn("#5 fix the thing", text)

    def test_a_push_that_is_due_refuses_and_says_what_counts(self):
        self.out["ops_wait"] = "\n".join((W % (7, "ops-wait stale!", "vendor reply"),
                                          W % (8, "ops-wait no-target!", "fresh"),
                                          "# W-summary: total=2"))
        rc, text = self._run()
        self.assertEqual((rc, self.waits), (3, []))
        self.assertIn("#7 vendor reply", text)
        self.assertNotIn("#8", text)
        self.assertIn("still waiting", text)          # is named as not a push

    def test_a_blocker_that_is_already_closed_refuses(self):
        self.out["ops_wait"] = W % (7, "ops-wait", "vendor reply")
        self.refs = {7: ["camera-box#1567"]}
        rc, text = self._run()
        self.assertEqual((rc, self.waits), (3, []))
        self.assertIn("camera-box#1567", text)

    def test_unreadable_lists_wait_anyway(self):
        self.out["ops_wait"] = self.out["list_dispatchable"] = None
        self.assertEqual(self._run()[0], 0)
        self.assertEqual(len(self.waits), 1)


class Left(_Core):
    def test_the_three_numbers(self):
        self.out.update(count="4", waiting="9\tx\n10\tx", ops_wait=W % (7, "ops-wait", "a") + "\n# W-summary: total=1")
        self.assertEqual(self._run(left=True), (0, "I=4 U=2 W=1\n"))
        self.assertEqual(self.waits, [])

    def test_all_empty(self):
        self.assertEqual(self._run(left=True), (0, "I=0 U=0 W=0\n"))

    def test_a_failed_read_is_never_a_zero(self):
        for part in ("count", "waiting", "ops_wait"):
            keep, self.out[part] = self.out[part], None
            rc, text = self._run(left=True)
            self.out[part] = keep
            self.assertEqual(rc, 1, part)
            self.assertNotIn("=0", text)


class WindowRole(_Core):
    def test_a_gatekeeper_window_counts_its_own_tickets(self):
        seen = []
        with mock.patch.object(sw, "window_role", lambda: "infra"), \
                mock.patch.object(cli_quals_cmd, "cmd_core_quals",
                                  lambda args: seen.append(args.role) or print("0")):
            self._run(left=True)
        self.assertEqual(seen, ["infra"] * 3)


class Blockers(unittest.TestCase):
    ROWS = [{"number": 7, "comments": [
        {"createdAt": "2026-12-01T00:00:00Z", "body": "Waiting-on: dstack — dstack#1 — its ticket"},
        {"createdAt": "2026-12-09T00:00:00Z",
         "body": "Waiting-on: camera-box — zbynekdrlik/camera-box#1567 is done, see #7 — its ticket"}]},
        {"number": 8, "comments": [{"createdAt": "2026-12-09T00:00:00Z", "body":
                                    "Waiting-on: obs — obs#1 and dstack#2 — their tickets"}]},
        {"number": 9, "comments": [{"createdAt": "2026-12-09T00:00:00Z", "body": "Waiting-on: Marcel — calls — phone"}]}]

    def test_the_newest_line_names_the_blockers(self):
        self.assertEqual(sw.named_blockers(self.ROWS, "zbynekdrlik/vstack"),
                         {7: [("zbynekdrlik/camera-box", 1567)],
                          8: [("zbynekdrlik/obs", 1), ("zbynekdrlik/dstack", 2)]})

    def test_only_when_every_blocker_is_closed(self):
        states = {("zbynekdrlik/camera-box", 1567): "CLOSED", ("zbynekdrlik/obs", 1): "CLOSED",
                  ("zbynekdrlik/dstack", 2): "OPEN"}
        named = sw.named_blockers(self.ROWS, "zbynekdrlik/vstack")
        self.assertEqual(sw.all_closed(named, states), {7: ["zbynekdrlik/camera-box#1567"]})
        self.assertEqual(sw.all_closed(named, {}), {})          # not visible to this account


if __name__ == "__main__":
    unittest.main()
