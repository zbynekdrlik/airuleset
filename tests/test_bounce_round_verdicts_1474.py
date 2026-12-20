"""#1474 — the hand-off composer counts bounce rounds the way the gate does.

odoo-erp #11143: `airuleset.py handoff` stamped `Bounce-round: 4` from three
`prio:bounce` label adds, the gate expected 3 = 1 + two `## Gatekeeper review
verdict: BOUNCE` heading comments, and a correct hand-off failed. The gate's
canonical rule (odoo-erp `scripts/handoff_gate/bounce_round.py`, #6630) is
1 + the BOUNCE verdict headings; label events are its retired definition.
"""
import contextlib
import io
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import cli_quals  # noqa: E402

BOUNCE = "## Gatekeeper review verdict: BOUNCE\ngk-state: BOUNCE @a1b2c3d4\n- 🔴 1 — x"
ACCEPT = "## Gatekeeper review verdict: ACCEPT\ngk-state: ACCEPT @a1b2c3d4"
LABEL_ADD = {"event": "labeled", "label": {"name": "prio:bounce"}}


def runner_for(comment_pages, events=(), labels=(), calls=None):
    """A fake `_gh_out`: comment pages concatenated the way `gh api --paginate` prints them."""
    def run(*args, **_kw):
        if calls is not None:
            calls.append(args)
        if args[0] == "api" and args[1].endswith("/comments"):
            return "".join(json.dumps([b if isinstance(b, dict) else {"body": b} for b in page])
                           for page in comment_pages)
        if args[0] == "api" and args[1].endswith("/events"):
            return json.dumps(list(events))
        return json.dumps({"labels": [{"name": n} for n in labels]})
    return run


def rnd(run, repo="zbynekdrlik/odoo-erp"):
    return cli_quals._bounce_round(11143, "stream", runner=run, repo=repo)


class TestGateDefinition(unittest.TestCase):
    def test_the_11143_shape_is_round_3(self):
        run = runner_for([["READY-FOR-REVIEW r2", BOUNCE, "READY-FOR-REVIEW r3", BOUNCE]],
                         events=[LABEL_ADD] * 3, labels=["prio:bounce"])
        self.assertEqual(rnd(run), 3)

    def test_label_events_without_verdicts_do_not_count(self):
        self.assertEqual(rnd(runner_for([["READY-FOR-REVIEW"]], events=[LABEL_ADD] * 2)), 1)

    def test_only_a_heading_verdict_naming_bounce_counts(self):
        bodies = [ACCEPT, "**Gatekeeper review verdict: BOUNCE**", "Gatekeeper review verdict: BOUNCE",
                  "The BOUNCE of yesterday\n## Gatekeeper review verdict: BOUNCE",
                  "##### Gatekeeper review verdict: BOUNCE", "## Gatekeeper review verdict: BOUNCED",
                  "## Gatekeeper review verdict: bounce", {"body": None}]
        self.assertEqual(rnd(runner_for([bodies])), 1)

    def test_lookalikes_the_gate_does_not_count(self):
        """Review: BOUNCE in an ACCEPT verdict's body, a quoted verdict, a
        4-space indent (a code block) and a longer word are no bounce."""
        bodies = ["## Gatekeeper review verdict: ACCEPT\n\nThe round-1 BOUNCE findings are fixed",
                  "> ## Gatekeeper review verdict: BOUNCE",
                  "    ## Gatekeeper review verdict: BOUNCE",
                  "## Gatekeeper review verdict: XBOUNCE"]
        self.assertEqual(rnd(runner_for([bodies])), 1)

    def test_heading_variants_the_gate_counts(self):
        bodies = ["   #### gatekeeper review verdict: BOUNCE", "#Gatekeeper review verdict: ACCEPT (kód) + BOUNCE (spec)",
                  "## Gatekeeper review verdict: BOUNCE\r\nbody", "# Gatekeeper review verdict: BOUNCE @abc"]
        self.assertEqual(rnd(runner_for([bodies])), 5)

    def test_every_page_counts(self):
        self.assertEqual(rnd(runner_for([[BOUNCE] * 2, ["x"], [BOUNCE]])), 4)

    def test_the_comments_of_the_named_repo_are_read(self):
        calls = []
        rnd(runner_for([[BOUNCE]], calls=calls))
        self.assertIn(("api", "repos/zbynekdrlik/odoo-erp/issues/11143/comments", "--paginate"),
                      [c[:3] for c in calls])

    def test_a_failed_fetch_is_round_1_or_the_label_floor(self):
        self.assertEqual(rnd(lambda *a, **k: ""), 1)
        run = runner_for([], labels=["prio:bounce"])
        self.assertEqual(rnd(lambda *a, **k: "" if a[0] == "api" else run(*a)), 2)

    def test_the_label_floor_stays(self):
        self.assertEqual(rnd(runner_for([["READY-FOR-REVIEW"]], labels=["prio:bounce"])), 2)


def raw_runner(comments_raw, calls=None):
    """A fake `_gh_out` whose comments fetch prints `comments_raw` verbatim."""
    def run(*args, **kw):
        if calls is not None:
            calls.append((args, kw))
        if args[0] == "api":
            return comments_raw
        return json.dumps({"labels": []})
    return run


class TestFetchOutput(unittest.TestCase):
    PAGE = json.dumps([{"body": BOUNCE}])

    def test_truncated_output_is_round_1(self):
        self.assertEqual(rnd(raw_runner(self.PAGE[:-3])), 1)

    def test_pages_split_by_newlines_all_count(self):
        self.assertEqual(rnd(raw_runner(self.PAGE + "\n" + self.PAGE + "\n")), 3)

    def test_an_error_object_after_a_page_is_round_1(self):
        self.assertEqual(rnd(raw_runner(self.PAGE + '{"message": "API rate limit"}')), 1)

    def test_a_failed_fetch_says_so(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(rnd(raw_runner("")), 1)
        self.assertIn("round 1 assumed", err.getvalue())
        self.assertIn("11143", err.getvalue())

    def test_an_unparseable_fetch_says_so(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(rnd(raw_runner(self.PAGE[:-3])), 1)
        self.assertIn("round 1 assumed", err.getvalue())

    def test_a_read_fetch_says_nothing(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rnd(raw_runner("[]"))
        self.assertEqual(err.getvalue(), "")

    def test_the_fetch_allows_the_gate_timeout(self):
        """Review: the gate reads /comments with 90 s; a long ticket (1092
        comments, 11 MB) took ~6 s, so 30 s could fail where the gate reads."""
        calls = []
        rnd(raw_runner("[]", calls))
        api = [kw for args, kw in calls if args[0] == "api"]
        self.assertEqual([kw.get("timeout") for kw in api], [90])


if __name__ == "__main__":
    unittest.main()
