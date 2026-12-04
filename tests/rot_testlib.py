"""Shared fixtures for the #1435 rot tests (a fake gh for `refresh`). A
`_testlib` sibling: the push gate's `unittest discover` cannot import one
test module from another."""

import json
import time

import cli_ticket_facts as f
from ticket_facts_testlib import _graphql

NOW = 1796389790.0
DAY = 86400.0


def _iso(epoch):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


class Fake:
    """gh_fn for refresh: bodies, edit times, ref states, configurable."""

    def __init__(self, bodies, edited, refs=None, fail_refs=False, reopened=()):
        self.bodies, self.edited, self.refs = bodies, edited, refs or {}
        self.fail_refs, self.reopened = fail_refs, set(reopened)

    def __call__(self, args):
        q = " ".join(args)
        if "stateReason" in q:
            return json.dumps({"data": {"repository": {
                "i%d" % n: {"stateReason": "REOPENED" if n in self.reopened else None,
                            "title": "t", "body": b} for n, b in self.bodies.items()}}})
        if "issueOrPullRequest" in q:
            return "" if self.fail_refs else json.dumps({"data": {"repository": {
                "r%d" % n: {"__typename": "Issue", "state": s} for n, s in self.refs.items()}}})
        if "lastEditedAt" in q:
            return json.dumps({"data": {"repository": {
                "i%d" % n: {"createdAt": _iso(self.edited[n] - 30 * DAY),
                            "lastEditedAt": _iso(self.edited[n]),
                            "comments": {"nodes": [{"createdAt": _iso(NOW - 3600)}]}}
                for n in self.bodies}}})
        return json.dumps(_graphql())


def _refresh(home, fake, now=NOW, prs_ok=True):
    gh = fake if prs_ok else (lambda a: fake(a) if "stateReason" in " ".join(a)
                              or "lastEditedAt" in " ".join(a)
                              or "issueOrPullRequest" in " ".join(a) else "")
    return f.refresh("/repo", "o/r", set(fake.bodies), home=home, gh_fn=gh, now=now,
                     deploy_fn=lambda r, s: None,
                     released_fn=lambda *a: {n: ["abc%d" % n] for n in fake.bodies})
