"""What the AI services cost by project and purpose, against a budget: the owner's page ``/naklady`` (#1578, #1658).

    python3 cli_ai_costs.py         # reads OpenRouter and Soniox, writes the page; the watchdog does it once a day
    python3 cli_ai_costs.py text    # the same as text, for the review that comes before the owner is asked for money

Each call says what it was for: OpenRouter in the request's field ``user``, Soniox in ``client_reference_id``
("presenter snv study-audio"). Three private files on the controller hold what no service knows: the monthly budget of
each project (``BUDGETS``, {project: USD}), the last review (``REVIEW``, {"when", "span", "total", "items": [{"what",
"usd", "why", "then"}]}) and what a review found out about calls that did not say their purpose (``KNOWN``, {month:
{project: {the line of the page: [[what for, USD]]}}}). A project that stands out gets a ticket for airuleset, not for
the owner.
"""
import collections
import datetime as dt
import functools
import html
import json
import os
import re
import sys
import urllib.parse
from pathlib import Path
from zoneinfo import ZoneInfo

import cli_ai_keys as ai

PAGE = Path.home() / ".claude/webterm-zbynek-dash/naklady.html"        # cli_webterm_gateway.COSTS_FILE in the folder of that dashboard
BUDGETS = Path.home() / ".claude/ai-budgets.json"
REVIEW = Path.home() / ".claude/ai-costs-review.json"
KNOWN = Path.home() / ".claude/ai-costs-known.json"
TOLD = Path.home() / ".claude/ai-costs-told.json"        # the titles of the cases that have had their ticket
DAY_LIMIT = 1.0          # USD of one project in one day: more is a case
NEAR_LIMIT = 0.8         # the part of a key's limit that is a case: the limits are the budgets, so its calls are refused before a project is above one
NO_BUDGET = 0.5          # USD a month a project may cost before somebody gives it a budget
MONTHS = ("január", "február", "marec", "apríl", "máj", "jún", "júl", "august", "september", "október", "november", "december")
PLACES = {"snv": "SNV", "pp": "PP", "dev": "vývoj"}
PURPOSES = {
    "deploy_check": "kontrola po vydaní", "check": "kontrola po vydaní", "canary": "kontrola po vydaní", "probe": "kontrola po vydaní",
    "trial": "skúšky pri vývoji", "ai_trial": "skúšky pri vývoji", "model_trial": "skúšky pri vývoji", "chat": "pomocník obsluhy", "assistant": "pomocník v Odoo",
    "listening": "živý prepis", "study-audio": "čítanie nahlas", "bible_place_article": "články o miestach v Biblii",
    "bible_thing_article": "články o veciach v Biblii", "bible_thing_photos": "obrázky k veciam v Biblii", "bible_person": "postavy v Biblii",
    "bible_place_captions": "popisy obrázkov", "bible_era_scene": "mapy a obdobia", "song_translation": "preklady piesní",
    "song_metadata": "názvy a autori piesní", "lyrics_cleanup": "čistenie textov", "delivery_note": "dodacie listy z fotky",
    "title_check": "kontrola názvov vysielaní", "passage_draft": "návrhy k piesňam", "song_dynamics": "návrhy k piesňam"}
