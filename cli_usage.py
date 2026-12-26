#!/usr/bin/env python3
"""What airuleset ships is used, or it goes (#1585, the owner's rule of 26.12.2026).

``python3 cli_usage.py`` on the controller counts on every account what was used in the last 90 days
(``cli_usage_scan.py``) and names the skills, companion texts, rules, agents, hooks and subcommands nobody used.
``--ticket`` puts them on the one open airuleset ticket; the watchdog starts it once a month and when the managed
model changes (job 43). The same ticket names what projects added to their own ``.claude/`` (#874) and, after a new
model, the projects that have not been through ``/sota-upgrade`` with it (#1584). Modules are not counted: they load always.
"""
import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parent
RESULT = "~/.claude/usage.json"         # the last review that reached its ticket: {"when", "model", "used", "projects", "silent"}
TITLE = "What airuleset ships and nobody used"
DAYS = 90
KEPT_DAYS = 183                         # then the reason is read again
ACTIVE_DAYS = 30
FOLDERS = ("skills", "rules", "agents", "hooks")
# Unused and staying: {"kind:name": (day, why)}. A guard against what cannot be undone, or work a session never shows.
KEPT = {
    "command:disk-guard-root": ("2026-12-26", "the root timer of every box starts it, no session does"),
    "command:key-rotation": ("2026-12-26", "exchanges the push key on all accounts after a leak, which nobody plans"),
    "hook:notify-discord": ("2026-12-26", "sends the message about finished work and prints nothing"),
    "hook:notify-discord-send": ("2026-12-26", "the two notify-discord hooks start it, never a session"),
    "hook:post-record-design-comment": ("2026-12-26", "writes the marker block-commit-without-design reads, and prints nothing"),
    "hook:post-record-subagent-bg-launch": ("2026-12-26", "writes the list subagent-stop-check-bg-work reads, and prints nothing"),
}
# Commands of Claude Code itself (v2.1.268, with aliases): a project's own command of the same name hides it.
BUILT_IN = frozenset("""add-dir advisor agents allowed-tools background bashes bg branch bug checkpoint clear compact config context
continue copy cost diff effort exit export fast feedback focus fork goal help hooks ide import init insights install keybindings
list-agents login logout loops marketplace mcp memory mobile model name peers permissions plan plugin plugins privacy-settings quit
rc recap remote remote-control rename restart resume review rewind session settings share skill-doctor skills stats status stop
tasks teleport terminal-setup theme undo update upgrade usage version voice workflows""".split())


def parts(files, program):
    """{"kind:name"} of everything shipped, from the file names and the text of airuleset.py of one state of the repository."""
    out = {"command:" + c for c in re.findall(r'^    "([a-z-]+)": cmd_', program, re.M)}
    for name in files:
        m = re.fullmatch(r"(skill|rule|agent|hook)s/([\w-]+)(/.+|\.md|\.sh)", name)
        if m and not (m[1] == "hook" and m[2].startswith("lib")):
            out.add("%s:%s" % (m[1], m[2]))
    return out


def _git(*args):
    return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True, check=True, timeout=60).stdout


def shipped():
    """(parts now, parts ``DAYS`` ago): one that is younger has not had its time yet."""
    then = _git("rev-list", "-1", "--before=%d.days" % DAYS, "HEAD").strip()
    if not then:
        raise RuntimeError("this checkout has no commit older than %d days" % DAYS)
    return tuple(parts(_git("ls-tree", "-r", "--name-only", c, "--", *FOLDERS).splitlines(), _git("show", c + ":airuleset.py")) for c in ("HEAD", then))


def unused(now, then, used, today, kept=None):
    """[(part, the last day it was used or "")] of what nobody used."""
    out = []
    for part in sorted(now & then):
        count, last = used.get(part, (0, ""))
        day, _why = (KEPT if kept is None else kept).get(part, ("", ""))
        if not count and not (day and (today - dt.date.fromisoformat(day)).days < KEPT_DAYS):
            out.append((part, last))
    return out


def collect(hosts, run=subprocess.run):
    """(used, projects, accounts read, accounts not read). One account at a time on a box, the boxes side by side."""
    import cli_remote
    source = (REPO / "cli_usage_scan.py").read_text(encoding="utf-8")
    boxes = defaultdict(list)
    boxes[""].append(("controller", ["nice", "-n", "15", sys.executable, "-", str(DAYS)]))
    for h in hosts:
        prefix, why = cli_remote._ssh_prefix(h, False)
        argv = prefix and prefix + ["-o", "ConnectTimeout=15", "%s@%s" % (h.get("user", "newlevel"), h["host"]), "nice -n 15 python3 - %d" % DAYS]
        boxes[h["host"]].append((h["name"], argv or ["false", str(why)]))

    def box(accounts):
        answers = []
        for name, argv in accounts:
            try:
                r = run(argv, input=source, capture_output=True, text=True, errors="replace", timeout=1500)
                answers.append((name, json.loads(r.stdout) if r.returncode == 0 else None))
            except (OSError, ValueError, subprocess.SubprocessError):
                answers.append((name, None))
        return answers
    with ThreadPoolExecutor(len(boxes)) as at_once:
        answers = [a for many in at_once.map(box, boxes.values()) for a in many]
    used, projects = {}, {}
    for _name, answer in answers:
        for part, (count, last) in (answer or {}).get("used", {}).items():
            had = used.get(part, (0, ""))
            used[part] = (had[0] + count, max(had[1], last))
        for p in (answer or {}).get("projects", []):
            had = projects.setdefault(p["project"], {"last": "", "own": {}})
            had["last"] = max(had["last"], p["last"])
            had["own"].update(p["own"])
    silent = sorted(name for name, answer in answers if answer is None)
    if len(silent) * 4 > len(answers):
        raise RuntimeError("%d of %d accounts gave no answer" % (len(silent), len(answers)))
    return used, projects, len(answers) - len(silent), silent


