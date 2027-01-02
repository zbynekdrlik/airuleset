"""airuleset webterm: how many questions wait for the owner behind one tab (#1670).

The red mark of a tab is the `U` of the footers in its tmux session, whatever the age of
their numbers: GitHub is not read for a window at rest, so they only get older while the
question stands. A window counts while a Claude (or agy) lives in it; that, and not an age,
tells a question that still waits from the numbers a dead session left behind.

The collector feeds this file to `python3 -` on the box of the tab (`cli_webterm.collect_fleet_u`),
where it counts with the box's own `statusbar`. So it uses only what every `statusbar` in use
has, and nothing else of the repository.
"""
import json
import os
import re
import subprocess
import sys

PROGRAMS = ("claude", "agy")
TAIL = 256 * 1024
PANES = "#{pane_pid}|#{pane_current_command}|#{session_name}|#{session_group}|#{pane_current_path}"


def _tmux(argv):
    return subprocess.run(argv, capture_output=True, text=True, timeout=5).stdout


def _panes(run):
    for line in run(["tmux", "list-panes", "-a", "-F", PANES]).splitlines():
        row = line.split("|", 4)
        if len(row) == 5 and row[0].isdigit():
            yield row


def session_of(name, sessions, humans=()):
    """The session the tab attaches to, as `cli_webterm._ATTACH_BODY` picks it: the name, its
    group, or the only session there is unless it is another person's. `sessions` = {name: group}."""
    if name in sessions:
        return name
    for session in sorted(sessions):
        if sessions[session] == name:
            return session
    only = list(sessions)[0] if len(sessions) == 1 else None
    return None if only in humans else only


def _children(pid):
    found = []
    try:
        for task in os.listdir("/proc/%s/task" % pid):
            with open("/proc/%s/task/%s/children" % (pid, task)) as f:
                found += f.read().split()
    except OSError:
        return found               # the process ended meanwhile
    return found


def who_is_in(pid, command, path):
    """(program, folder) of the Claude or agy in a pane, or None when none lives there."""
    if command in PROGRAMS:
        return command, path
    left, seen = _children(pid), 0
    while left and seen < 200:     # behind a shell
        pid, seen = left.pop(0), seen + 1
        try:
            with open("/proc/%s/cmdline" % pid, "rb") as f:
                name = os.path.basename(f.read().split(b"\0")[0].decode("utf-8", "replace"))
            if name in PROGRAMS:
                return name, os.readlink("/proc/%s/cwd" % pid)
        except OSError:            # ended meanwhile, or another account's: that one has its own numbers
            continue
        left += _children(pid)
    return None


def folder_now(folder, home):
    """Where a Claude that was started in `folder` is now: the footer shows the numbers of that
    folder. Every line of its conversation names it."""
    talks = os.path.join(home, ".claude", "projects", re.sub(r"[^A-Za-z0-9]", "-", folder))
    try:
        newest = max((f for f in os.scandir(talks) if f.name.endswith(".jsonl")), key=lambda f: f.stat().st_mtime)
        with open(newest.path, "rb") as f:
            f.seek(max(0, newest.stat().st_size - TAIL))
            lines = f.read().split(b"\n")
    except (OSError, ValueError):  # no conversation yet
        return folder
    for line in reversed(lines):
        try:
            return json.loads(line)["cwd"]
        except (ValueError, KeyError, TypeError):
            continue               # cut off, or a line of another kind
    return folder


def waiting(name, humans=(), home=None, run=_tmux):
    """The questions that wait in the windows of the tab `name`, each project once."""
    import statusbar
    home = home or os.path.expanduser("~")
    rows = list(_panes(run))
    session = session_of(name, {r[2]: r[3] for r in rows}, humans)
    found = {}
    for pid, command, of, _group, path in rows:
        who = who_is_in(pid, command, path) if of == session else None
        if not who:
            continue
        folder = folder_now(who[1], home) if who[0] == "claude" else who[1]
        cache = statusbar._load(statusbar.cache_dir(home) / (statusbar.cwd_key(folder) + ".json")) or {}
        u = cache.get("user_waiting")
        u = (u if isinstance(u, int) else 0) + statusbar.question_ping_count(
            folder, home=home, cover=statusbar._cached_cover(cache), counted=statusbar._cached_ints(cache, "question_pair_numbers"))
        project = cache.get("root") or statusbar.ticket_home(folder)
        found[project] = max(u, found.get(project, 0))
    return sum(found.values())


if __name__ == "__main__":
    sys.path.insert(0, os.path.expanduser("~/devel/airuleset"))
    print(waiting(**json.loads(sys.argv[1])))
