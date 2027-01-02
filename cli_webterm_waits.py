"""airuleset webterm: how many questions wait for the owner behind one tab (#1670).

The red mark of a tab is the `U` of the footers in its tmux session, whatever their age: a
window that waits draws nothing, so its numbers only get older while the question stands.
A window counts while a Claude (or agy) lives in it; that, and not an age, tells a question
that still waits from the numbers a dead session left behind.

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


def folder_of(pid, command, path):
    """The folder of the Claude in a pane, or None when none lives there."""
    if command in PROGRAMS:
        return path
    left, seen = _children(pid), 0
    while left and seen < 200:     # behind a shell, sudo or su
        pid, seen = left.pop(0), seen + 1
        try:
            with open("/proc/%s/cmdline" % pid, "rb") as f:
                name = os.path.basename(f.read().split(b"\0")[0].decode("utf-8", "replace"))
        except OSError:
            continue
        if name in PROGRAMS:
            try:
                return os.readlink("/proc/%s/cwd" % pid)
            except OSError:        # another account's
                return path
        left += _children(pid)
    return None


def project_of(path):
    """The checkout a folder belongs to; the folder itself outside of one."""
    import statusbar
    home = at = statusbar.ticket_home(path)
    while at != os.path.dirname(at):
        if os.path.exists(os.path.join(at, ".git")):
            return at
        at = os.path.dirname(at)
    return home


def numbers(project, home=None):
    """The newest numbers of the footer for a checkout, or None. A session that moved into a
    folder below has them under another name."""
    import statusbar
    folder, best = statusbar.cache_dir(home), None
    own = statusbar.cwd_key(project) + ".json"
    try:
        names = os.listdir(folder)
    except OSError:
        return None
    for name in names:
        if not re.match(r"[0-9a-f]{12}\.json$", name):
            continue
        d = statusbar._load(os.path.join(folder, name))
        if d and (d.get("root") == project or name == own) and (best is None or (d.get("ts") or 0) > (best.get("ts") or 0)):
            best = d
    return best


def waiting(name, window_dir=None, humans=(), home=None, run=_tmux):
    """The questions that wait in the windows of the tab `name`. With `window_dir` (the tab of
    one project in a shared account) only windows in that folder count, in any session."""
    import statusbar
    rows = list(_panes(run))
    session = session_of(name, {r[2]: r[3] for r in rows}, humans)
    inside = os.path.join(home or os.path.expanduser("~"), window_dir) if window_dir else None
    projects = set()
    for pid, command, of, _group, path in rows:
        if inside is None and of != session:
            continue
        folder = folder_of(pid, command, path)
        if folder and (inside is None or (folder + "/").startswith(inside + "/")):
            projects.add(project_of(folder))
    total = 0
    for project in projects:
        cache = numbers(project, home)
        u = (cache or {}).get("user_waiting")
        total += u if isinstance(u, int) else 0
        total += statusbar.question_ping_count(project, home=home, cover=statusbar._cached_cover(cache),
                                               counted=statusbar._cached_ints(cache, "question_pair_numbers")) or 0
    return total


if __name__ == "__main__":
    sys.path.insert(0, os.path.expanduser("~/devel/airuleset"))
    print(waiting(**json.loads(sys.argv[1])))