NO_PURPOSE, DICTATION, MEETINGS = "účel neoznačený", "diktovanie", "prepis porád"
OURS = {*PURPOSES.values(), NO_PURPOSE, DICTATION, MEETINGS}         # words of this file: what else a project sends is not for a public ticket
# What Soniox counted before TAGGED carries no tag: only presenter read aloud and transcribed live with the key of that time.
TAGGED = "2026-12-30"
OLD = {"tts-rt": ("presenter", "čítanie nahlas", ""), "stt-rt": ("presenter", "živý prepis", "")}
Row = collections.namedtuple("Row", "day project purpose calls usd")          # day: "2027-01-01", or None for a deleted project
STYLE = """:root{color-scheme:dark}body{margin:0;background:#16181c;color:#d6d9de;font:15px/1.5 system-ui,sans-serif}
main{max-width:46rem;margin:0 auto;padding:1.5rem 1rem 3rem}h1{font-size:1.25rem;font-weight:600;margin:0}
h2{font-size:1rem;font-weight:600;margin:2.4rem 0 .6rem}.when,.part td,.item p{color:#8f959e}
.now{font-size:1.9rem;font-weight:600;margin:1.1rem 0 .3rem}.now small{font-size:1rem;font-weight:400;color:#8f959e}
.bar{height:6px;border-radius:3px;background:#2a2e35;overflow:hidden}.bar i{display:block;height:100%;background:#5b8def}.over .bar i{background:#e0575f}
.left{color:#8f959e;margin:.7rem 0 0}.left b{color:#d6d9de;font-weight:600}.red{color:#ff8f99}
table{width:100%;border-collapse:collapse}td,th{padding:.3rem 0;text-align:left;vertical-align:top}th{color:#8f959e;font-weight:400}
td+td,th+th{text-align:right;white-space:nowrap;padding-left:1rem;font-variant-numeric:tabular-nums}
.sum td{border-top:1px solid #2a2e35;padding-top:.55rem;font-weight:600}.part td{padding:.05rem 0 .05rem 1rem;font-size:.9rem;line-height:1.35}.part:has(+.sum) td{padding-bottom:.5rem}
.item{border-top:1px solid #2a2e35;padding:.55rem 0}.item b{display:flex;justify-content:space-between;gap:1rem;font-weight:600}.item p{margin:.1rem 0 0}.item p+p{color:#b9bec6}"""


def usd(amount):
    return "0" if amount == 0 else "< 0,01" if 0 < amount < 0.005 else ("%.2f" % amount).replace(".", ",")


def budget_usd(amount):
    return "%d" % amount if amount == int(amount) else usd(amount)


def of_key(name, purpose):
    """(project, purpose, place) of an OpenRouter key, which is named after both: presenter-snv, odoo-ai-miva."""
    first, _, last = (name or "zmazaný kľúč").rpartition("-")
    if first in ("odoo", "odoo-ai"):
        return "odoo", purpose, last
    return (first, purpose, PLACES[last]) if last in PLACES else (name or "zmazaný kľúč", purpose, "")


def of_tag(tag, kind, day=None):
    """(project, purpose, place) of a Soniox request; ``day`` None is a project deleted since, all of them older than TAGGED."""
    words = tag.split()
    if tag == "no tag":
        return OLD.get(kind, ("prepisy nahrávok", "", "")) if (day or "") < TAGGED else ("neoznačené volania", kind, "")
    if tag == "airuleset-webterm":
        return "airuleset", DICTATION, ""
    if words[0] == "meeting-analysis" and len(words) > 1:
        return re.sub(r"^david\d+$", "odoo", words[1]), MEETINGS, ""
    place = words[1] in PLACES if len(words) > 1 else False
    return words[0], " ".join(words[2 if place else 1:]), PLACES[words[1]] if place else ""


def label(purpose, place):
    return " · ".join(x for x in (PURPOSES.get(purpose, purpose) or NO_PURPOSE, place) if x)


def rows(start, end, router, org):
    """Every Row between the two, 31 days at most."""
    sums = {}

    def add(day, whose, calls, cost):
        project, purpose, place = whose
        row = sums.setdefault((day, project, label(purpose, place)), [0, 0.0])
        row[0] += calls
        row[1] += cost
    for r in ai.spend(router, ["api_key_id", "external_user", "date"], 0, end, start=start):
        add(r["date"][:10], of_key(r["api_key_id"], r["external_user"]), r["request_count"], r["total_usage"])
    readers = ai.readers(org)
    for _id, _name, key in readers:
        for call in ai.soniox_log(functools.partial(ai.soniox_get, key), start, end):
            add(call["start_time"][:10], of_tag(ai._tag(call), ai._kind(call["model"]), call["start_time"][:10]), 1, float(call["cost_usd"] or 0))
    for _name, kind, calls, cost in ai.soniox_gone(org, start, end, [i for i, _n, _k in readers]):
        add(None, of_tag("no tag", kind), calls, cost)
    return [Row(*key, *value) for key, value in sums.items()]


