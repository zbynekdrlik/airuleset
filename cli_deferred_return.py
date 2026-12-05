"""#1427 — an owner-deferred question returns to U by itself on its date.

When the owner defers a decision, the stream parks the ticket with
`autopilot-skip` (counted in the footer's `skip`, out of U) and writes a line
`Deferred-until: YYYY-MM-DD` on the ticket (body or a comment; the NEWEST line
wins). On that date (Europe/Bratislava) this pass swaps `autopilot-skip` back to
`needs-decision` and comments why, so the ticket is in U again and the session
asks the question anew. A skip WITHOUT such a line is never touched: those are
the owner's own exclusions.

It runs after the close-released pass (Job 56: hourly per checkout on stream
boxes and the gk box, its own transient unit), dry when that run is dry.
Owner 3.12.2026: "ak su u2 odlzoene nemali by svietit v U ... za 2 tyzdne sa
znova presunut do U".
"""
import datetime
import json
import re
import subprocess

LINE_RX = re.compile(r"\bDeferred-until:\s*`?(\d{4}-\d{2}-\d{2})\b")   # anywhere in a line (live shape)
SKIP, BACK = "autopilot-skip", "needs-decision"


def today_local():
    from zoneinfo import ZoneInfo
    return datetime.datetime.now(ZoneInfo("Europe/Bratislava")).date().isoformat()


def deferred_date(issue):
    """The newest valid `Deferred-until:` date of an issue (body, then comments
    in order), or None."""
    texts = [issue.get("body") or ""] + [(c or {}).get("body") or ""
                                         for c in issue.get("comments") or []]
    found = None
    for text in texts:
        for m in LINE_RX.finditer(text):
            try:
                datetime.date.fromisoformat(m.group(1))
            except ValueError:
                continue
            found = m.group(1)
    return found


def due(issues, today):
    """`[(number, date, title)]` of the skipped issues whose date has come."""
    out = []
    for issue in issues:
        names = {(lb or {}).get("name") for lb in issue.get("labels") or []}
        if SKIP not in names:
            continue
        date = deferred_date(issue)
        if date and date <= today:
            out.append((issue["number"], date, issue.get("title") or ""))
    return out


def _default_gh(argv):
    return subprocess.run(["gh", *argv], capture_output=True, text=True, timeout=60)


def run(slug, apply=False, gh_fn=None, today=None):
    """Return report lines; swap labels + comment only when `apply`."""
    if gh_fn is None:   # #1136 class: a test never reaches the real gh
        from watchdog.disk_guard_escalation import running_under_pytest
        if running_under_pytest():
            return []
    gh = gh_fn or _default_gh
    today = today or today_local()
    r = gh(["issue", "list", "-R", slug, "--state", "open", "--label", SKIP, "--limit", "200",
            "--json", "number,title,body,labels,comments"])
    if r.returncode != 0:
        return ["deferred-return: gh issue list failed: %s" % (r.stderr or "").strip()[:200]]
    try:
        issues = json.loads(r.stdout or "[]")
    except ValueError:
        return ["deferred-return: unreadable gh output"]
    lines = []
    for number, date, title in due(issues, today):
        if not apply:
            lines.append("#%d would return to U (Deferred-until %s) — %s" % (number, date, title))
            continue
        e = gh(["issue", "edit", str(number), "-R", slug, "--remove-label", SKIP,
                "--add-label", BACK])
        if e.returncode != 0:
            lines.append("#%d return FAILED: %s" % (number, (e.stderr or "").strip()[:200]))
            continue
        gh(["issue", "comment", str(number), "-R", slug, "--body",
            "Deferred-until %s reached: the owner's deferral ended, so this question is back "
            "in U (`%s` -> `%s`). The session asks it anew. (airuleset #1427)"
            % (date, SKIP, BACK)])
        lines.append("#%d returned to U (Deferred-until %s) — %s" % (number, date, title))
    return lines
