#!/usr/bin/env python3
"""What airuleset ships is used, or it goes (#1585, the owner's rule of 26.12.2026).

``python3 cli_usage.py`` on the controller counts on every account what was used in the last 90 days
(``cli_usage_scan.py``) and names the skills, companion texts, rules, agents, hooks and subcommands nobody used.
``--ticket`` puts them on the one open airuleset ticket; the watchdog starts it once a month and when the managed
model changes (job 43). The same ticket names what projects added to their own ``.claude/`` (#874), memory files with
credentials and, after a new model, the projects that have not been through ``/sota-upgrade`` with it (#1584). Not counted:
modules and mods, which every session loads.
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
RESULT = "~/.claude/usage.json"         # the last review that reached its ticket; private: what the public ticket only counts is here
TITLE = "What airuleset ships and nobody used"
DAYS = 90
KEPT_DAYS = 183                         # then the reason is read again
ACTIVE_DAYS = 30
LATE = 100                              # a hook that hit its time limit so often in DAYS is worth a line
FOLDERS = ("skills", "rules", "agents", "hooks")
# Unused and staying: {"kind:name": (day, why)}. A guard against what cannot be undone, or work a session never shows.
KEPT = {
    "command:disk-guard-root": ("2026-12-26", "the root timer of every box starts it, no session does"),
    "command:key-rotation": ("2026-12-26", "exchanges the push key on all accounts after a leak, which nobody plans"),
    "command:spec-change": ("2026-12-26", "the only way to record a decided deviation from a spec, and gates/spec.py sends people there"),
    "hook:block-discuss-archive": ("2026-12-26", "guards against a rare, serious mistake and costs nothing while its word does not occur"),
    "hook:block-discuss-thread-name": ("2026-12-26", "guards against a rare, serious mistake and costs nothing while its word does not occur"),
    "hook:block-stream-direct-pr-merge": ("2026-12-26", "guards against a rare, serious mistake and costs nothing while its word does not occur"),
    "hook:clear-question-dedup": ("2026-12-26", "forgets the questions already asked when a person types, and prints nothing"),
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
    out = {"command:" + c for c in re.findall(r'"([a-z-]+)": cmd_', program)}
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
    """({"used", "projects", "credentials"}, accounts read, accounts not read). One account at a time on a box, the boxes side by side."""
    import cli_remote
    source = (REPO / "cli_usage_scan.py").read_text(encoding="utf-8")
    boxes = defaultdict(list)
    boxes[""].append(("controller", ["nice", "-n", "15", sys.executable, "-", str(DAYS)]))
    for h in hosts:
        try:
            prefix, _why = cli_remote._ssh_prefix(h, False)
        except OSError as e:            # the shared password file is unusable: that account is silent, not the whole look
            print("%s: %r" % (h["name"], e), file=sys.stderr)
            prefix = ["false"]
        boxes[h["host"]].append((h["name"], prefix + ["-o", "ConnectTimeout=15", "%s@%s" % (h.get("user", "newlevel"), h["host"]), "nice -n 15 python3 - %d" % DAYS]))

    def box(accounts):
        answers = []
        for name, argv in accounts:
            answer, why = None, ""
            try:
                r = run(argv, input=source, capture_output=True, text=True, errors="replace", timeout=1500)
                why = "rc=%s %s" % (r.returncode, (r.stderr or "").strip()[-300:])
                answer = json.loads(r.stdout) if r.returncode == 0 else None
            except (OSError, ValueError, subprocess.SubprocessError) as e:
                why += " %r" % e
            if answer and answer["broken"] > answer["files"]:
                answer = None
            if answer is None:          # the journal of the unit is where the ticket sends the reader
                print("%s gave no answer: %s" % (name, why), file=sys.stderr)
            answers.append((name, answer))
        return answers
    with ThreadPoolExecutor(len(boxes)) as at_once:
        answers = [a for many in at_once.map(box, boxes.values()) for a in many]
    used, projects, credentials = {}, {}, []
    for account, answer in answers:
        credentials += ["%s: %s" % (account, c) for c in (answer or {}).get("credentials", [])]
        for part, (count, last) in (answer or {}).get("used", {}).items():
            had = used.get(part, (0, ""))
            used[part] = (had[0] + count, max(had[1], last))
        for p in (answer or {}).get("projects", []):
            had = projects.setdefault(p["project"], {"last": "", "own": {}})
            had["last"] = max(had["last"], p["last"])
            had["own"].update(p["own"])
    silent = sorted(name for name, answer in answers if answer is None)
    if len(silent) * 4 > len(answers):
        raise RuntimeError("%d of %d accounts gave no answer: %s" % (len(silent), len(answers), ", ".join(silent)))
    return {"used": used, "projects": projects, "credentials": credentials}, len(answers) - len(silent), silent


def _name(path):
    return path.split("/")[-2] if path.endswith("/SKILL.md") else Path(path).stem


def public_names():
    rows = json.loads((REPO / "projects-registry.json").read_text(encoding="utf-8"))
    return {r["name"] for r in rows} | {r["github_repo"].split("/")[-1] for r in rows if r.get("github_repo")}


def additions(projects, reviewed, now, public):
    """The lines about what projects added to their own ``.claude/`` and nobody ``reviewed`` yet. A project outside the public registry is only counted."""
    ours = {p.split(":")[1] for p in now if p.startswith(("skill:", "agent:"))} | BUILT_IN
    rules, out, hidden = {p.split(":")[1] for p in now if p.startswith("rule:")}, [], 0
    for project, p in sorted(projects.items()):
        fresh = [f for f in p["own"] if f not in reviewed.get(project, ())]
        if fresh and project not in public:
            hidden += 1
        elif fresh:
            kinds = Counter({"commands": "command", "skills": "skill", "hooks": "hook", "rules": "rule"}.get((f + "//").split("/")[1], "setting or import") for f in fresh)
            same = sorted("`%s`" % f for f in fresh if _name(f) in (rules if f.startswith(".claude/rules/") else ours if f.startswith((".claude/commands/", ".claude/skills/")) else ()))
            out.append("- [ ] %s: %s%s" % (project, ", ".join("%d %s" % (n, k) for k, n in sorted(kinds.items())),
                                           "; the name of one of ours or of Claude Code: %s" % ", ".join(same) if same else ""))
    return out + (["- [ ] %d more, not public" % hidden] if hidden else [])


def upgraded(gh, model):
    """The projects whose ``/sota-upgrade`` with ``model`` has reported back."""
    rc, out = gh(["issue", "list", "-R", "zbynekdrlik/airuleset", "--state", "all", "--limit", "500", "--search", 'in:title "sota-upgrade:"', "--json", "title"])
    if rc != 0:
        raise RuntimeError("gh issue list failed: %s" % out[-200:])
    titles = (re.match(r"sota-upgrade: (?:[\w.-]+/)?([\w.-]+), ([^\s,\[]+)", row["title"]) for row in json.loads(out))
    return {m[1] for m in titles if m and m[2] == model}


def body(idle, late, own, credentials, due, model, accounts, silent, today):
    """The text of the ticket, or None when there is nothing to do."""
    out = []
    if idle:
        out += ["", "## Nobody used", "", "Find out why, then remove it, merge it or mend it. One that has to stay gets its reason in `cli_usage.KEPT`.", ""]
        out += ["- [ ] %s `%s`%s" % (*part.split(":"), ", last used %s" % last if last else "") for part, last in idle]
    if late:
        out += ["", "## Hooks that ran into their time limit", "", "A guard that is cut off guards nothing. Make it faster before you give it more time.", ""]
        out += ["- [ ] `%s`: %d times" % (name, count) for name, count in late]
    if own:
        out += ["", "## Projects added to their own `.claude/`", "",
                "Read each one: a copy of ours goes, a rule against ours goes, a name that hides another command changes, what others need too moves here.", ""] + own
    if credentials:
        out += ["", "## Memory", "", "- [ ] %d memory files hold what looks like a credential: it moves to the key store of its account" % credentials]
    if model:
        out += ["", "## The managed model is now %s" % model, "", "- [ ] go through our rules, skills, agents and the messages of hooks with the `prompt-audit` of the `claude-api` skill",
                "- [ ] read the list of Claude Code's own commands again (`cli_usage.BUILT_IN`)"]
        if due:
            out += ["- [ ] offer the owner `/sota-upgrade`, one project at a time. Worked on in the last %d days and not yet through it: %s" % (ACTIVE_DAYS, due)]
    if not out:
        return None
    head = "The monthly look at what airuleset ships (#1585): %d.%d.%d, the last %d days on %d accounts. The next one replaces this text. What it only counts is listed in `%s` on the controller." % (
        today.day, today.month, today.year, DAYS, accounts, RESULT)
    return "\n".join([head] + (["Not read, so a part used only there looks unused: %s." % ", ".join(silent)] if silent else []) + out)


def last_review():
    """What the last review wrote. A file that is missing or damaged is no review, so the next one is due."""
    try:
        with open(os.path.expanduser(RESULT), encoding="utf-8") as fh:
            last = json.load(fh)
    except (OSError, ValueError):
        return {}
    return last if isinstance(last, dict) and isinstance(last.get("when"), (int, float)) else {}


def ticked(gh, number, text):
    """``text`` with the boxes ticked that are ticked on the open ticket ``number``: what is done stays done until the ticket closes."""
    rc, out = gh(["issue", "view", str(number), "-R", "zbynekdrlik/airuleset", "--json", "body"])
    if rc != 0:
        raise RuntimeError("gh issue view %s failed: %s" % (number, out[-200:]))
    done = [line[6:] for line in json.loads(out)["body"].splitlines() if line.startswith("- [x] ")]
    lines = [(line, next((d for d in done if line.startswith("- [ ] ") and d.startswith(line[6:])), None)) for line in text.splitlines()]
    return "\n".join("- [x] " + d if d else line for line, d in lines)


def managed_model():
    import model_lineup
    return model_lineup.MANAGED_MODEL.split("[")[0]


def review(gh, hosts, now, file_it, run=subprocess.run):
    from cli_ai_keys import _write, ticket
    from watchdog import disk_guard_exhausted as tickets
    today, model, last, public = dt.date.fromtimestamp(now), managed_model(), last_review(), public_names()
    there, then = shipped()
    seen, accounts, silent = collect(hosts, run)
    still_open, listed = tickets._open_ticket(gh, TITLE)
    if not listed:
        raise RuntimeError("gh issue list failed for %r" % TITLE)
    # What stood on a ticket that is closed was read; what stands on an open one stays on it.
    reviewed = last.get("reviewed", {}) if still_open else {p: sorted(v["own"]) for p, v in last.get("projects", {}).items()}
    new_model, due = last.get("model") != model or bool(still_open and last.get("new_model")), ""
    if new_model:
        first = (today - dt.timedelta(ACTIVE_DAYS)).isoformat()
        waiting = {p for p, v in seen["projects"].items() if v["last"] >= first} - upgraded(gh, model)
        due = ", ".join(sorted(waiting & public) + (["%d more, not public" % len(waiting - public)] if waiting - public else []))
    late = sorted((p[5:], c) for p, (c, _last) in seen["used"].items() if p.startswith("late:") and c >= LATE)
    text = body(unused(there, then, seen["used"], today), late, additions(seen["projects"], reviewed, there, public), len(seen["credentials"]),
                due, new_model and model, accounts, silent, today)
    if not file_it:
        return text or "Everything airuleset ships was used."
    if text and still_open:
        text = ticked(gh, still_open, text)
    said = ticket(gh, TITLE, text)
    # Last: its age tells the watchdog when a review reached the ticket.
    _write(RESULT, {"when": now, "model": model, "new_model": new_model, "reviewed": reviewed, "silent": silent, **seen})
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