def _name(path):
    return path.split("/")[-2] if path.endswith("/SKILL.md") else Path(path).stem


def additions(projects, now):
    """The lines about what projects added to their own ``.claude/``. The files stay in ``RESULT``: some projects are private."""
    ours = {p.split(":")[1] for p in now if p.startswith(("skill:", "agent:"))}
    out = []
    for project, p in sorted(projects.items()):
        kinds = Counter({"commands": "command", "skills": "skill", "hooks": "hook"}.get((f + "//").split("/")[1], "setting or import") for f in p["own"])
        if not kinds:
            continue
        hides = sorted({_name(f) for f in p["own"] if f.startswith((".claude/commands/", ".claude/skills/")) and _name(f) in ours | BUILT_IN})
        out.append("- [ ] %s: %s%s" % (project, ", ".join("%d %s" % (n, k) for k, n in sorted(kinds.items())),
                                       "; hides %s" % ", ".join("`/%s`" % h for h in hides) if hides else ""))
    return out


def upgraded(gh, model):
    """The projects whose ``/sota-upgrade`` with ``model`` has reported back."""
    rc, out = gh(["issue", "list", "-R", "zbynekdrlik/airuleset", "--state", "all", "--limit", "500", "--search", 'in:title "sota-upgrade:"', "--json", "title"])
    if rc != 0:
        raise RuntimeError("gh issue list failed: %s" % out[-200:])
    return {m[1] for m in (re.match(r"sota-upgrade: ([\w.-]+), (\S+), ", row["title"]) for row in json.loads(out)) if m and m[2] == model}


def body(idle, own, due, model, accounts, silent, today):
    """The text of the ticket, or None when there is nothing to do."""
    day = "%d.%d.%d" % (today.day, today.month, today.year)
    out = []
    if idle:
        out += ["", "## Nobody used", "", "Find out why, then remove it, merge it or mend it. One that has to stay gets its reason in `cli_usage.KEPT`.", ""]
        out += ["- [ ] %s `%s`%s" % (*part.split(":"), ", last used %s" % last if last else "") for part, last in idle]
    if own:
        out += ["", "## Projects added to their own `.claude/`", "", "Read each one (`~/.claude/usage.json` on the controller has the files): a copy of ours goes, a name that hides another command changes, what others need too moves here.", ""] + own
    if model:
        out += ["", "## The managed model is now %s" % model, "", "- [ ] go through our own texts with the `prompt-audit` of the `claude-api` skill"]
        if due:
            out += ["- [ ] offer the owner `/sota-upgrade`, one project at a time. Worked on in the last %d days and not yet through it: %s" % (ACTIVE_DAYS, ", ".join(due))]
    if not out:
        return None
    head = "The monthly look at what airuleset ships (#1585): %s, the last %d days on %d accounts. The next one replaces this text." % (day, DAYS, accounts)
    return "\n".join([head] + (["Not read, so a part used only there looks unused: %s." % ", ".join(silent)] if silent else []) + out)


def last_review():
    try:
        with open(os.path.expanduser(RESULT), encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return {}


def managed_model():
    import model_lineup
    return model_lineup.MANAGED_MODEL.split("[")[0]


def review(gh, hosts, now, file_it, run=subprocess.run):
    from cli_ai_keys import _write, ticket
    today, model = dt.date.fromtimestamp(now), managed_model()
    there, then = shipped()
    used, projects, accounts, silent = collect(hosts, run)
    new_model = model if last_review().get("model") != model else ""
    first = (today - dt.timedelta(ACTIVE_DAYS)).isoformat()
    due = sorted({p for p, v in projects.items() if v["last"] >= first} - upgraded(gh, model)) if new_model else []
    text = body(unused(there, then, used, today), additions(projects, there), due, new_model, accounts, silent, today)
    if not file_it:
        return text or "Everything airuleset ships was used."
    said = ticket(gh, TITLE, text)
    _write(RESULT, {"when": now, "model": model, "used": used, "projects": projects, "silent": silent})      # last: its age tells the watchdog when a review reached the ticket
    return said


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ticket", action="store_true", help="put the result on the airuleset ticket instead of printing it")
    args = ap.parse_args(argv)
    import cli_remote
    from watchdog import disk_guard_exhausted as tickets
    print(review(tickets.default_gh, cli_remote._deployable_hosts(), time.time(), args.ticket))


if __name__ == "__main__":
    main()
