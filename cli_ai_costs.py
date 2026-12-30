"""What the AI services cost by program, one page for the owner (#1578): ``/naklady`` of his web terminal, behind its login.

    python3 cli_ai_costs.py         # reads OpenRouter and Soniox and writes the page; the watchdog does it once a day

OpenRouter counts per key, and each key is named by its program. Soniox counts per project of the owner; the program and
the purpose are in the tag of each request ("presenter snv study-audio").
"""
import datetime as dt
import html
import re
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

import cli_ai_keys as ai

PAGE = Path.home() / ".claude/webterm-zbynek-dash/naklady.html"        # cli_webterm_gateway.COSTS_FILE in the folder of that dashboard
DAYS = 30
KINDS = {"stt-rt": "živý prepis", "stt-async": "prepis nahrávok", "tts-rt": "čítanie nahlas"}
OWN = {"airuleset-webterm": ("airuleset", "diktovanie"), "no tag": ("bez mena", "")}
STYLE = """:root{color-scheme:dark}body{margin:0;background:#16181c;color:#d6d9de;font:15px/1.5 system-ui,sans-serif}
main{max-width:46rem;margin:0 auto;padding:1.5rem 1rem 3rem}h1{font-size:1.25rem;font-weight:600;margin:0}
h2{font-size:1rem;font-weight:600;margin:2.2rem 0 .4rem}.when,.part td{color:#8f959e}.left{display:flex;gap:2.5rem;margin:1.2rem 0 1.6rem}
.left b{display:block;font-size:1.35rem;font-weight:600;color:#d6d9de}.left div{color:#8f959e}
table{width:100%;border-collapse:collapse}td,th{padding:.3rem 0;text-align:left;vertical-align:top}th{color:#8f959e;font-weight:400}
td+td,th+th{text-align:right;white-space:nowrap;padding-left:1rem;font-variant-numeric:tabular-nums}
.sum td{border-top:1px solid #2a2e35;padding-top:.55rem;font-weight:600}.part td{padding:.05rem 0 .05rem 1rem;font-size:.9rem}.part:has(+.sum) td{padding-bottom:.5rem}"""


def usd(amount):
    return "< 0,01" if 0 < amount < 0.005 else ("%.2f" % amount).replace(".", ",")


def whose(tag):
    """(program, purpose) of a Soniox tag."""
    words = tag.split()
    if tag in OWN:
        return OWN[tag]
    if len(words) > 1 and words[0] == "meeting-analysis":
        return words[1], "prepis porád"
    place = 2 if len(words) > 1 and words[1] in ("snv", "pp", "dev") else 1
    return "-".join(words[:place]), " ".join(words[place:])


def by_program(router, soniox):
    """[(program, calls, USD, [(what, calls, USD)])], the dearest first."""
    parts = {}

    def add(program, what, calls, cost):
        n, total = parts.setdefault(program, {}).get(what, (0, 0.0))
        parts[program][what] = (n + calls, total + cost)
    for r in router:                       # without a name: a key that was deleted
        model = re.sub(r"-\d{8}$", "", (r["model"] or "?").split("/")[-1])
        add(r["api_key_id"] or "bez mena", "OpenRouter · " + model, r["request_count"], r["total_usage"])
    for _project, tag, kind, calls, cost in soniox:
        program, purpose = whose(tag)
        add(program, " · ".join(x for x in ("Soniox", KINDS.get(kind, kind), purpose) if x), calls, cost)
    rows = [(program, sum(n for n, _c in some.values()), sum(c for _n, c in some.values()), sorted(((w, n, c) for w, (n, c) in some.items()), key=lambda p: -p[2]))
            for program, some in parts.items()]
    return sorted(rows, key=lambda r: -r[2])


def by_project(soniox):
    """The sums of Soniox's own projects, as its console shows them."""
    sums = {}
    for project, _tag, _kind, calls, cost in soniox:
        n, total = sums.get(project, (0, 0.0))
        sums[project] = (n + calls, total + cost)
    return sorted(((p, n, total) for p, (n, total) in sums.items()), key=lambda r: -r[2])


def render(router, soniox, left, now):
    def row(kind, name, calls, cost):
        return '<tr class="%s"><td>%s</td><td>%s</td><td>%s</td></tr>' % (kind, html.escape(name), format(calls, ",").replace(",", " "), html.escape(usd(cost)))

    def table(first, rows):
        return "<table><tr><th>%s</th><th>volaní</th><th>USD</th></tr>\n%s\n</table>" % (first, "\n".join(rows))
    programs = by_program(router, soniox)
    lines = [ln for name, calls, cost, parts in programs for ln in [row("sum", name, calls, cost)] + [row("part", *p) for p in parts]]
    lines.append(row("sum", "spolu", sum(p[1] for p in programs), sum(p[2] for p in programs)))
    when = now.astimezone(ZoneInfo("Europe/Bratislava"))
    return """<!DOCTYPE html>
<html lang="sk"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Náklady AI</title><style>%s</style></head>
<body><main><h1>Náklady AI</h1><div class="when">posledných %d dní, stav %d. %d. %s</div>
<div class="left">%s</div>
%s
<h2>Soniox podľa projektov</h2>
%s
</main></body></html>
""" % (STYLE, DAYS, when.day, when.month, when.strftime("%Y %H:%M"),
       "".join("<div>%s ostáva<b>%s USD</b></div>" % (html.escape(name), usd(amount)) for name, amount in left.items()),
       table("program", lines), table("projekt", [row("sum", *r) for r in by_project(soniox)]))


def main():
    now = dt.datetime.now(dt.timezone.utc)
    router = ai.spend(ai.router, ["api_key_id", "model"], DAYS, now)
    left = {"OpenRouter": ai.credit(ai.router)[1], "Soniox": ai.soniox_credit(ai.soniox_org, now)[0]}
    text = render(router, ai.soniox_all(ai.soniox_org, DAYS, now), left, now)
    tmp = PAGE.with_suffix(".new")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(PAGE)
    print("%s written, %d programs" % (PAGE, text.count('class="sum"')))
    return 0


if __name__ == "__main__":
    sys.exit(main())
