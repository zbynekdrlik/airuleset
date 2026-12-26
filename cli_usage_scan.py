"""The half of ``cli_usage.py`` that runs on every account, fed to ``python3 - <days>`` on stdin (#1585).

Reads the Claude Code sessions of the account and prints JSON: which parts of airuleset were used, how often
and on which day last, what its projects added to their own ``.claude/``, and which memory files hold what looks
like a credential. Names, counts and dates only, never a text of a session or a value. Compressed sessions count too: the disk guard packs those older than a week.
"""
import datetime as dt
import glob
import gzip
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

COMMAND = re.compile(r"python3?\s+\S*airuleset\.py[\"']?\s+([a-z][a-z-]+)")
HEREDOC = re.compile(r"<<-?\s*[\"']?(\w+)[\"']?.*?\n\s*\1\b", re.S)         # a text that names a command does not run it
OPENED = re.compile(r"/(skill|rule)s/([\w-]+)(?:/|\.md\b)")
RULE_FILE = re.compile(r"/airuleset/rules/([\w-]+)\.md$")       # Claude Code notes where the link in ~/.claude/rules leads
INJECTED = re.compile(r'<project-rule source=\\"airuleset:[^"]*\\" file=\\"(skill|rule)s/([\w-]+)')
HOOK = re.compile(r"airuleset/hooks/([\w-]+)\.(?:sh|py)")
HOOK_ERROR = re.compile(r"\s*\w+(?::\S+)? hook error: \[[^\]]{0,120}?airuleset/hooks/([\w-]+)\.(?:sh|py)")
DOOR = re.compile(r"(?:^|\]: )hooks/([\w-]+)\.sh: (no answer in \d+ s)?", re.M)       # which guards refused behind hooks/pre-bash.sh
TYPED = re.compile(r"\s*(?:<command-message>[^<]*</command-message>\s*)?<command-name>/?([\w:-]+)")
WORTH = ('"Skill"', "<command-name>", '"subagent_type"', "/skills/", "/rules/", "airuleset.py", "airuleset/hooks/", "project-rule source")
OWN = (".claude/commands", ".claude/skills", ".claude/hooks", ".claude/rules")
SETTINGS = (".claude/settings.json", ".claude/settings.local.json")


def _asked(record, at_home):
    """What Claude itself reached for: a skill, an agent, a command, the file of a skill or a rule."""
    content = (record.get("message") or {}).get("content")
    for block in content if isinstance(content, list) else []:
        if not isinstance(block, dict) or block.get("type") != "tool_use":
            continue
        tool, given = block.get("name"), block.get("input") or {}
        if tool == "Skill":
            yield "skill", str(given.get("skill"))
        elif tool in ("Agent", "Task"):
            yield "agent", str(given.get("subagent_type"))
        elif tool in ("Bash", "Read"):
            text = str(given.get("command") or given.get("file_path") or "")
            for name in set(COMMAND.findall(HEREDOC.sub("", text))):
                yield "command", name
            yield from set(OPENED.findall(text)) if not at_home else ()      # airuleset's own work on a text is no use of it


def _hooks(record, seen, content):
    """("hook", name) of one that stopped or said something, ("late", name) of one cut off at its time limit, which then guards nothing.

    One that ran silently leaves its name too, and does not count."""
    kind, command = seen.get("type"), str(seen.get("command"))
    if kind == "hook_blocking_error":
        stopped = seen.get("blockingError")
        if isinstance(stopped, dict):
            command += " %s" % stopped.get("command")
            stopped = stopped.get("blockingError")
        return {("hook", name) for name in HOOK.findall(command)} | _behind_the_door(str(stopped))
    if kind == "hook_success" and any(str(seen.get(k) or "").strip() for k in ("stdout", "stderr", "content")):
        return {("hook", name) for name in HOOK.findall(command)}
    if kind == "hook_cancelled":
        return {("late", name) for name in HOOK.findall(command)}
    if record.get("subtype") == "stop_hook_summary":
        return {("hook", name) for name in HOOK.findall(" ".join(map(str, record.get("hookErrors") or [])))}
    refused = [b.get("content") for b in content if isinstance(b, dict) and b.get("is_error")] if isinstance(content, list) else []
    texts = [r if isinstance(r, str) else " ".join(str(t.get("text") or "") for t in r or [] if isinstance(t, dict)) for r in refused]
    return {out for text in texts for m in [HOOK_ERROR.match(text)] if m for out in {("hook", m.group(1))} | _behind_the_door(text)}


def _behind_the_door(text):
    return {("late" if late else "hook", name) for name, late in DOOR.findall(text)}


def traces(record, line, at_home=False):
    """(kind, name) of every part of airuleset that one record of a session shows in use."""
    if record.get("isCompactSummary"):
        return
    if record.get("type") == "assistant":
        yield from _asked(record, at_home)
    if record.get("type") not in ("user", "attachment", "system"):       # a record of a whole request repeats everything
        return
    content = (record.get("message") or {}).get("content")
    said = " ".join(str(b.get("text") or "") for b in content if isinstance(b, dict)) if isinstance(content, list) else str(content or "")
    typed = TYPED.match(said)
    if typed:
        yield "skill", typed.group(1)
    seen = record.get("attachment") if isinstance(record.get("attachment"), dict) else {}
    loaded = RULE_FILE.search(str(seen.get("path") or ""))
    if loaded:
        yield "rule", loaded.group(1)
    if seen.get("type") == "hook_additional_context":
        yield from set(INJECTED.findall(line))
    yield from _hooks(record, seen, content)