def month_of(now, back=0):
    """The first moment of the month ``back`` months ago, as the services count: in UTC."""
    n = now.year * 12 + now.month - 1 - back
    return dt.datetime(n // 12, n % 12 + 1, 1, tzinfo=dt.timezone.utc)


def months(now, router, org, back=5):
    """[(first day, USD at OpenRouter, USD at Soniox)], the newest first."""
    start, sums = month_of(now, back), {}
    for r in ai.spend(router, ["month"], 0, now, start=start):
        sums.setdefault(r["date"][:7], [0.0, 0.0])[0] += r["total_usage"]
    total = org("/usage/summary?" + urllib.parse.urlencode(ai._span(start, now)))["total"]
    for day, cost in zip(total["days"], total["cost_usd"]):
        sums.setdefault(day[:7], [0.0, 0.0])[1] += float(cost)
    firsts = [month_of(now, i) for i in range(back + 1)]
    return [(first, *sums.get(first.strftime("%Y-%m"), (0.0, 0.0))) for first in firsts]


def by_project(now_rows, before_rows, known=({}, {})):
    """[(project, USD now, USD before, [(what for, USD now, USD before)])], the dearest of both months first; less than a cent is left out."""
    parts = {}
    for i, some in enumerate((now_rows, before_rows)):
        for r in some:
            parts.setdefault(r.project, {}).setdefault(r.purpose, [0.0, 0.0])[i] += r.usd
        for project, lines in known[i].items():
            for line, split in lines.items():
                mine = parts.get(project, {})
                for what, cost in split if line in mine else ():
                    cost = min(cost, mine[line][i])
                    mine[line][i] -= cost
                    mine.setdefault(what, [0.0, 0.0])[i] += cost
    table = [(project, sum(v[0] for v in what.values()), sum(v[1] for v in what.values()), sorted(((w, *v) for w, v in what.items() if max(v) >= 0.005), key=lambda p: (-p[1], -p[2])))
             for project, what in parts.items()]
    return sorted((r for r in table if max(r[1], r[2]) >= 0.005), key=lambda r: -max(r[1], r[2]))


def _public(row):
    """What the calls of a row were for, in words of this file only: the ticket is public, and the word comes from the project."""
    what, _, place = row.purpose.partition(" · ")
    return " · ".join(x for x in (what if what in OURS else "another purpose, see the page", place if re.fullmatch(r"[\w-]*", place) else "") if x)


def cases(now_rows, before_rows, budgets, now):
    """[(title, body)] of what stands out: much money in one day, or more in a month than its budget. The month before counts two days longer."""
    groups, recent = {}, (now - dt.timedelta(days=2)).strftime("%Y-%m-%d")
    for first, some in ((month_of(now), now_rows), (month_of(now, 1), before_rows)):
        for r in some:
            if r.day and r.day >= recent:
                groups.setdefault((r.project, "on " + r.day), []).append(r)
            if first == month_of(now) or now.day <= 2:
                groups.setdefault((r.project, "in " + first.strftime("%Y-%m")), []).append(r)
    found = []
    for (project, when), some in sorted(groups.items()):
        cost, limit = sum(r.usd for r in some), DAY_LIMIT if when.startswith("on ") else budgets.get(project, NO_BUDGET)
        if cost > limit:
            name = project if re.fullmatch(r"[a-z0-9-]+|prepisy nahrávok|neoznačené volania|zmazaný kľúč", project) else "an unknown project"
            lines = "\n".join("- %.2f USD, %d calls: %s" % (r.usd, r.calls, _public(r)) for r in sorted(some, key=lambda r: -r.usd)[:12])
            found.append(("AI costs: %s %s" % (name, when), "%.2f USD, and %.2f is the limit%s.\n\n%s\n\nFor airuleset (#1658): find out why, whether it was needed and whether "
                          "it can be cheaper, and settle it with the project. The sum follows the daily reading; the ticket is closed by hand and does not come back." % (
                              cost, limit, "" if when.startswith("on ") or project in budgets else " of a project without a budget", lines)))
    return found


def near(keys, now):
    """[(title, body)] of the keys that have used most of their limit, so before their application stands without an answer, and of those that are used up."""
    found = []
    for k in keys:
        limit, left = k["limit"], k.get("limit_remaining")
        if k["disabled"] or not limit or left is None or limit - left < NEAR_LIMIT * limit:
            continue
        name = k["name"] if re.fullmatch(r"[a-z0-9-]+", k["name"]) else "with an unknown name"
        found.append(("AI costs: the key %s %s its limit of %.2f in %s" % (name, "is close to" if left > 0 else "has used up", limit, now.strftime("%Y-%m")),
                      "%.2f of %.2f USD are used (%s)%s.\n\nFor airuleset (#1658): find out what the money went on (`python3 cli_ai_costs.py text`) and settle it "
                      "with the project. The limit is the owner's budget: only he raises it, with the reason in hand, and airuleset tells him when an application "
                      "stands because of it. The ticket is closed by hand; the same one does not come back this month." % (
                          limit - left, limit, k["limit_reset"] or "for good", "" if left > 0 else ", and OpenRouter refuses its calls until the limit starts anew")))
    return found


def tell(found, gh):
    """One ticket per case: as long as it is open it says how it is now; one that was closed is not opened again."""
    from watchdog import disk_guard_exhausted as tickets
    told = json.loads(TOLD.read_text()) if TOLD.exists() else []
    for title, body in found:
        if title in told and not tickets._open_ticket(gh, title)[0]:
            continue
        ai.ticket(gh, title, body)
        if title not in told:
            told.append(title)
            ai._write(str(TOLD), told)


def known_of(known, now):
    return [known.get(month_of(now, back).strftime("%Y-%m"), {}) for back in (0, 1)]


def render(now_rows, before_rows, sums, budgets, review, left, now, known=({}, {})):
    e = html.escape
    when, this, before = now.astimezone(ZoneInfo("Europe/Bratislava")), month_of(now), month_of(now, 1)
    spent, budget = sum(r.usd for r in now_rows), sum(budgets.values())

    def name(first):
        return MONTHS[first.month - 1]

    def table(head, lines):
        return "<table><tr>%s</tr>\n%s\n</table>" % ("".join("<th>%s</th>" % h for h in head), "\n".join(lines))

    def line(kind, *cells):
        return '<tr class="%s">%s</tr>' % (kind, "".join("<td>%s</td>" % c for c in cells))

    def project(title, now_usd, before_usd, parts):
        mine = budgets.get(title)
        paid = '<span class="red">%s</span>' % usd(now_usd) if now_usd > budgets.get(title, NO_BUDGET) else e(usd(now_usd))
        yield line("sum", e(title), paid, "–" if mine is None else budget_usd(mine), e(usd(before_usd)))
        for what, a, b in parts:
            yield line("part", e(what), e(usd(a)) if a else "", "", e(usd(b)) if b else "")
    items = "".join('<div class="item"><b><span>%s</span><span>%s USD</span></b><p>%s</p><p>%s</p></div>' % (
        e(i["what"]), usd(i["usd"]), e(i["why"]), e(i["then"])) for i in review.get("items", ()))
    return """<!DOCTYPE html>
<html lang="sk"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Náklady AI</title><style>%s</style></head>
<body><main><h1>Náklady AI</h1><div class="when">stav %d. %d. %s</div>
<div class="%s"><div class="now">%s USD <small>%s, rozpočet %s USD</small></div><div class="bar"><i style="width:%d%%"></i></div></div>
<div class="left">Kredit: %s</div>
%s<h2>Podľa projektov, v USD</h2>
%s
<h2>Po mesiacoch, v USD</h2>
%s
</main></body></html>
""" % (STYLE, when.day, when.month, when.strftime("%Y %H:%M"), "over" if spent > budget else "", usd(spent), name(this), budget_usd(budget),
       min(100, 100 * spent / budget) if budget else 100 * (spent > 0),
       ", ".join("%s <b>%s USD</b>" % (e(service), usd(amount)) for service, amount in left.items()),
       "<h2>Posledný rozbor, %s</h2>\n<div class=\"when\">%s, spolu %s USD</div>\n%s\n" % (e(review["when"]), e(review["span"]), usd(review["total"]), items) if items else "",
       table(("projekt", name(this), "rozpočet", name(before)), [ln for p in by_project(now_rows, before_rows, known) for ln in project(*p)]),
       table(("mesiac", "OpenRouter", "Soniox", "spolu"), [line("sum", "%s %d" % (name(first), first.year), e(usd(a)), e(usd(b)), e(usd(a + b))) for first, a, b in sums]))


def text(now_rows, before_rows, known=({}, {})):
    lines = ["%-34s %9s %9s" % ("USD", "month", "before")]
    for project, now_usd, before_usd, parts in by_project(now_rows, before_rows, known):
        lines.append("%-34s %9.2f %9.2f" % (project, now_usd, before_usd))
        lines += ["  %-32s %9.2f %9.2f" % p for p in parts]
    return "\n".join(lines)


def _private(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _both(now):
    return rows(month_of(now), now, ai.router, ai.soniox_org), rows(month_of(now, 1), month_of(now), ai.router, ai.soniox_org)


def _make_page(now, gh):
    now_rows, before_rows = _both(now)
    budgets = _private(BUDGETS)
    try:
        left = {"OpenRouter": ai.credit(ai.router)[1], "Soniox": ai.soniox_credit(ai.soniox_org, now)[0]}
        page = render(now_rows, before_rows, months(now, ai.router, ai.soniox_org), budgets, _private(REVIEW), left, now, known_of(_private(KNOWN), now))
        tmp = PAGE.with_suffix(".new")
        tmp.write_text(page, encoding="utf-8")
        tmp.replace(PAGE)
        print("%s written, %d projects" % (PAGE, len({r.project for r in now_rows + before_rows})))
    finally:                    # a slip in the review must not keep a project that spends too much from its ticket
        tell(cases(now_rows, before_rows, budgets, now), gh)


def main(argv=None, gh=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv not in ([], ["text"]):
        print(__doc__)
        return 2
    now = dt.datetime.now(dt.timezone.utc)
    if argv:
        print(text(*_both(now), known_of(_private(KNOWN), now)))
        return 0
    if gh is None:
        from watchdog.disk_guard_exhausted import default_gh as gh
    failed = []
    for step in (lambda: tell(near(ai.keys(ai.router), now), gh), lambda: _make_page(now, gh)):
        try:                    # neither waits for the other: the keys need nothing of Soniox
            step()
        except Exception as exc:  # noqa: BLE001 -- raised below
            failed.append(exc)
    if failed and PAGE.exists():    # the watchdog goes by the page's age, a day: what failed is due again in an hour
        due = min(PAGE.stat().st_mtime, now.timestamp() - 23 * 3600)
        os.utime(PAGE, (due, due))
    for exc in failed[1:]:
        print("also failed: %s" % exc, file=sys.stderr)
    if failed:
        raise failed[0]
    return 0


if __name__ == "__main__":
    sys.exit(main())
