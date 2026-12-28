"""#1427 — an owner-deferred question returns to U by itself on its date.

When the owner defers a decision, the stream parks the ticket with
`autopilot-skip` (counted in the footer's `skip`, out of U) and writes a line
`Deferred-until: YYYY-MM-DD` on the ticket (body or a comment; the NEWEST line
wins). On that date (Europe/Bratislava) this pass swaps `autopilot-skip` back to
`needs-decision` and comments why, so the ticket is in U again and the session
asks the question anew.

#1522: a skip stays only with the owner's word on the ticket (`owner_skip`). A
ticket without it goes back into I with a comment: on 28.12.2026 restreamer had
seven of them, skipped since 8.10. by nobody's decision, and a question asked on one
of them was never seen, because the label hides the ticket.

It runs in Job 56, hourly per checkout and in its own transient unit: after the
close-released pass on stream boxes and the gk box, alone (`--skips`) on a project
box, dry when that run is dry.
Owner 3.12.2026: "ak su u2 odlzoene nemali by svietit v U ... za 2 tyzdne sa
znova presunut do U".
"""
import datetime
import json
import re
import subprocess

LINE_RX = re.compile(r"\bDeferred-until:\s*`?(\d{4}-\d{2}-\d{2})\b")   # anywhere in a line (live shape)
SKIP, BACK = "autopilot-skip", "needs-decision"


_OWNER = r"(?:owner|majite[lľ]|vlastn[ií]k|zbyn|marek)"
_RULED = r"(?:ROZHODNUT|DECIDED|ruling|verbatim)"
_WORD_RX = re.compile(r"(?i)%s[^\n]{0,80}?%s|%s[^\n]{0,80}?%s|%s z[aá]merne|\((?:owner|user) decision\)"
                      % (_RULED, _OWNER, _OWNER, _RULED, _OWNER))
_OFF_RX = re.compile(r"(?i)\bskip|odlo[zž]|odklad|postpon|defer|put off|\bpark|zatia[lľ]|for now|\blater\b|on hold|"
                     r"nerie[sš]i|teraz nie|not (?:now|bought|autopilot-workable)")
_NEAR = 400                 # the put-off word stands beside the ruling, before or after it
_BACK_TEXT = ("Back into work: `autopilot-skip` stays only with the owner's word on the ticket, and there is none here. "
              "Read it against today's code: close it, do it, or ask the owner. If the owner did say so, write "
              "`ROZHODNUTÉ (owner, <date>): skip, \"<the owner's words>\"`, with `Deferred-until: YYYY-MM-DD` when it has an "
              "end, and set the label again. (airuleset #1522)")
_FAR_DAYS = 31              # a date further ahead than this needs the owner's word beside it
_SAID_TWICE = 2             # after this many of our comments the label goes without another one
_MANY = 100                 # `gh issue list` gives a thread's first 100 comments, `gh issue view` all


def _texts(issue):
    return [issue.get("body") or ""] + [(c or {}).get("body") or "" for c in issue.get("comments") or []]


def owner_skip(issue):
    """True when a text of the ticket holds a decision of the owner that puts it off (tried on the
    25 skipped tickets of 28.12.2026 and restreamer's seven). The label's own name says nothing."""
    for text in _texts(issue):
        if text.startswith(_BACK_TEXT[:60]):
            continue
        text = text.replace(SKIP, "")
        if any(_OFF_RX.search(text, max(0, m.start() - _NEAR), m.end() + _NEAR) for m in _WORD_RX.finditer(text)):
            return True
    return False


def _far(today):
    return (datetime.date.fromisoformat(today) + datetime.timedelta(days=_FAR_DAYS)).isoformat()


def today_local():
    from zoneinfo import ZoneInfo
    return datetime.datetime.now(ZoneInfo("Europe/Bratislava")).date().isoformat()


def deferred_date(issue):
    """The newest valid `Deferred-until:` date of an issue (body, then comments
    in order), or None."""
    found = None
    for text in _texts(issue):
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
    import airuleset
    # the unit's PATH finds the bare gh first, which has no login on a project account
    return subprocess.run(["gh", *argv], capture_output=True, text=True, timeout=60, env=airuleset._gh_env())


def _whole(issue, slug, gh):
    """The issue with every comment; None when a long thread cannot be read (then it stays as it is)."""
    if len(issue.get("comments") or []) < _MANY:
        return issue
    r = gh(["issue", "view", str(issue["number"]), "-R", slug, "--json", "body,comments"])
    try:
        return dict(issue, **json.loads(r.stdout)) if r.returncode == 0 else None
    except (ValueError, TypeError):
        return None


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
    whole = [_whole(i, slug, gh) for i in issues]
    lines = ["#%d not read, it stays as it is" % i["number"] for i, w in zip(issues, whole) if w is None]
    issues = [w for w in whole if w is not None]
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
    for issue in issues:
        date = deferred_date(issue)
        if owner_skip(issue) or (date and date <= _far(today)):
            continue
        number, title = issue["number"], issue.get("title") or ""
        if apply:
            e = gh(["issue", "edit", str(number), "-R", slug, "--remove-label", SKIP])
            if e.returncode != 0:
                lines.append("#%d return FAILED: %s" % (number, (e.stderr or "").strip()[:200]))
                continue
            if sum(t.startswith(_BACK_TEXT[:60]) for t in _texts(issue)) < _SAID_TWICE:
                gh(["issue", "comment", str(number), "-R", slug, "--body", _BACK_TEXT])
        lines.append("#%d %s to I (skipped without the owner's word) — %s"
                     % (number, "returned" if apply else "would return", title))
    return lines