def _records(path):
    with (gzip.open(path, "rt", errors="replace") if path.endswith(".gz") else open(path, errors="replace")) as fh:
        for line in fh:
            if any(w in line for w in WORTH):
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if isinstance(record, dict):
                    yield record, line


def scan(home, days, now):
    """({"kind:name": [how often in ``days`` days, last day ever]}, files read, files that could not be read)."""
    first = dt.datetime.fromtimestamp(now - days * 86400, dt.timezone.utc).strftime("%Y-%m-%d")
    used, files, broken = {}, 0, 0

    def note(kind, name, day):
        entry = used.setdefault("%s:%s" % (kind, name), [0, ""])
        entry[0] += day >= first
        entry[1] = max(entry[1], day)

    typed = home + "/.claude/history.jsonl"         # every line a person ever typed, so it knows older days too
    if os.path.exists(typed):
        with open(typed, errors="replace") as fh:
            for line in fh:
                m = re.search(r'"display":\s*"/([A-Za-z][\w:-]*)', line)
                when = re.search(r'"timestamp":\s*(\d+)', line)
                if m and when:
                    note("skill", m.group(1), dt.datetime.fromtimestamp(int(when.group(1)) / 1000, dt.timezone.utc).strftime("%Y-%m-%d"))
    for path in glob.glob(home + "/.claude/projects/**/*.jsonl*", recursive=True):
        try:
            if not re.search(r"\.jsonl(\.shrink-\d+)?(\.gz)?$", path) or os.path.getmtime(path) < now - days * 86400:
                continue
            for record, line in _records(path):
                day = str(record.get("timestamp") or "")[:10]
                if day >= first:
                    for kind, name in traces(record, line, "devel-airuleset" in path):
                        note(kind, name, day)
            files += 1
        except Exception as e:         # one file that was packed meanwhile or is damaged must not cost the account; the count says how many
            broken += 1
            print("not read: %s: %r" % (path, e), file=sys.stderr)
    return used, files, broken


def _git(folder, *args):
    try:
        r = subprocess.run(["git", "-C", folder, *args], capture_output=True, text=True, errors="replace", timeout=120)
    except subprocess.TimeoutExpired as e:
        print("not read: %s: %r" % (folder, e), file=sys.stderr)
        return ""
    return r.stdout if r.returncode == 0 else ""


def projects(home, days):
    """[{"project", "last": day of the last commit, "own": [[file, day it came]]}] of the checkouts of this account."""
    out = []
    for git_dir in sorted(p for pattern in ("/*/.git", "/devel/*/.git", "/devel/*/*/.git") for p in glob.glob(home + pattern) if os.path.isdir(p)):
        folder = os.path.dirname(git_dir)
        whose = re.search(r"[:/]zbynekdrlik/([\w.-]+?)(?:\.git)?\s*$", _git(folder, "remote", "get-url", "origin"))
        if not whose or whose.group(1) == "airuleset":
            continue
        since, own, day = "--since=%d.days" % days, {}, ""

        def real(name):
            path = folder + "/" + name
            return os.path.isfile(path) and not os.path.islink(path) and (not name.startswith(OWN[1]) or name.endswith("/SKILL.md"))
        for log in (_git(folder, "log", since, "--diff-filter=A", "--name-only", "--format=@%as", "--", *OWN),
                    _git(folder, "log", since, "--name-only", "--format=@%as", "-G", '"command":|^@', "--", SETTINGS[0], "CLAUDE.md")):
            for line in log.splitlines():
                if line.startswith("@"):
                    day = line[1:]
                elif line and real(line):
                    own.setdefault(line, day)
        for line in _git(folder, "ls-files", "-o", "--", *OWN, SETTINGS[1]).splitlines():        # never committed, but Claude Code reads it
            if real(line) and (line != SETTINGS[1] or '"command":' in Path(folder, line).read_text(errors="replace")):
                own.setdefault(line, dt.date.fromtimestamp(os.path.getmtime(folder + "/" + line)).isoformat())
        out.append({"project": whose.group(1), "last": _git(folder, "log", "-1", "--format=%as").strip(), "own": sorted(own.items())})
    return out


def credentials(home):
    """The memory files that hold what looks like a credential, by the patterns of the airuleset installed here."""
    sys.path.insert(0, home + "/devel/airuleset")
    from cli_privileges import scan_memory_credentials
    return sorted("%s (%s)" % (f["path"], f["pattern"]) for f in scan_memory_credentials(Path(home)))


if __name__ == "__main__":
    window, at = int(sys.argv[1]), os.path.expanduser("~")
    counted, read, lost = scan(at, window, time.time())
    json.dump({"used": counted, "files": read, "broken": lost, "projects": projects(at, window), "credentials": credentials(at)}, sys.stdout)
